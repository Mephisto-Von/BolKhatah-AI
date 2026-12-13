"""Voice -> ledger pipeline.

STT (Whisper on OpenAI or Groq)  ->  LLM structured extraction
                                  (gpt-4o-mini / gemini-flash / gpt-oss on Groq)
                                ->  rule-based fallback (see nlp_offline)

Every step degrades gracefully: a missing API key or an LLM timeout falls back
to the rule-based parser, and the caller is told which path was used.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import List, Optional

import httpx

from .config import settings
from .nlp_offline import (
    ParsedEntry,
    build_confirmation,
    items_phrase,
    normalize,
    parse_transcript,
)

logger = logging.getLogger("bolkhata.ai")

ALLOWED_EXTENSIONS = {".m4a", ".mp3", ".wav", ".ogg", ".oga", ".webm", ".mp4", ".aac", ".flac", ".mpga"}
CONTENT_TYPES = {
    ".m4a": "audio/m4a",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".webm": "audio/webm",
    ".mp4": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".mpga": "audio/mpeg",
}

INTENTS = ["ADD_UDHAAR", "RECORD_PAYMENT", "CHECK_BALANCE", "UNKNOWN"]


class PipelineError(Exception):
    """Raised when a pipeline stage cannot run (bad audio, API failure...)."""

    def __init__(self, message: str, code: str = "pipeline_error", status_code: int = 502):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


@dataclass
class ExtractedEntry:
    transcript: str = ""
    stt_provider: str = "none"
    parser: str = "offline-rules"
    intent: str = "UNKNOWN"
    customer_name: Optional[str] = None
    amount_pkr: float = 0.0
    items: List[dict] = field(default_factory=list)
    confirmation_message_urdu: str = ""
    confidence_score: float = 0.0
    warnings: List[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# 1. Speech to text
# --------------------------------------------------------------------------- #

async def transcribe_audio(audio: bytes, filename: str) -> tuple[str, str]:
    """Return (transcript, provider). Raises PipelineError when unavailable."""

    ext = os.path.splitext(filename.lower())[1]
    if ext not in ALLOWED_EXTENSIONS:
        raise PipelineError(
            f"Audio format '{ext}' support nahi hai. m4a, mp3, wav, ogg ya webm bhejen.",
            code="unsupported_audio",
            status_code=415,
        )

    provider = settings.resolved_stt_provider()
    if provider is None:
        logger.warning(
            "Speech-to-text key set nahi hai. backend/.env mein OPENAI_API_KEY ya "
            "GROQ_API_KEY dalen, ya text mode use karen."
        )
        raise PipelineError(
            "Awaz abhi kaam nahi kar rahi. Neeche text mein likhen.",
            code="stt_not_configured",
            status_code=503,
        )

    if provider == "groq":
        url = "https://api.groq.com/openai/v1/audio/transcriptions"
        key = settings.groq_api_key
        model = settings.groq_stt_model
    else:
        url = "https://api.openai.com/v1/audio/transcriptions"
        key = settings.openai_api_key
        model = settings.stt_model

    files = {"file": (os.path.basename(filename) or f"voice{ext}", audio, CONTENT_TYPES[ext])}
    data = {
        "model": model,
        "language": "ur",
        # Prompts bias Whisper towards the Roman-Urdu ledger vocabulary.
        "prompt": (
            "Karyana store khata. Udhaar, wasooli, rupay, kilo, chawal, cheeni, "
            "aata, ghee, doodh, daal, tel. Names: Ali, Usman, Bilal, Farhan."
        ),
        "response_format": "json",
        "temperature": "0",
    }

    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(url, headers={"Authorization": f"Bearer {key}"}, files=files, data=data)
    except httpx.HTTPError as exc:
        raise PipelineError(f"Speech service se rabta nahi hua: {exc}", code="stt_network") from exc

    if resp.status_code >= 400:
        logger.warning("STT %s error %s: %s", provider, resp.status_code, resp.text[:300])
        raise PipelineError(f"Speech service error ({resp.status_code}).", code="stt_failed")

    try:
        transcript = (resp.json().get("text") or "").strip()
    except ValueError as exc:
        raise PipelineError("Speech service ne ghalat jawab diya.", code="stt_bad_response") from exc

    if not transcript:
        raise PipelineError(
            "Awaz mein koi baat nahi mili. Shor kam karke dobara bolen.",
            code="empty_transcript",
            status_code=422,
        )

    return transcript, provider


# --------------------------------------------------------------------------- #
# 2. LLM structured extraction
# --------------------------------------------------------------------------- #

ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "quantity": {"type": "number"},
        "unit": {"type": "string"},
    },
    "required": ["name", "quantity", "unit"],
    "additionalProperties": False,
}

EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": INTENTS},
        "customer_name": {"type": ["string", "null"]},
        "amount_pkr": {"type": "number"},
        "items": {"type": "array", "items": ITEM_SCHEMA},
        "confirmation_message_urdu": {"type": "string"},
        "confidence_score": {"type": "number"},
    },
    "required": [
        "intent",
        "customer_name",
        "amount_pkr",
        "items",
        "confirmation_message_urdu",
        "confidence_score",
    ],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You are the ledger parser for "BolKhata", a voice khata app used by
Pakistani karyana (grocery) shopkeepers. The audio transcript is spoken Urdu or
Roman-Urdu, often mixed with English words and numbers.

Rules:
- Return ONLY JSON that matches the schema.
- intent:
  * ADD_UDHAAR  -> customer took goods/cash on credit ("udhaar", "likh lo", "chawal de diye")
  * RECORD_PAYMENT -> customer paid ("jama karwa diye", "wasool", "de diye", "ada kiye")
  * CHECK_BALANCE -> shopkeeper asks about a balance ("kitna baqaya hai")
  * UNKNOWN -> nothing usable
- amount_pkr: total rupees. Convert spoken numbers.
  Fractions attach to the number that follows them:
  sawa = +1/4, saadhe = +1/2, paune = -1/4, adha = 1/2, dedh = 1.5, dhai = 2.5.
  "sawa paanch sau" = 5.25 x 100 = 525, "paune paanch sau" = 475,
  "dedh hazar" = 1500, "dhai sau" = 250, "sawa hazar" = 1250,
  "paune do hazar" = 1750, "dhai hazar" = 2500, "1.5k" = 1500.
  "rupay"/"rupees"/"sau" after the number confirm it is money.
  Use 0 when no amount is spoken.
- customer_name: first name in Title Case, no "bhai"/"bibi"/"sahab" suffix.
  Example: "Ali bhai ke naam" -> "Ali".
- items: goods mentioned, with the spoken quantity and a unit in
  kg | g | liter | pack | bottle | bag | piece | dozen. Empty list if none.
- confirmation_message_urdu: one short polite Roman-Urdu sentence that repeats
  the name, the PKR amount (with comma, e.g. 1,500 PKR) and the items.
- confidence_score: 0.0-1.0. Lower it when the transcript is noisy, the amount
  or the customer name is unclear.

Examples:
- "Ali bhai ke naam sawa paanch sau rupay 2 kilo cheeni likh do"
  -> intent ADD_UDHAAR, customer_name "Ali", amount_pkr 525,
     items [{"name": "Cheeni", "quantity": 2, "unit": "kg"}]
- "Usman ne aath sau rupay jama karwa diye"
  -> intent RECORD_PAYMENT, customer_name "Usman", amount_pkr 800, items []
- "Bilal ka kitna baqi hai?"
  -> intent CHECK_BALANCE, customer_name "Bilal", amount_pkr 0, items []
"""


