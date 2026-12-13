"""Rule-based Urdu / Roman-Urdu ledger parser.

Two jobs:
  1. Fallback parser when no LLM key is configured (the MVP must never break).
  2. Fast pre-parse that gives the LLM extra context.

Handles spoken numbers ("dedh hazar", "dhai sau", "paanch kilo"), Urdu script,
Latin digits, units, items and the customer name patterns shopkeepers use.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

# --------------------------------------------------------------------------- #
# Vocabularies
# --------------------------------------------------------------------------- #

URDU_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

SMALL: dict[str, float] = {
    "ek": 1, "ik": 1, "aik": 1, "do": 2, "dho": 2, "teen": 3, "tin": 3, "trai": 3,
    "char": 4, "chaar": 4, "chaar": 4, "panch": 5, "paanch": 5, "pans": 5,
    "che": 6, "chay": 6, "cheh": 6, "chhe": 6, "chah": 6, "sat": 7, "saat": 7,
    "aath": 8, "ath": 8, "nau": 9, "no": 9, "das": 10, "dus": 10,
    "gyarah": 11, "gyara": 11, "barah": 12, "bara": 12, "terah": 13, "chaudah": 14,
    "pandrah": 15, "pandra": 15, "solah": 16, "satrah": 17, "atharah": 18, "unnees": 19,
    "bees": 20, "bis": 20, "pachees": 25, "pachis": 25, "tees": 30, "tis": 30,
    "paintis": 35, "chalees": 40, "chalis": 40, "pachas": 50, "pachchas": 50,
    "pachaas": 50, "panjah": 55, "sathar": 70,
    "chhabe": 26, "sattaees": 27, "atthaees": 28, "untis": 29,
    "ikattis": 31, "battis": 32, "taintis": 33, "chauntis": 34, "chhattis": 36,
    "aintaalis": 39, "iktaalis": 41, "bayaalis": 42, "taintaalis": 43,
    "chawalis": 44, "paintaalis": 45, "chhiyalis": 46, "saintaalis": 47, "athtaalis": 48,
    "unchaas": 49, "ikyaavan": 51, "bawan": 52, "tirpan": 53, "chauvan": 54,
    "chhappan": 56, "sattavan": 57, "atthavan": 58, "unsaath": 59,
    "iksath": 61, "baasath": 62, "tirsath": 63, "chausath": 64, "painsath": 65,
    "chhiyasath": 66, "sarsath": 67, "athsath": 68, "unsattar": 69,
    "ikhattar": 71, "bahattar": 72, "tihattar": 73, "chauhattar": 74, "pachattar": 75,
    "chhihattar": 76, "satattar": 77, "athattar": 78, "unassi": 79,
    "ikyaasi": 81, "bayasi": 82, "tiraasi": 83, "chauraasi": 84, "pachaasi": 85,
    "chhiyaasi": 86, "sataasi": 87, "athaasi": 88, "nawasi": 89,
    "ikyaanwe": 91, "baanwe": 92, "tiraanwe": 93, "chauraanwe": 94, "pachaanwe": 95,
    "chhiyaanwe": 96, "sataanwe": 97, "athaanwe": 98, "ninyaanwe": 99,
    "sattar": 70, "assi": 80, "nabbe": 90, "nawway": 90,
}

FRACTIONS: dict[str, float] = {
    "dedh": 1.5, "dedha": 1.5, "dairh": 1.5,
    "dhai": 2.5, "dhaai": 2.5, "dhaiya": 2.5, "dhaii": 2.5,
    "sawa": 1.25, "sava": 1.25, "sawai": 1.25,
    "paune": 0.75, "paunay": 0.75, "ponay": 0.75, "pone": 0.75, "pauna": 0.75,
    "adha": 0.5, "aadha": 0.5, "aadhi": 0.5,
}

# These words change the number that follows them:
#   "sawa paanch sau" = 525 (not 625), "paunay do hazar" = 1750 (not 2750),
#   "dedh paanch kilo" = 5.5 kg.
MODIFIER_DELTA: dict[str, float] = {
    "sawa": 0.25, "sava": 0.25, "sawai": 0.25,
    "paune": -0.25, "paunay": -0.25, "ponay": -0.25, "pone": -0.25, "pauna": -0.25,
    "dedh": 0.5, "dedha": 0.5, "dairh": 0.5,
}

PLACES: dict[str, float] = {
    "sau": 100, "so": 100, "hundred": 100, "hazar": 1000, "hazaar": 1000,
    "hazzar": 1000, "thousand": 1000, "lakh": 100_000, "lac": 100_000,
    "lakhs": 100_000, "million": 1_000_000, "k": 1000,
}

UNITS: dict[str, str] = {
    "kilo": "kg", "kilos": "kg", "kg": "kg", "kgs": "kg", "kilogram": "kg",
    "kilograms": "kg", "gram": "g", "grams": "g", "gm": "g", "gms": "g",
    "liter": "liter", "liters": "liter", "litre": "liter", "litres": "liter",
    "ltr": "liter", "litr": "liter", "litre.": "liter",
    "pack": "pack", "packs": "pack", "packet": "pack", "packets": "pack", "pkt": "pack",
    "bottle": "bottle", "bottles": "bottle", "bori": "bag", "borii": "bag", "bag": "bag",
    "piece": "piece", "pieces": "piece", "nag": "piece", "dozen": "dozen",
    "darjan": "dozen", "carton": "carton", "dabba": "pack", "tin": "tin",
}

ITEM_NAMES: dict[str, str] = {
    "chawal": "Chawal", "rice": "Chawal", "cheeni": "Cheeni", "sugar": "Cheeni",
    "shakar": "Cheeni", "shakkar": "Cheeni", "aata": "Aata", "atta": "Aata",
    "flour": "Aata", "maida": "Maida", "ghee": "Ghee", "doodh": "Doodh", "milk": "Doodh",
    "daal": "Daal", "dal": "Daal", "lentil": "Daal", "tel": "Tel", "oil": "Tel",
    "namak": "Namak", "salt": "Namak", "chai": "Chai Patti", "chaipatti": "Chai Patti",
    "chai-patti": "Chai Patti", "patti": "Chai Patti", "tea": "Chai Patti",
    "sabun": "Sabun", "soap": "Sabun", "biskut": "Biscuit", "biscuit": "Biscuit",
    "anda": "Anda", "anday": "Anda", "eggs": "Anda", "egg": "Anda",
    "masoor": "Masoor", "chana": "Chana", "chanay": "Chana", "besan": "Besan",
    "mirch": "Mirch", "haldi": "Haldi", "dhania": "Dhania", "zeera": "Zeera",
    "shampoo": "Shampoo", "surf": "Surf", "coldrink": "Cold Drink", "drink": "Cold Drink",
    "pani": "Pani", "water": "Pani", "ketchup": "Ketchup", "noodles": "Noodles",
    "shakkar.": "Cheeni", "biscuits": "Biscuit",
}

# Urdu script -> Roman (keeps item/unit/name detection in one pipeline)
URDU_WORDS: dict[str, str] = {
    "روپے": "rupay", "روپۓ": "rupay", "روپئے": "rupay", "روپیہ": "rupay",
    "ہزار": "hazar", "ہزاروں": "hazar", "لاکھ": "lakh", "سو": "sau",
    "ڈیڑھ": "dedh", "ڈھائی": "dhai", "سوا": "sawa", "پونے": "paune", "آدھا": "adha",
    "کلو": "kilo", "کلوگرام": "kilo", "لیٹر": "liter", "پیکٹ": "packet", "بوری": "bori",
    "چاول": "chawal", "چینی": "cheeni", "آٹا": "aata", "گھی": "ghee", "دودھ": "doodh",
    "دال": "daal", "تیل": "tel", "نمک": "namak", "چائے": "chai", "چائےپتی": "chaipatti",
    "صابن": "sabun", "انڈے": "anday", "بسن": "besan", "مصالحہ": "masala",
    "ادھار": "udhaar", "اُدھار": "udhaar", "قرض": "udhaar", "وصولی": "wasooli",
    "جمع": "jama", "جمعا": "jama", "ادا": "ada", "واپس": "wapis", "بقایا": "baqaya",
    "باقی": "baqi", "کھاتہ": "khata", "کھاتے": "khate", "حساب": "hisab",
    "نام": "naam", "بھائی": "bhai", "بیبی": "bibi", "صاحب": "sahab", "جی": "ji",
    "نے": "ne", "کو": "ko", "سے": "se", "کا": "ka", "کے": "ke", "کی": "ki",
    "میں": "mein", "اور": "aur", "لکھ": "likh", "لو": "lo", "دو": "do", "دے": "de",
    "دیا": "diya", "دیے": "diye", "کر": "kar", "دیا۔": "diya", "کل": "kul",
    "آج": "aaj", "کیا": "kya", "ہے": "hai", "ہیں": "hain", "کیے": "kiye",
    "کتنے": "kitne", "کتنا": "kitna", "اٹھ": "aath", "پانچ": "paanch", "تین": "teen",
    "چار": "char", "چھ": "chhe", "سات": "saat", "دس": "das", "بیس": "bees",
    "پچاس": "pachas", "پچیس": "pachees", "اک": "ek", "ایک": "ek",
    # Common customer names (Urdu script -> Roman) so names survive tokenising.
    "علی": "ali", "عثمان": "usman", "بلال": "bilal", "فرحان": "farhan",
    "عائشہ": "ayesha", "حمزہ": "hamza", "رضا": "raza", "خان": "khan",
    "احمد": "ahmed", "طارق": "tariq", "اقبال": "iqbal", "محمد": "muhammad",
    "بی بی": "bibi", "بھائی": "bhai",
}

NAME_MARKERS = {"bhai", "bibi", "sahab", "saab", "ji", "apa", "akka", "begum"}
NAME_AFTER = {"naam", "khate", "khata", "hisab", "account"}
NAME_BEFORE_KEYS = {"ne", "se", "ko", "na"}
POSSESSIVE = {"ke", "ka", "ki"}

PAYMENT_KEYWORDS = {"jama", "jamaa", "wasooli", "wasool", "wasul", "ada", "wapis", "wapas", "payment", "paid", "deposit", "jama-karwa", "jamaa-karwa"}
# "jama karwa diye" is unambiguous payment, even if the sentence also says "likh" or "baqi".
STRONG_PAYMENT_KEYWORDS = {"jama", "jamaa", "wasooli", "wasool", "wasul", "ada", "wapis", "wapas", "payment", "paid", "deposit"}
UDAAR_KEYWORDS = {"udhaar", "udhar", "udhaari", "udhari", "likh", "likho", "likhlo", "darj", "kharid", "credit", "chadha", "chadhaya", "add"}
EXPLICIT_UDAAR = {"udhaar", "udhar", "udhaari", "udhari"}
CHECK_KEYWORDS = {"kitna", "kitne", "kitni", "balance", "baqaya", "hisab", "batao", "bata", "total"}

# Kept separate so lookups (name guards) can still see "baqi" as a ledger word.
LEDGER_WORDS = UDAAR_KEYWORDS | PAYMENT_KEYWORDS | CHECK_KEYWORDS | {"baqi", "baqaya", "udhaar"}

FILLERS = {
    "ke", "ka", "ki", "aur", "bhi", "wala", "wali", "kaa", "se", "mein", "hai", "hain",
    "ho", "gaye", "gaya", "ko", "hmm", "hm", "wo", "woh", "ye", "yeh", "yaar", "acha",
    "achha", "matlab", "to", "na", "bhai?", "ji",
}
VERB_BEFORE_DO = {"likh", "darj", "kar", "karwa", "de", "le", "bata", "chalo", "ab"}

# "2 liter cooking oil" -> the item is "oil", not "cooking".
ITEM_ADJECTIVES = {
    "cooking", "frying", "desi", "fresh", "taza", "pure", "khalis", "white", "safed",
    "brown", "refined", "sada", "new", "naya", "local", "packet", "bada", "chhota",
}

MONEY_WORDS = {"rupay", "rupee", "rupees", "rupaye", "rs", "pkr", "rupya", "rakam", "amount", "kiraya"}

_NUM_RE = re.compile(r"^\d+(?:\.\d+)?k?$")
_SPLIT_RE = re.compile(r"[^a-z0-9.\u0600-\u06ff]+")


@dataclass
class ParsedEntry:
    intent: str = "UNKNOWN"
    customer_name: Optional[str] = None
    amount_pkr: float = 0.0
    items: list[dict] = field(default_factory=list)
    confirmation_message_urdu: str = ""
    confidence_score: float = 0.0
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Text normalisation
# --------------------------------------------------------------------------- #

def normalize(text: str) -> str:
    """Lowercase, transliterate Urdu words and strip punctuation."""
    text = (text or "").translate(URDU_DIGITS).lower()
    # Urdu words -> Roman; also handle Urdu text with attached suffixes.
    for urdu, roman in sorted(URDU_WORDS.items(), key=lambda kv: -len(kv[0])):
        text = text.replace(urdu, f" {roman} ")
    # Keep Urdu letters that we could not map so tokenizer removes them cleanly.
    text = text.replace("۔", " ").replace("،", " ")
    text = _SPLIT_RE.sub(" ", text)
    return " ".join(text.split())


def tokenize(text: str) -> list[str]:
    return normalize(text).split()


# --------------------------------------------------------------------------- #
# Number reading
# --------------------------------------------------------------------------- #

def _as_number_token(tok: str) -> Optional[float]:
    if _NUM_RE.match(tok):
        if tok.endswith("k") and tok[:-1].replace(".", "", 1).isdigit():
            return float(tok[:-1]) * 1000
        return float(tok)
    return None


def read_number(tokens: list[str], start: int) -> Optional[tuple[float, int]]:
    """Read a spoken number starting at `start`.

    Returns (value, next_index) or None. Understands "dedh hazar" -> 1500,
    "dhai sau" -> 250, "ek hazar paanch sau" -> 1500, "1.5k" -> 1500.
    """
    if start >= len(tokens):
        return None

    total = 0.0
    current = 0.0
    consumed = False
    i = start

    while i < len(tokens):
        tok = tokens[i]

        # "likh do" / "kar do": 'do' is a verb here, not the number 2.
        if tok == "do" and i > 0 and tokens[i - 1] in VERB_BEFORE_DO:
            break
        if tok == "do" and i + 1 < len(tokens) and tokens[i + 1] in VERB_BEFORE_DO:
            break

        delta = MODIFIER_DELTA.get(tok)
        if delta is not None and i + 1 < len(tokens) and tokens[i + 1] in SMALL:
            # "sawa paanch sau" = 525, "paunay do hazar" = 1750
            current += SMALL[tokens[i + 1]] + delta
            consumed = True
            i += 2
            continue

        frac = FRACTIONS.get(tok)
        if frac is not None:
            current += frac
            consumed = True
            i += 1
            continue

        small = SMALL.get(tok)
        if small is not None:
            current += small
            consumed = True
            i += 1
            continue

        place = PLACES.get(tok)
        if place is not None:
            if place == 1000 and not consumed and i > start and tokens[i - 1] not in SMALL and tokens[i - 1] not in FRACTIONS:
                pass
            total += (current if current else 1.0) * place
            current = 0.0
            consumed = True
            i += 1
            continue

        digits = _as_number_token(tok)
        if digits is not None:
            current = current + digits if current and current < digits else digits
            consumed = True
            i += 1
            continue

        break

    if not consumed:
        return None
    return round(total + current, 4), i


# --------------------------------------------------------------------------- #
# Entity helpers
# --------------------------------------------------------------------------- #

def _unit_of(tok: str) -> Optional[str]:
    return UNITS.get(tok)


def _item_of(tok: str) -> Optional[str]:
    return ITEM_NAMES.get(tok)


def _title(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z\s'-]", "", name).strip()
    return " ".join(w[:1].upper() + w[1:].lower() for w in cleaned.split())


def _clean_name(tok: str) -> bool:
    if not tok or not tok.isalpha():
        return False
    if not _title(tok):
        return False  # Urdu letters we cannot transliterate
    return (
        tok not in FILLERS
        and tok not in PLACES
        and tok not in SMALL
        and tok not in FRACTIONS
        and tok not in UNITS
        and tok not in MONEY_WORDS
        and tok not in NAME_MARKERS
        and tok not in ITEM_NAMES
        and tok not in LEDGER_WORDS
        and tok not in CHECK_KEYWORDS
        and tok not in NAME_AFTER
        and tok not in POSSESSIVE
    )


def find_customer_name(
    tokens: list[str],
    known_names: Iterable[str] | None = None,
    note: list[str] | None = None,
) -> Optional[str]:
    """Match a known customer first, then use the common grammar patterns.

    "Ali bhai" in a shop that has "Ali Raza" resolves to "Ali Raza". If two saved
    customers share the spoken first name, the function refuses to guess: it
    returns None and writes a clarification hint into `note`.
    """
    names = [n for n in (known_names or []) if n and n.strip()]
    if names:
        spoken = set(tokens)

        # 1) The full saved name was spoken: "Ali Raza".
        for name in sorted(names, key=len, reverse=True):
            parts = normalize(name).split()
            if not parts:
                continue
            for i in range(len(tokens) - len(parts) + 1):
                if tokens[i : i + len(parts)] == parts:
                    return _title(name)

        # 2) Only the first name was spoken: "Ali" for "Ali Raza".
        by_first: dict[str, list[str]] = {}
        for name in names:
            parts = normalize(name).split()
            if parts:
                by_first.setdefault(parts[0], []).append(name)

        hits = {word: owners for word, owners in by_first.items() if word in spoken}
        if hits:
            first_word = min(hits, key=lambda word: tokens.index(word))
            owners = hits[first_word]
            if len(owners) == 1:
                return _title(owners[0])
            if note is not None:
                note.append(
                    "Do customers is naam se milte hain: "
                    + ", ".join(sorted(owners))
                    + ". Poora naam bolen."
                )
            return None

    for i, tok in enumerate(tokens):
        if tok in NAME_MARKERS and i > 0 and _clean_name(tokens[i - 1]):
            return _title(tokens[i - 1])
        # "Bilal ke naam ..." / "Hamza ka kitna baqaya hai"
        if (
            tok in POSSESSIVE
            and i > 0
            and i + 1 < len(tokens)
            and tokens[i + 1] in (NAME_AFTER | CHECK_KEYWORDS)
            and _clean_name(tokens[i - 1])
        ):
            return _title(tokens[i - 1])
        if tok in NAME_AFTER:
            if i > 0 and _clean_name(tokens[i - 1]):
                return _title(tokens[i - 1])
            if i + 1 < len(tokens) and _clean_name(tokens[i + 1]) and tok == "naam":
                return _title(tokens[i + 1])
        if tok in NAME_BEFORE_KEYS and i > 0 and _clean_name(tokens[i - 1]):
            return _title(tokens[i - 1])
        if tok == "naam" and i + 1 < len(tokens) and _clean_name(tokens[i + 1]):
            return _title(tokens[i + 1])

    return None


# --------------------------------------------------------------------------- #
# Main parser
# --------------------------------------------------------------------------- #

def parse_transcript(
    transcript: str,
    known_customers: Iterable[str] | None = None,
    current_balance_pkr: float | None = None,
) -> ParsedEntry:
    tokens = tokenize(transcript)
    out = ParsedEntry()

    if not tokens:
        out.warnings.append("Khali transcript: koi awaz nahi mili.")
        out.confirmation_message_urdu = "Maazrat, awaz samajh nahi aayi. Dobara bolen."
        return out

    # 1) Amount: a number that is followed by a money word (or "ka udhaar").
    amount: float | None = None
    amount_span: tuple[int, int] | None = None
    i = 0
    while i < len(tokens):
        got = read_number(tokens, i)
        if not got:
            i += 1
            continue
        value, nxt = got
        ahead = tokens[nxt : nxt + 2]
        if any(w in MONEY_WORDS for w in ahead):
            amount = value
            amount_span = (i, nxt + 1)
            break
        i = nxt

    # 1b) Items: <qty> <unit> <item>  or  <item> <qty> <unit>
    items: list[dict] = []
    used: set[int] = set()

    idx = 0
    while idx < len(tokens):
        if amount_span and amount_span[0] <= idx < amount_span[1]:
            idx = amount_span[1]
            continue

        # name-first: "chawal 5 kilo"
        if _item_of(tokens[idx]) and idx + 2 < len(tokens):
            got = read_number(tokens, idx + 1)
            if got:
                qty, nxt = got
                unit = _unit_of(tokens[nxt]) if nxt < len(tokens) else None
                if unit:
                    items.append({"name": _item_of(tokens[idx]), "quantity": qty, "unit": unit})
                    used.update(range(idx, nxt + 1))
                    idx = nxt + 1
                    continue

        got = read_number(tokens, idx)
        if got:
            qty, nxt = got
            if amount_span and amount_span[0] <= idx < amount_span[1]:
                idx = amount_span[1]
                continue
            unit = _unit_of(tokens[nxt]) if nxt < len(tokens) else None
            if unit:
                name_pos = nxt + 1
                while name_pos < len(tokens) and (
                    tokens[name_pos] in FILLERS or tokens[name_pos] in ITEM_ADJECTIVES
                ):
                    name_pos += 1
                raw = tokens[name_pos] if name_pos < len(tokens) else None
                canonical = _item_of(raw) if raw else None
                if canonical is None and raw and _clean_name(raw):
                    canonical = _title(raw)
                if canonical:
                    items.append({"name": canonical, "quantity": qty, "unit": unit})
                    used.update(range(idx, name_pos + 1))
                    idx = name_pos + 1
                    continue
                else:
                    items.append({"name": "Item", "quantity": qty, "unit": unit})
                    out.warnings.append(f"Cheez ka naam saaf nahi mila ({qty} {unit}).")
                    used.update(range(idx, nxt + 1))
                    idx = nxt + 1
                    continue
            idx = nxt
            continue

        idx += 1

    # 2) Fallback amount: the biggest number that is not a quantity.
    if amount is None:
        best = 0.0
        j = 0
        while j < len(tokens):
            got = read_number(tokens, j)
            if not got:
                j += 1
                continue
            value, nxt = got
            span = set(range(j, nxt))
            is_qty = bool(span & used) or (nxt < len(tokens) and _unit_of(tokens[nxt]) is not None)
            if not is_qty and value >= best:
                best = value
            j = nxt
        if best > 0:
            amount = best
            out.warnings.append("Raqam saaf nahi boli gayi; sab se bari raqam li gayi hai.")

    if amount is not None:
        out.amount_pkr = round(float(amount), 2)

    # 3) Customer name (ambiguity notes go into warnings)
    out.customer_name = find_customer_name(tokens, known_customers, out.warnings)

    # 4) Intent
    token_set = set(tokens)
    has_payment = bool(token_set & PAYMENT_KEYWORDS)
    strong_payment = bool(token_set & STRONG_PAYMENT_KEYWORDS)
    has_udhaar = bool(token_set & UDAAR_KEYWORDS)
    has_check = bool(token_set & CHECK_KEYWORDS)
    explicit_udhaar = bool(token_set & EXPLICIT_UDAAR)

    if strong_payment and not explicit_udhaar:
        # "2000 rupay jama karwa diye, baqi baad mein" is a payment, not udhaar.
        out.intent = "RECORD_PAYMENT" if out.amount_pkr > 0 else "UNKNOWN"
    elif has_payment and not has_udhaar:
        out.intent = "RECORD_PAYMENT" if out.amount_pkr > 0 else "UNKNOWN"
    elif has_udhaar:
        out.intent = "ADD_UDHAAR" if (out.amount_pkr > 0 or items) else "CHECK_BALANCE"
    elif has_payment:
        out.intent = "RECORD_PAYMENT" if out.amount_pkr > 0 else "UNKNOWN"
    elif has_check and out.amount_pkr == 0:
        out.intent = "CHECK_BALANCE"
    elif out.amount_pkr > 0:
        out.intent = "RECORD_PAYMENT" if ("diye" in token_set or "diya" in token_set) else "ADD_UDHAAR"
    else:
        out.intent = "UNKNOWN"

    if out.intent in ("ADD_UDHAAR", "RECORD_PAYMENT") and out.amount_pkr <= 0:
        out.intent = "UNKNOWN"
        out.warnings.append("Raqam nahi mili. Dobara bolen: 'naam, 500 rupay udhaar'.")

    if out.intent == "UNKNOWN" and has_check:
        out.intent = "CHECK_BALANCE"

    if out.intent == "ADD_UDHAAR" and not items:
        out.warnings.append("Koi cheez nahi mili. Sirf raqam darj ho rahi hai.")

    if out.intent == "UNKNOWN" and not out.warnings:
        out.warnings.append(
            "Baat samajh nahi aayi. Dobara bolen: customer ka naam, raqam aur cheez."
        )

    out.items = items
    out.confirmation_message_urdu = build_confirmation(
        out, current_balance_pkr=current_balance_pkr
    )
    out.confidence_score = _rule_confidence(out, bool(known_customers))
    return out


def _rule_confidence(entry: ParsedEntry, has_known_customers: bool) -> float:
    score = 0.45
    if entry.amount_pkr > 0:
        score += 0.25
    if entry.customer_name:
        score += 0.15
    if entry.items:
        score += 0.1
    if entry.intent == "UNKNOWN":
        score -= 0.3
    if "Raqam saaf nahi boli gayi; sab se bari raqam li gayi hai." in entry.warnings:
        score -= 0.15
    if has_known_customers and entry.customer_name:
        score += 0.03
    return round(max(0.05, min(0.95, score)), 2)


def format_pkr(amount: float) -> str:
    return f"{amount:,.0f}"


def items_phrase(items: list[dict]) -> str:
    parts = []
    for item in items:
        qty = item.get("quantity", 0)
        qty_text = f"{qty:g}"
        parts.append(f"{qty_text} {item.get('unit', '')} {item.get('name', '')}".strip())
    return ", ".join(parts)


def build_confirmation(
    entry: ParsedEntry,
    current_balance_pkr: float | None = None,
) -> str:
    name = entry.customer_name or "Customer"
    amount = format_pkr(entry.amount_pkr)

    if entry.intent == "ADD_UDHAAR":
        extra = f" ({items_phrase(entry.items)})" if entry.items else ""
        msg = f"{name} ke khate mein {amount} PKR{extra} udhaar darj kar diye gaye hain."
        if current_balance_pkr is not None:
            closing = current_balance_pkr + entry.amount_pkr
            msg += f" Ab total baqaya {format_pkr(closing)} PKR hai."
        return msg

    if entry.intent == "RECORD_PAYMENT":
        msg = f"{name} se {amount} PKR wasooli darj ho gayi."
        if current_balance_pkr is not None:
            closing = current_balance_pkr - entry.amount_pkr
            if closing > 0:
                msg += f" Baqi udhaar {format_pkr(closing)} PKR hai."
            elif abs(closing) < 0.01:
                msg += " Khata ab clear hai. Shukriya!"
            else:
                msg += f" {format_pkr(abs(closing))} PKR advance jama ho gaye hain."
        return msg

    if entry.intent == "CHECK_BALANCE":
        if current_balance_pkr is not None:
            return f"{name} ka baqaya {format_pkr(current_balance_pkr)} PKR hai."
        return f"{name} ka khata dekh rahe hain. Raqam jald batayi jayegi."

    return "Maazrat, baat samajh nahi aayi. Dobara bolen: naam, raqam aur cheez ke saath."
