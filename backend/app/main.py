"""FastAPI application for BolKhata AI."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ai_pipeline, auto_backup, ledger
from .ai_pipeline import ExtractedEntry, PipelineError
from .auth import authenticate, create_token, current_shop
from .config import settings
from .db import get_db, init_db
from .models import Customer, Shopkeeper, Transaction
from .schemas import (
    BackupIn,
    CommitIn,
    CustomerHistoryOut,
    CustomerOut,
    DashboardSummaryOut,
    HealthOut,
    ItemOut,
    LoginIn,
    LoginOut,
    OpeningImportIn,
    OpeningImportOut,
    ReminderOut,
    RestoreOut,
    TextEntryIn,
    TransactionChangeOut,
    TransactionEditIn,
    TransactionOut,
    VoiceEntryOut,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("bolkhata")

app = FastAPI(
    title="BolKhata AI",
    version="0.1.0",
    description="Urdu / Roman-Urdu voice-first udhaar khata and inventory API for Pakistani karyana stores.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    init_db()
    auto_backup.start_scheduler()
    logger.info("BolKhata ready. STT=%s LLM=%s", settings.resolved_stt_provider(), settings.resolved_llm_provider())


@app.exception_handler(PipelineError)
async def _pipeline_error_handler(_request, exc: PipelineError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.message, "code": exc.code},
    )


@app.exception_handler(ledger.LedgerError)
async def _ledger_error_handler(_request, exc: ledger.LedgerError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, "code": "ledger_error"})


# Login rate limit: 5 failed tries per minute from one IP, in memory only.
# A restart clears it. Tests clear it with reset_login_rate_limit().
_login_attempts: dict[str, list[float]] = defaultdict(list)


def _check_login_rate_limit(key: str) -> bool:
    """Drop tries older than a minute. Return False when this IP is over the limit."""
    now = time.time()
    attempts = [t for t in _login_attempts[key] if t > now - 60]
    _login_attempts[key] = attempts
    return len(attempts) < 5


def _record_login_failure(key: str) -> None:
    _login_attempts[key].append(time.time())


def reset_login_rate_limit() -> None:
    """Clear the in-memory login attempt store (used by tests)."""
    _login_attempts.clear()


def _client_ip(request: Request) -> str:
    """Real phone IP for the login rate limit.

    Behind the host proxy every phone looks like the proxy IP, so keying on
    that one address would let one bad phone block every shop. The proxy
    writes the real phone IP into X-Forwarded-For. Trust that header only
    when the direct peer is a trusted proxy (TRUSTED_PROXY_HOSTS, or "*"),
    otherwise a phone could forge a fresh IP on each try and skip the limit.
    With no proxy in front, fall back to the direct IP. "unknown" covers
    tests and odd requests with no IP at all.

    Read the chain from the right, not the left. Each proxy appends the peer
    it saw, so the right end is the hop our own proxy added. A phone can put
    anything it likes at the left end, so the left value is not safe to use.
    """
    direct = request.client.host if request.client and request.client.host else "unknown"
    trusted = [h.strip() for h in settings.trusted_proxy_hosts.split(",") if h.strip()]
    if "*" not in trusted and direct not in trusted:
        return direct

    # Walk the chain from the right. Skip known proxies and non-IP text; the
    # first address left is the phone. Nothing found means the direct IP.
    import ipaddress

    for part in reversed(request.headers.get("x-forwarded-for", "").split(",")):
        candidate = part.strip()
        if not candidate or candidate in trusted:
            continue
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            continue
        return candidate
    return direct


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _known_customer_names(db: Session, shopkeeper_id: int) -> list[str]:
    rows = db.scalars(select(Customer).where(Customer.shopkeeper_id == shopkeeper_id)).all()
    return [row.name for row in rows]


def _to_response(
    entry: ExtractedEntry,
    result: dict,
    committed: bool,
) -> VoiceEntryOut:
    customer = result["customer"]
    transaction = result["transaction"]
    return VoiceEntryOut(
        transcript=entry.transcript,
        stt_provider=entry.stt_provider,
        parser=entry.parser,
        intent=entry.intent,  # type: ignore[arg-type]
        customer_id=customer.id or None,
        customer_name=customer.name,
        customer_is_new=result["customer_is_new"],
        amount_pkr=round(float(entry.amount_pkr or 0), 2),
        items=entry.items,  # type: ignore[arg-type]
        confirmation_message_urdu=result["confirmation_message_urdu"],
        confidence_score=round(float(entry.confidence_score or 0), 2),
        current_balance_pkr=result["current_balance_pkr"],
        new_balance_pkr=result["new_balance_pkr"],
        committed=committed,
        transaction_id=transaction.id if transaction is not None else None,
        stock_changes=result["stock_changes"],  # type: ignore[arg-type]
        warnings=entry.warnings,
    )


def _save_entry(db: Session, shopkeeper_id: int, entry: ExtractedEntry, commit: bool) -> VoiceEntryOut:
    ledger.get_shop(db, shopkeeper_id)

    balance = None
    if entry.customer_name:
        existing = ledger.find_customer(db, shopkeeper_id, entry.customer_name)
        if existing is not None:
            balance = round(existing.total_balance_pkr, 2)

    result = ledger.apply_entry(db, shopkeeper_id, entry, commit=commit)
    if balance is not None and entry.intent in ("ADD_UDHAAR", "RECORD_PAYMENT"):
        # The message is built here, with the real opening balance.
        from .nlp_offline import build_confirmation

        result["confirmation_message_urdu"] = build_confirmation(entry, current_balance_pkr=balance)
    return _to_response(entry, result, committed=bool(commit and result["transaction"] is not None))


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@app.get("/api/health", response_model=HealthOut)
def health() -> HealthOut:
    return HealthOut(
        status="ok",
        database="sqlite" if settings.database_url.startswith("sqlite") else "postgres",
        stt_provider=settings.resolved_stt_provider(),
        llm_provider=settings.resolved_llm_provider(),
    )


@app.post("/api/login", response_model=LoginOut)
def login(payload: LoginIn, request: Request, db: Session = Depends(get_db)) -> LoginOut:
    """Exchange the shop username and password for a bearer token."""
    # One real phone IP (see _client_ip). "unknown" covers tests with no IP.
    key = _client_ip(request)
    if not _check_login_rate_limit(key):
        raise HTTPException(
            status_code=429,
            detail="Bahut zyada login koshishen. Thodi der baad try karen.",
            headers={"Retry-After": "60"},
        )
    # Wrong passwords count toward the limit. The right password does not.
    # A blocked (429) try does not count either, so it cannot extend the wait.
    shop = authenticate(db, payload.username, payload.password)
    if shop is None:
        _record_login_failure(key)
        raise HTTPException(
            status_code=401,
            detail="Username ya password galat hai.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return LoginOut(
        access_token=create_token(shop.id),
        shopkeeper_id=shop.id,
        shop_name=shop.shop_name,
        username=shop.username or payload.username,
    )


@app.post("/api/voice-entry", response_model=VoiceEntryOut)
async def voice_entry(
    audio: UploadFile = File(..., description="Voice note: m4a, mp3, wav, ogg or webm"),
    commit: bool = Form(False, description="true saves immediately; false returns a preview for the confirm modal"),
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> VoiceEntryOut:
    shop_id = shop.id
    payload = await audio.read()
    names = _known_customer_names(db, shop_id)

    entry = await ai_pipeline.process_voice(
        payload,
        filename=audio.filename or "voice.webm",
        known_customers=names,
    )
    logger.info(
        "voice-entry shop=%s intent=%s name=%s amount=%s parser=%s conf=%s",
        shop_id, entry.intent, entry.customer_name, entry.amount_pkr, entry.parser, entry.confidence_score,
    )
    return _save_entry(db, shop_id, entry, commit=commit)


@app.post("/api/voice-entry-text", response_model=VoiceEntryOut)
async def voice_entry_text(
    payload: TextEntryIn,
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> VoiceEntryOut:
    """Same pipeline without audio. Used by the demo text box and by tests."""
    names = _known_customer_names(db, shop.id)

    entry = await ai_pipeline.process_transcript_text(payload.transcript, names)
    if entry.intent == "UNKNOWN" and not payload.allow_unknown_customer:
        # Still return the preview so the UI can show the warning and let the
        # shopkeeper correct it, instead of throwing the voice note away.
        balance = None
        if entry.customer_name:
            existing = ledger.find_customer(db, shop.id, entry.customer_name)
            balance = round(existing.total_balance_pkr, 2) if existing else 0.0
        return VoiceEntryOut(
            transcript=entry.transcript,
            stt_provider=entry.stt_provider,
            parser=entry.parser,
            intent="UNKNOWN",
            customer_name=entry.customer_name,
            amount_pkr=entry.amount_pkr,
            items=entry.items,  # type: ignore[arg-type]
            confirmation_message_urdu=entry.confirmation_message_urdu,
            confidence_score=entry.confidence_score,
            current_balance_pkr=balance,
            warnings=entry.warnings,
        )
    return _save_entry(db, shop.id, entry, commit=payload.commit)


@app.post("/api/voice-entry/commit", response_model=VoiceEntryOut)
def commit_entry(
    payload: CommitIn,
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> VoiceEntryOut:
    """Save a preview after the shopkeeper taps 'Theek Hai'."""
    shop_id = shop.id

    entry = ExtractedEntry(
        transcript=payload.raw_transcript,
        stt_provider="text",
        parser="manual-confirm",
        intent=payload.intent,
        customer_name=payload.customer_name,
        amount_pkr=payload.amount_pkr,
        items=[item.model_dump() for item in payload.items],
        confidence_score=payload.confidence_score,
        warnings=[],
    )

    if entry.customer_name:
        existing = ledger.find_customer(db, shop_id, entry.customer_name)
        balance = existing.total_balance_pkr if existing else 0.0
        from .nlp_offline import build_confirmation

        entry.confirmation_message_urdu = (
            payload.confirmation_message_urdu
            or build_confirmation(entry, current_balance_pkr=balance)
        )

    result = ledger.apply_entry(db, shop_id, entry, commit=True, client_id=payload.client_id)
    # CHECK_BALANCE writes nothing, so it is never "committed".
    return _to_response(entry, result, committed=result["transaction"] is not None)


@app.post("/api/opening-customers", response_model=OpeningImportOut)
def import_opening_customers(
    payload: OpeningImportIn,
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> OpeningImportOut:
    """Enter paper-khata balances. A new shop starts from these, not zero."""
    rows = [row.model_dump() for row in payload.customers]
    return OpeningImportOut(**ledger.add_opening_customers(db, shop.id, rows))


@app.get("/api/customers", response_model=list[CustomerOut])
def list_customers(
    search: str | None = Query(None, max_length=80),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> list[CustomerOut]:
    stmt = (
        select(Customer)
        .where(Customer.shopkeeper_id == shop.id)
        .order_by(Customer.total_balance_pkr.desc(), Customer.name.asc())
        .limit(limit)
    )
    if search and search.strip():
        stmt = stmt.where(Customer.name.ilike(f"%{search.strip()}%"))

    customers = db.scalars(stmt).all()
    last_seen: dict[int, object] = {}
    if customers:
        rows = db.scalars(
            select(Transaction).where(Transaction.customer_id.in_([c.id for c in customers]))
        ).all()
        for row in rows:
            prev = last_seen.get(row.customer_id)
            if prev is None or row.created_at > prev:  # type: ignore[operator]
                last_seen[row.customer_id] = row.created_at

    return [
        CustomerOut(
            id=c.id,
            name=c.name,
            phone_number=c.phone_number,
            total_balance_pkr=round(c.total_balance_pkr, 2),
            last_transaction_at=last_seen.get(c.id),  # type: ignore[arg-type]
        )
        for c in customers
    ]


def _transaction_out(tx) -> TransactionOut:
    out = TransactionOut.model_validate(tx)
    if tx.type == "UDHAAR_GIVEN":
        out.items = [ItemOut.model_validate(item) for item in ledger.decode_items(tx)]
    return out


@app.get("/api/customers/{customer_id}/transactions", response_model=CustomerHistoryOut)
def customer_history(
    customer_id: int,
    limit: int = Query(100, ge=1, le=300),
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> CustomerHistoryOut:
    """Every saved entry of one customer, newest first."""
    result = ledger.customer_history(db, shop.id, customer_id, limit)
    customer = result["customer"]
    return CustomerHistoryOut(
        customer_id=customer.id,
        customer_name=customer.name,
        balance_pkr=result["balance"],
        transactions=[_transaction_out(tx) for tx in result["transactions"]],
    )


@app.patch("/api/transactions/{transaction_id}", response_model=TransactionChangeOut)
def edit_transaction(
    transaction_id: int,
    payload: TransactionEditIn,
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> TransactionChangeOut:
    """Fix a wrong entry. The balance moves by the difference only."""
    result = ledger.edit_transaction(
        db,
        shop.id,
        transaction_id,
        tx_type=payload.type,
        amount_pkr=payload.amount_pkr,
        items_summary=payload.items_summary,
        items=[item.model_dump() for item in payload.items] if payload.items is not None else None,
        raw_transcript=payload.raw_transcript,
    )
    changed = result["transaction"]
    return TransactionChangeOut(
        transaction=_transaction_out(changed) if changed is not None else None,
        customer_id=result["customer"].id,
        customer_name=result["customer"].name,
        deleted=False,
        balance_pkr=result["balance"],
        stock_changes=result.get("stock_changes", []),
    )


@app.delete("/api/transactions/{transaction_id}", response_model=TransactionChangeOut)
def delete_transaction(
    transaction_id: int,
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> TransactionChangeOut:
    """Remove a wrong entry and take its amount back out of the balance."""
    result = ledger.delete_transaction(db, shop.id, transaction_id)
    return TransactionChangeOut(
        transaction=None,
        customer_id=result["customer"].id,
        customer_name=result["customer"].name,
        deleted=True,
        balance_pkr=result["balance"],
        stock_changes=result.get("stock_changes", []),
    )


@app.get("/api/backup")
def export_backup(
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> JSONResponse:
    """Download the whole khata as one JSON file the shopkeeper can keep."""
    data = ledger.build_backup(db, shop)
    stamp = datetime.now(timezone.utc).date().isoformat()
    return JSONResponse(
        content=data,
        headers={"Content-Disposition": f'attachment; filename="bolkhata-backup-{stamp}.json"'},
    )


@app.post("/api/restore", response_model=RestoreOut)
def restore_backup(
    payload: BackupIn,
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> RestoreOut:
    """Load a backup file back into this shop. Replaces the current khata."""
    return RestoreOut(**ledger.restore_backup(db, shop, payload))


@app.get("/api/dashboard-summary", response_model=DashboardSummaryOut)
def dashboard_summary(
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> DashboardSummaryOut:
    return DashboardSummaryOut(**ledger.dashboard_metrics(db, shop.id))


@app.post("/api/send-reminder/{customer_id}", response_model=ReminderOut)
def send_reminder(
    customer_id: int,
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> ReminderOut:
    customer = db.get(Customer, customer_id)
    if customer is None or customer.shopkeeper_id != shop.id:
        raise HTTPException(status_code=404, detail="Customer nahi mila.")
    data = ledger.build_reminder(db, customer)
    return ReminderOut(**data)


@app.get("/api/inventory")
def inventory(
    db: Session = Depends(get_db),
    shop: Shopkeeper = Depends(current_shop),
) -> list[dict]:
    from .models import InventoryItem

    items = db.scalars(
        select(InventoryItem)
        .where(InventoryItem.shopkeeper_id == shop.id)
        .order_by(InventoryItem.item_name)
    ).all()
    return [
        {
            "id": i.id,
            "item_name": i.item_name,
            "unit": i.unit,
            "stock_quantity": i.stock_quantity,
            "low_stock_threshold": i.low_stock_threshold,
            "is_low": i.stock_quantity <= i.low_stock_threshold,
        }
        for i in items
    ]


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