async def extract_with_llm(
    transcript: str,
    known_customers: List[str],
    current_balance_pkr: Optional[float] = None,
) -> Optional[ParsedEntry]:
    """Call the configured LLM. Returns None when no provider/failed call."""
    provider = settings.resolved_llm_provider()
    if provider == "offline":
        return None

    user_prompt = (
        f"Known customers of this shop: {', '.join(known_customers) or '(none yet)'}.\n"
        f"Current balance of the mentioned customer (PKR, may be null): {current_balance_pkr}\n"
        f"Transcript: \"{transcript}\""
    )

    try:
        if provider in ("openai", "groq"):
            if provider == "openai":
                url = "https://api.openai.com/v1/chat/completions"
                key, model = settings.openai_api_key, settings.openai_llm_model
                # OpenAI can enforce the exact shape with a strict JSON schema.
                response_format = {
                    "type": "json_schema",
                    "json_schema": {"name": "ledger_entry", "strict": True, "schema": EXTRACTION_SCHEMA},
                }
            else:
                # Groq speaks the OpenAI protocol, but only guarantees JSON mode.
                url = "https://api.groq.com/openai/v1/chat/completions"
                key, model = settings.groq_api_key, settings.groq_llm_model
                response_format = {"type": "json_object"}
            payload = {
                "model": model,
                "temperature": 0,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                "response_format": response_format,
            }
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers={"Authorization": f"Bearer {key}"}, json=payload)
            if resp.status_code >= 400:
                logger.warning("%s LLM error %s: %s", provider, resp.status_code, resp.text[:300])
                return None
            content = resp.json()["choices"][0]["message"]["content"]

        else:  # gemini
            payload = {
                "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": 0,
                    "responseMimeType": "application/json",
                    "responseSchema": EXTRACTION_SCHEMA,
                },
            }
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{settings.gemini_llm_model}:generateContent?key={settings.gemini_api_key}"
            )
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, json=payload)
            if resp.status_code >= 400:
                logger.warning("Gemini LLM error %s: %s", resp.status_code, resp.text[:300])
                return None
            content = resp.json()["candidates"][0]["content"]["parts"][0]["text"]

        data = _loads_json(content)
        return _coerce_llm_output(data, transcript, current_balance_pkr)

    except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
        logger.warning("LLM extraction failed, using rules: %s", exc)
        return None


def _loads_json(raw: str) -> dict:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in LLM output")
    return json.loads(raw[start : end + 1])


def _coerce_llm_output(
    data: dict,
    transcript: str,
    current_balance_pkr: Optional[float] | None,
) -> ParsedEntry:
    intent = str(data.get("intent", "UNKNOWN")).upper()
    if intent not in INTENTS:
        intent = "UNKNOWN"

    try:
        amount = round(float(data.get("amount_pkr") or 0), 2)
    except (TypeError, ValueError):
        amount = 0.0
    amount = max(0.0, amount)

    raw_items = data.get("items") or []
    items: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        try:
            qty = float(item.get("quantity") or 0)
        except (TypeError, ValueError):
            qty = 0.0
        unit = str(item.get("unit") or "piece").strip().lower() or "piece"
        items.append({"name": name[:80], "quantity": round(qty, 3), "unit": unit[:16]})

    name = data.get("customer_name")
    name = str(name).strip().title()[:120] if name else None

    try:
        confidence = float(data.get("confidence_score"))
    except (TypeError, ValueError):
        confidence = 0.7
    confidence = round(max(0.0, min(1.0, confidence)), 2)

    entry = ParsedEntry(
        intent=intent,
        customer_name=name,
        amount_pkr=amount,
        items=items,
        confidence_score=confidence,
    )

    message = str(data.get("confirmation_message_urdu") or "").strip()
    entry.confirmation_message_urdu = message or build_confirmation(entry, current_balance_pkr)

    if intent in ("ADD_UDHAAR", "RECORD_PAYMENT") and amount <= 0:
        entry.intent = "UNKNOWN"
        entry.warnings.append("Raqam nahi mili. Dobara bolen.")
        entry.confidence_score = min(entry.confidence_score, 0.3)
    if not name and intent != "UNKNOWN":
        entry.confidence_score = min(entry.confidence_score, 0.5)
        entry.warnings.append("Customer ka naam saaf nahi mila.")
    if confidence < 0.6:
        entry.warnings.append("AI ko yakeen kam hai. Confirm karne se pehle check karen.")

    return entry


# --------------------------------------------------------------------------- #
# 3. Orchestration
# --------------------------------------------------------------------------- #

async def process_transcript_text(
    transcript: str,
    known_customers: List[str],
    current_balance_pkr: Optional[float] = None,
) -> ExtractedEntry:
    """Run only the extraction stage (used by the text endpoint and by tests)."""
    cleaned = (transcript or "").strip()
    if not cleaned:
        raise PipelineError("Transcript khali hai.", code="empty_transcript", status_code=422)

    provider = settings.resolved_llm_provider()
    parsed = await extract_with_llm(cleaned, known_customers, current_balance_pkr)

    warnings: list[str] = []
    if parsed is not None:
        parser = provider
    else:
        parsed = parse_transcript(cleaned, known_customers, current_balance_pkr)
        parser = "offline-rules"
        if provider != "offline":
            warnings.append("LLM se jawab nahi mila, qawaid (rules) se parse kiya gaya.")

    if not parsed.confirmation_message_urdu:
        parsed.confirmation_message_urdu = build_confirmation(parsed, current_balance_pkr)

    return ExtractedEntry(
        transcript=cleaned,
        stt_provider="text",
        parser=parser,
        intent=parsed.intent,
        customer_name=parsed.customer_name,
        amount_pkr=parsed.amount_pkr,
        items=parsed.items,
        confirmation_message_urdu=parsed.confirmation_message_urdu,
        confidence_score=parsed.confidence_score,
        warnings=warnings + list(parsed.warnings),
    )


async def process_voice(
    audio: bytes,
    filename: str,
    known_customers: List[str],
    current_balance_pkr: Optional[float] = None,
) -> ExtractedEntry:
    if not audio:
        raise PipelineError("Audio file khali hai.", code="empty_audio", status_code=422)

    if len(audio) > settings.max_upload_mb * 1024 * 1024:
        raise PipelineError(
            f"Audio file {settings.max_upload_mb} MB se bari hai.",
            code="audio_too_large",
            status_code=413,
        )

    transcript, stt_provider = await transcribe_audio(audio, filename)
    entry = await process_transcript_text(transcript, known_customers, current_balance_pkr)
    entry.stt_provider = stt_provider
    return entry


def item_summary(items: List[dict]) -> Optional[str]:
    return items_phrase(items) or None


def normalise_name(name: str) -> str:
    return normalize(name)
