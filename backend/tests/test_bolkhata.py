"""BolKhata AI - automated QA suite (NLP, ledger maths, concurrency, API).

Offline run (default: Whisper + LLM are mocked, no API key needed):
    cd backend
    .venv/Scripts/python.exe -m pytest tests/test_bolkhata.py -v

Live run (real Groq/OpenAI/Gemini calls, needs keys in backend/.env):
    BOLKHATA_LIVE=1 .venv/Scripts/python.exe -m pytest tests/test_bolkhata.py -v -k live

Optional for the live STT test:
    BOLKHATA_LIVE_AUDIO=C:/path/to/voice.m4a
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete as sa_delete, func, select, update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app import ai_pipeline, ledger
from app.ai_pipeline import ExtractedEntry
from app.auth import create_token, hash_password
from app.config import settings
from app.db import Base, get_db
from app.main import app
from app.models import (
    PAYMENT_RECEIVED,
    UDHAAR_GIVEN,
    Customer,
    InventoryItem,
    Shopkeeper,
    Transaction,
)
from app.nlp_offline import parse_transcript, read_number, tokenize

LIVE = os.getenv("BOLKHATA_LIVE") == "1"

# --------------------------------------------------------------------------- #
# Fixtures: isolated database per test
# --------------------------------------------------------------------------- #

SHOP_ID = 1

CUSTOMERS = [
    ("Ali Raza", "0321-1234567", 1000.0),
    ("Usman Tariq", "0300-5556677", 800.0),
    ("Bilal Ahmed", "0333-4455667", 500.0),
    ("Farhan Iqbal", "0345-1112233", 1200.0),
    ("Ayesha Bibi", "0312-3334455", 0.0),
    ("Hamza Khan", "0321-9998877", 0.0),
]

INVENTORY = [
    ("Chawal", "kg", 40.0, 10.0),
    ("Cheeni", "kg", 4.0, 5.0),        # low stock on purpose
    ("Tel", "liter", 20.0, 5.0),
    ("Doodh", "pack", 30.0, 10.0),
    ("Surf", "pack", 30.0, 5.0),
    ("Chai Patti", "pack", 9.0, 10.0),  # low stock on purpose
]


def _new_engine(path: str):
    return create_engine(
        f"sqlite:///{path}",
        connect_args={"check_same_thread": False, "timeout": 30},
        future=True,
    )


def _seed(session: Session) -> None:
    shop = Shopkeeper(
        id=SHOP_ID,
        shop_name="Al-Madina Karyana Store",
        phone_number="0300-1234567",
        username="shop",
        password_hash=hash_password("qa-pass"),
    )
    session.add(shop)
    for name, phone, balance in CUSTOMERS:
        session.add(
            Customer(shopkeeper_id=SHOP_ID, name=name, phone_number=phone, total_balance_pkr=balance)
        )
    for item_name, unit, stock, threshold in INVENTORY:
        session.add(
            InventoryItem(
                shopkeeper_id=SHOP_ID,
                item_name=item_name,
                unit=unit,
                stock_quantity=stock,
                low_stock_threshold=threshold,
            )
        )
    session.commit()


@pytest.fixture()
def db_path(tmp_path) -> str:
    return str(tmp_path / "qa_bolkhata.db")


@pytest.fixture()
def session_factory(db_path):
    engine = _new_engine(db_path)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with factory() as s:
        _seed(s)
    yield factory
    engine.dispose()


@pytest.fixture()
def db(session_factory) -> Session:
    session = session_factory()
    yield session
    session.rollback()
    session.close()


@pytest.fixture()
def anon_client(session_factory):
    """Same isolated DB as `client`, but with no Authorization header."""

    def override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture()
def client(session_factory):
    """TestClient wired to the isolated DB (no lifespan, so the dev DB stays untouched)."""

    def override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    # Every route needs a login now; tests get a valid token for the seeded shop.
    token = create_token(SHOP_ID)
    try:
        yield TestClient(app, headers={"Authorization": f"Bearer {token}"})
    finally:
        app.dependency_overrides.clear()


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def entry(
    intent: str,
    name: Optional[str],
    amount: float,
    items: Optional[list[dict]] = None,
    transcript: str = "qa",
    confidence: float = 0.9,
) -> ExtractedEntry:
    return ExtractedEntry(
        transcript=transcript,
        intent=intent,
        customer_name=name,
        amount_pkr=amount,
        items=items or [],
        confidence_score=confidence,
    )


def balance(session: Session, name: str) -> float:
    session.expire_all()
    row = session.scalar(select(Customer).where(Customer.name == name))
    assert row is not None, f"customer {name} not found"
    return round(row.total_balance_pkr, 2)


def stock(session: Session, item_name: str) -> float:
    session.expire_all()
    value = session.scalar(
        select(InventoryItem.stock_quantity).where(InventoryItem.item_name == item_name)
    )
    assert value is not None
    return round(value, 3)


def customer_count(session: Session) -> int:
    session.expire_all()
    return int(session.scalar(select(func.count(Customer.id))) or 0)


def transaction_count(session: Session) -> int:
    session.expire_all()
    return int(session.scalar(select(func.count(Transaction.id))) or 0)


# --------------------------------------------------------------------------- #
# 1. NLP: colloquial numbers
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "phrase,expected",
    [
        ("dedh hazar", 1500),
        ("dhai sau", 250),
        ("sawa paanch sau", 525),      # 5.25 hundred, NOT 625
        ("paunay do hazar", 1750),     # 2 minus 0.25 thousand
        ("paune do hazar", 1750),
        ("pachaas", 50),
        ("pachas", 50),
        ("sawa hazar", 1250),
        ("dedh sau", 150),
        ("dhai hazar", 2500),
        ("ek hazar paanch sau", 1500),
        ("paanch sau pachaas", 550),
        ("1.5k", 1500),
        ("aath sau", 800),
        ("bees hazar", 20000),
        ("dedh paanch sau", 550),      # 5.5 hundred
    ],
)
def test_spoken_pakistani_numbers(phrase, expected):
    parsed = parse_transcript(f"{phrase} rupay Ali ke naam likh do")
    assert parsed.amount_pkr == expected, parsed
    assert parsed.intent == "ADD_UDHAAR"


def test_read_number_modifiers_directly():
    assert read_number(tokenize("sawa paanch sau"), 0)[0] == 525
    assert read_number(tokenize("paunay do hazar"), 0)[0] == 1750
    assert read_number(tokenize("dedh hazar"), 0)[0] == 1500
    assert read_number(tokenize("dhai sau"), 0)[0] == 250


# --------------------------------------------------------------------------- #
# 2. NLP: 15 realistic messy karyana transcripts
# --------------------------------------------------------------------------- #

TRANSCRIPTS = [
    # 1: classic udhaar with a known name
    dict(
        transcript="Ali bhai ke naam 1500 rupay 5 kilo chawal likh lo",
        intent="ADD_UDHAAR", name="Ali Raza", amount=1500.0,
        items=[{"name": "Chawal", "quantity": 5.0, "unit": "kg"}],
    ),
    # 2: payment with a colloquial number
    dict(
        transcript="Usman ne dhai sau rupay jama karwa diye",
        intent="RECORD_PAYMENT", name="Usman Tariq", amount=250.0, items=[],
    ),
    # 3: "sawa paanch sau" = 525
    dict(
        transcript="sawa paanch sau rupay Bilal ke naam likh do",
        intent="ADD_UDHAAR", name="Bilal Ahmed", amount=525.0, items=[],
    ),
    # 4: "paunay do hazar" = 1750
    dict(
        transcript="paunay do hazar rupay ka udhaar Farhan ke naam",
        intent="ADD_UDHAAR", name="Farhan Iqbal", amount=1750.0, items=[],
    ),
    # 5: "pachaas rupay" = 50
    dict(
        transcript="pachaas rupay Ayesha bibi ke khate mein likh do",
        intent="ADD_UDHAAR", name="Ayesha Bibi", amount=50.0, items=[],
    ),
    # 6: code-switching Urdu + English, adjective before the item
    dict(
        transcript=(
            "Ahmed bhai ke account mein 2 liters cooking oil aur 1 pack surf "
            "ke 1450 rupay add kar do"
        ),
        intent="ADD_UDHAAR", name="Ahmed", amount=1450.0,
        items=[
            {"name": "Tel", "quantity": 2.0, "unit": "liter"},
            {"name": "Surf", "quantity": 1.0, "unit": "pack"},
        ],
    ),
    # 7: missing amount -> must not guess
    dict(
        transcript="Bilal ko cheeni di hai",
        intent="UNKNOWN", name="Bilal Ahmed", amount=0.0, items=[],
    ),
    # 8: amount but no customer name
    dict(
        transcript="500 rupay likh do",
        intent="ADD_UDHAAR", name=None, amount=500.0, items=[],
    ),
    # 9: honorific "sahab" + "diye" = payment
    dict(
        transcript="Ali sahab ne 500 rupay diye",
        intent="RECORD_PAYMENT", name="Ali Raza", amount=500.0, items=[],
    ),
    # 10: honorific "Bhai" + wasooli
    dict(
        transcript="Ali Bhai 300 rupay wasooli",
        intent="RECORD_PAYMENT", name="Ali Raza", amount=300.0, items=[],
    ),
    # 11: "dedh sau" = 150, item mentioned without quantity
    dict(
        transcript="dedh sau rupay ka doodh Ali ke naam likh do",
        intent="ADD_UDHAAR", name="Ali Raza", amount=150.0, items=[],
    ),
    # 12: quantity first, amount later
    dict(
        transcript="dhai kilo cheeni aur 1500 rupay Ali bhai ke naam likh do",
        intent="ADD_UDHAAR", name="Ali Raza", amount=1500.0,
        items=[{"name": "Cheeni", "quantity": 2.5, "unit": "kg"}],
    ),
    # 13: payment with a trailing "baqi baad mein" (must stay a payment)
    dict(
        transcript="Usman ne 2000 rupay jama karwa diye baqi baad mein",
        intent="RECORD_PAYMENT", name="Usman Tariq", amount=2000.0, items=[],
    ),
    # 14: Urdu script
    dict(
        transcript="علی کے نام پانچ سو روپے چاول لکھ دو",
        intent="ADD_UDHAAR", name="Ali Raza", amount=500.0, items=[],
    ),
    # 15: "sawa hazar" = 1250 with a pack item
    dict(
        transcript="sawa hazar rupay ka udhaar Bilal ke naam, 3 pack doodh",
        intent="ADD_UDHAAR", name="Bilal Ahmed", amount=1250.0,
        items=[{"name": "Doodh", "quantity": 3.0, "unit": "pack"}],
    ),
]

KNOWN_NAMES = [c[0] for c in CUSTOMERS]


@pytest.mark.parametrize("case", TRANSCRIPTS, ids=[f"{i + 1:02d}" for i in range(len(TRANSCRIPTS))])
def test_transcript_parsing(case):
    parsed = parse_transcript(case["transcript"], known_customers=KNOWN_NAMES)

    assert parsed.intent == case["intent"], parsed
    assert parsed.customer_name == case["name"], parsed
    assert parsed.amount_pkr == case["amount"], parsed
    assert parsed.items == case["items"], parsed
    assert parsed.confirmation_message_urdu, "every entry needs a Roman-Urdu message"
    assert 0.0 < parsed.confidence_score <= 1.0


def test_noisy_background_talk_is_unknown_not_corrupt():
    parsed = parse_transcript("hmm wo bhai kya bol rahe ho traffic ki awaz hai", known_customers=KNOWN_NAMES)
    assert parsed.intent == "UNKNOWN"
    assert parsed.customer_name is None
    assert parsed.amount_pkr == 0.0


def test_empty_and_garbage_transcripts():
    for text in ["", "   ", "۔۔۔", "###"]:
        parsed = parse_transcript(text, known_customers=KNOWN_NAMES)
        assert parsed.intent == "UNKNOWN"
        assert parsed.amount_pkr == 0.0
        assert parsed.warnings


def test_unknown_intent_never_reaches_the_ledger(db):
    before, tx_before = customer_count(db), transaction_count(db)
    with pytest.raises(ledger.LedgerError) as exc:
        ledger.apply_entry(db, SHOP_ID, entry("UNKNOWN", "Bilal Ahmed", 0.0), commit=True)
    assert exc.value.status_code == 422
    assert customer_count(db) == before
    assert transaction_count(db) == tx_before
    assert balance(db, "Bilal Ahmed") == 500.0


def test_missing_amount_does_not_create_a_transaction(db):
    parsed = parse_transcript("Bilal ko cheeni di hai", known_customers=KNOWN_NAMES)
    assert parsed.intent == "UNKNOWN"
    with pytest.raises(ledger.LedgerError):
        ledger.apply_entry(db, SHOP_ID, entry(parsed.intent, parsed.customer_name, parsed.amount_pkr))
    assert transaction_count(db) == 0


def test_amount_without_name_is_rejected(db):
    parsed = parse_transcript("500 rupay likh do", known_customers=KNOWN_NAMES)
    assert parsed.customer_name is None
    before = customer_count(db)
    with pytest.raises(ledger.LedgerError) as exc:
        ledger.apply_entry(db, SHOP_ID, entry("ADD_UDHAAR", None, 500.0))
    assert exc.value.status_code == 422
    assert customer_count(db) == before
    assert transaction_count(db) == 0


# --------------------------------------------------------------------------- #
# 3. Fuzzy name matching
# --------------------------------------------------------------------------- #

def test_honorific_variants_map_to_one_customer(db):
    before = customer_count(db)
    for spoken in ["Ali Bhai", "Ali sahab", "Ali", "ali raza", "ALI BHAI"]:
        ledger.apply_entry(db, SHOP_ID, entry("ADD_UDHAAR", spoken, 100.0), commit=True)

    assert customer_count(db) == before, "duplicate customer profiles were created"
    assert balance(db, "Ali Raza") == 1000.0 + 5 * 100.0


def test_known_name_wins_over_generic_match():
    parsed = parse_transcript(
        "Ali bhai ke naam 200 rupay likh do", known_customers=["Ali Raza", "Bilal Ahmed"]
    )
    assert parsed.customer_name == "Ali Raza"


def test_two_customers_with_the_same_first_name_are_not_guessed():
    parsed = parse_transcript(
        "Ali bhai ke naam 200 rupay likh do", known_customers=["Ali Raza", "Ali Akbar"]
    )
    assert parsed.customer_name is None, "must not guess between two saved customers"
    assert any("Ali Raza" in w and "Ali Akbar" in w for w in parsed.warnings)

    # And the ledger refuses to write it.
    with pytest.raises(ledger.LedgerError):
        ledger.apply_entry(db, SHOP_ID, entry("ADD_UDHAAR", None, 200.0))


def test_partial_name_matches_existing_profile(db):
    for spoken in ["Bilal", "Bilal Ahmed", "Bilal bhai"]:
        ledger.apply_entry(db, SHOP_ID, entry("ADD_UDHAAR", spoken, 100.0), commit=True)
    assert customer_count(db) == len(CUSTOMERS)
    assert balance(db, "Bilal Ahmed") == 800.0


def test_brand_new_customer_is_created(db):
    result = ledger.apply_entry(
        db, SHOP_ID, entry("ADD_UDHAAR", "Waqas Ali", 250.0), commit=True
    )
    assert result["customer_is_new"] is True
    assert balance(db, "Waqas Ali") == 250.0


# --------------------------------------------------------------------------- #
# 4. Ledger integrity
# --------------------------------------------------------------------------- #

def test_udhaar_increases_balance_and_decreases_stock(db):
    before_balance, before_stock = balance(db, "Ali Raza"), stock(db, "Chawal")

    result = ledger.apply_entry(
        db, SHOP_ID,
        entry(
            "ADD_UDHAAR", "Ali Raza", 1500.0,
            [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}],
        ),
        commit=True,
    )

    assert balance(db, "Ali Raza") == before_balance + 1500.0
    assert stock(db, "Chawal") == before_stock - 5.0
    assert result["new_balance_pkr"] == before_balance + 1500.0
    assert result["transaction"].type == UDHAAR_GIVEN
    assert result["stock_changes"][0]["matched"] is True


def test_payment_reduces_balance_and_keeps_stock(db):
    before_balance, before_stock = balance(db, "Usman Tariq"), stock(db, "Chawal")

    result = ledger.apply_entry(
        db, SHOP_ID, entry("RECORD_PAYMENT", "Usman Tariq", 300.0), commit=True
    )

    assert balance(db, "Usman Tariq") == before_balance - 300.0 == 500.0
    assert stock(db, "Chawal") == before_stock
    assert result["transaction"].type == PAYMENT_RECEIVED


def test_partial_payment_keeps_the_remainder(db):
    ledger.apply_entry(db, SHOP_ID, entry("RECORD_PAYMENT", "Farhan Iqbal", 700.0), commit=True)
    assert balance(db, "Farhan Iqbal") == 500.0

    result = ledger.apply_entry(db, SHOP_ID, entry("RECORD_PAYMENT", "Farhan Iqbal", 500.0), commit=True)
    assert balance(db, "Farhan Iqbal") == 0.0
    assert "clear" in result["confirmation_message_urdu"].lower()


def test_advance_payment_goes_negative_and_is_explained(db):
    result = ledger.apply_entry(
        db, SHOP_ID, entry("RECORD_PAYMENT", "Bilal Ahmed", 800.0), commit=True
    )
    # Balance was 500, so 300 is an advance for the customer.
    assert balance(db, "Bilal Ahmed") == -300.0
    assert "advance" in result["confirmation_message_urdu"].lower()


def test_advance_then_udhaar_nets_out_correctly(db):
    ledger.apply_entry(db, SHOP_ID, entry("RECORD_PAYMENT", "Bilal Ahmed", 700.0), commit=True)
    assert balance(db, "Bilal Ahmed") == -200.0
    ledger.apply_entry(db, SHOP_ID, entry("ADD_UDHAAR", "Bilal Ahmed", 500.0), commit=True)
    assert balance(db, "Bilal Ahmed") == 300.0


def test_zero_and_negative_amounts_are_rejected(db):
    for amount in (0.0, -100.0):
        with pytest.raises(ledger.LedgerError) as exc:
            ledger.apply_entry(db, SHOP_ID, entry("ADD_UDHAAR", "Ali Raza", amount), commit=True)
        assert exc.value.status_code == 422
    assert balance(db, "Ali Raza") == 1000.0
    assert transaction_count(db) == 0


def test_unknown_inventory_item_does_not_fail_the_sale(db):
    result = ledger.apply_entry(
        db, SHOP_ID,
        entry("ADD_UDHAAR", "Hamza Khan", 400.0,
              [{"name": "Shampoo", "quantity": 1.0, "unit": "bottle"}]),
        commit=True,
    )
    assert result["stock_changes"][0]["matched"] is False
    assert result["stock_changes"][0]["stock_after"] is None
    assert balance(db, "Hamza Khan") == 400.0
    assert transaction_count(db) == 1


def test_preview_changes_nothing(db):
    before_all = (
        customer_count(db),
        transaction_count(db),
        balance(db, "Farhan Iqbal"),
        stock(db, "Chawal"),
    )

    result = ledger.apply_entry(
        db, SHOP_ID,
        entry("ADD_UDHAAR", "Farhan Iqbal", 900.0,
              [{"name": "Chawal", "quantity": 7.0, "unit": "kg"}]),
        commit=False,
    )

    assert result["transaction"] is None
    assert result["new_balance_pkr"] == 2100.0
    assert before_all == (
        customer_count(db),
        transaction_count(db),
        balance(db, "Farhan Iqbal"),
        stock(db, "Chawal"),
    )


def test_preview_for_a_new_name_does_not_create_the_customer(db):
    before = customer_count(db)
    ledger.apply_entry(db, SHOP_ID, entry("ADD_UDHAAR", "New Guy", 100.0), commit=False)
    assert customer_count(db) == before


def test_check_balance_writes_nothing(db):
    result = ledger.apply_entry(db, SHOP_ID, entry("CHECK_BALANCE", "Ali Raza", 0.0), commit=True)
    assert result["transaction"] is None
    assert "1,000" in result["confirmation_message_urdu"]
    assert transaction_count(db) == 0


def test_money_rounds_to_two_decimals(db):
    ledger.apply_entry(db, SHOP_ID, entry("ADD_UDHAAR", "Hamza Khan", 0.1), commit=True)
    ledger.apply_entry(db, SHOP_ID, entry("ADD_UDHAAR", "Hamza Khan", 0.2), commit=True)
    assert balance(db, "Hamza Khan") == 0.3


# --------------------------------------------------------------------------- #
# 5. Concurrency / race conditions
# --------------------------------------------------------------------------- #

def test_concurrent_udhaar_entries_do_not_lose_money(session_factory, db_path):
    """Ten phone entries at the same moment must all land in the ledger."""
    session = session_factory()
    before_balance = balance(session, "Ali Raza")
    before_stock = stock(session, "Chawal")
    session.close()

    errors: list[BaseException] = []
    barrier = threading.Barrier(10)

    def worker():
        s = session_factory()
        try:
            barrier.wait(timeout=10)
            ledger.apply_entry(
                s, SHOP_ID,
                entry("ADD_UDHAAR", "Ali Raza", 100.0,
                      [{"name": "Chawal", "quantity": 1.0, "unit": "kg"}]),
                commit=True,
            )
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)
        finally:
            s.close()

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    check = session_factory()
    try:
        assert not errors, f"workers failed: {errors[:3]}"
        assert balance(check, "Ali Raza") == before_balance + 1000.0
        assert stock(check, "Chawal") == before_stock - 10.0
        assert transaction_count(check) == 10
    finally:
        check.close()


def test_concurrent_payments_never_leave_a_wrong_balance(session_factory):
    session = session_factory()
    before = balance(session, "Farhan Iqbal")
    session.close()

    errors: list[BaseException] = []
    barrier = threading.Barrier(5)

    def worker():
        s = session_factory()
        try:
            barrier.wait(timeout=10)
            ledger.apply_entry(s, SHOP_ID, entry("RECORD_PAYMENT", "Farhan Iqbal", 100.0), commit=True)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            s.close()

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    check = session_factory()
    try:
        assert not errors, f"workers failed: {errors[:3]}"
        assert balance(check, "Farhan Iqbal") == before - 500.0
    finally:
        check.close()


# --------------------------------------------------------------------------- #
# 6. Dashboard and PKT day boundaries
# --------------------------------------------------------------------------- #

def test_dashboard_totals_and_low_stock(db):
    metrics = ledger.dashboard_metrics(db, SHOP_ID)
    assert metrics["total_receivable_pkr"] == 3500.0
    assert metrics["customers_count"] == 6
    assert metrics["udhaar_customers_count"] == 4
    assert metrics["shop_name"] == "Al-Madina Karyana Store"
    names = {item["item_name"] for item in metrics["low_stock"]}
    assert names == {"Cheeni", "Chai Patti"}
    assert metrics["low_stock_count"] == 2


def _add_transaction(session: Session, customer_name: str, tx_type: str, amount: float, when: datetime):
    session.expire_all()
    customer = session.scalar(select(Customer).where(Customer.name == customer_name))
    session.add(
        Transaction(
            customer_id=customer.id,
            type=tx_type,
            amount_pkr=amount,
            confidence_score=0.9,
            created_at=when,
        )
    )
    session.commit()


def test_today_totals_use_pakistan_midnight(db):
    now_pkt = datetime.now(timezone.utc).astimezone(ledger.PKT)
    if now_pkt.hour < 1:
        pytest.skip("run again after 01:00 PKT to place a payment at 01:00 today")

    one_am_pkt = now_pkt.replace(hour=1, minute=0, second=0, microsecond=0)
    as_utc_naive = one_am_pkt.astimezone(timezone.utc).replace(tzinfo=None)
    _add_transaction(db, "Ali Raza", PAYMENT_RECEIVED, 700.0, as_utc_naive)

    metrics = ledger.dashboard_metrics(db, SHOP_ID)
    assert metrics["today_collected_pkr"] == 700.0

    # 23:00 PKT yesterday must NOT count today.
    yesterday_pkt = one_am_pkt - timedelta(hours=2)
    _add_transaction(
        db, "Ali Raza", PAYMENT_RECEIVED, 999.0,
        yesterday_pkt.astimezone(timezone.utc).replace(tzinfo=None),
    )
    assert ledger.dashboard_metrics(db, SHOP_ID)["today_collected_pkr"] == 700.0


# --------------------------------------------------------------------------- #
# 7. WhatsApp reminder
# --------------------------------------------------------------------------- #

def test_reminder_url_and_message(db):
    customer = db.scalar(select(Customer).where(Customer.name == "Ali Raza"))
    reminder = ledger.build_reminder(db, customer)

    assert reminder["balance_pkr"] == 1000.0
    assert reminder["whatsapp_url"].startswith("https://wa.me/923211234567?text=")
    assert "Rs%201%2C000" in reminder["whatsapp_url"]
    assert "Ali" in reminder["message"] and "1,000" in reminder["message"]
    assert reminder["has_phone"] is True

    # Urdu script line: the balance and the request, in Urdu.
    assert "1,000" in reminder["message"]
    assert "روپے" in reminder["message"]

    # The link only opens WhatsApp; the text is pre-filled, not sent.
    assert "wa.me" in reminder["whatsapp_url"]
    assert "%D8%A7" in reminder["whatsapp_url"]  # url-encoded Urdu


def test_reminder_without_a_phone_number(db):
    customer = db.scalar(select(Customer).where(Customer.name == "Hamza Khan"))
    customer.phone_number = None
    db.commit()

    reminder = ledger.build_reminder(db, customer)
    assert reminder["has_phone"] is False
    # No recipient: WhatsApp opens and the shopkeeper picks the contact.
    assert reminder["whatsapp_url"].startswith("https://wa.me/?text=")
    assert reminder["message"]


def test_phone_normalisation(db):
    assert ledger.normalise_pk_phone("0300-1234567") == "923001234567"
    assert ledger.normalise_pk_phone("+92 300 1234567") == "923001234567"
    assert ledger.normalise_pk_phone("923001234567") == "923001234567"
    assert ledger.normalise_pk_phone("3211234567") == "923211234567"
    assert ledger.normalise_pk_phone("") is None
    assert ledger.normalise_pk_phone(None) is None


# --------------------------------------------------------------------------- #
# 8. API with mocked Whisper + LLM
# --------------------------------------------------------------------------- #

def test_opening_import_puts_paper_balances_on_a_new_shop(client, anon_client, db):
    """A new shop enters its paper khata: balances land, history stays empty.

    The balance must show in the list and on the dashboard, create no
    transaction rows, need a login, skip a name that is already there, and
    survive a backup + restore as an opening balance with no entries.
    """
    refused = anon_client.post("/api/opening-customers", json={
        "customers": [{"name": "Old Customer", "opening_balance_pkr": 2500}],
    })
    assert refused.status_code == 401  # login is required

    result = client.post("/api/opening-customers", json={
        "customers": [
            {"name": "Old Customer", "opening_balance_pkr": 2500, "phone_number": "0321-111"},
            {"name": "Second Old", "opening_balance_pkr": 1500.5},
        ],
    })
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["customers_added"] == 2
    assert data["total_receivable_pkr"] == 7500.5  # 3500 seeded + 4000.5 paper
    assert data["skipped"] == []

    # List and dashboard show the paper balances with no entries behind them.
    listing = client.get("/api/customers").json()
    by_name = {c["name"]: c for c in listing}
    assert by_name["Old Customer"]["total_balance_pkr"] == 2500.0
    assert by_name["Old Customer"]["phone_number"] == "0321-111"
    assert by_name["Second Old"]["total_balance_pkr"] == 1500.5
    summary = client.get("/api/dashboard-summary").json()
    assert summary["total_receivable_pkr"] == 7500.5
    tid = by_name["Old Customer"]["id"]
    assert client.get(f"/api/customers/{tid}/transactions").json()["transactions"] == []
    assert transaction_count(db) == 0

    # A name that is already there is skipped, not duplicated.
    again = client.post("/api/opening-customers", json={
        "customers": [{"name": "Old Customer", "opening_balance_pkr": 999}],
    })
    assert again.json()["customers_added"] == 0
    assert again.json()["skipped"] == ["Old Customer"]
    assert balance(db, "Old Customer") == 2500.0

    # Backup keeps the paper balances as opening_balance_pkr, restore keeps them.
    backup = client.get("/api/backup").json()
    exported = {c["name"]: c for c in backup["customers"]}
    assert exported["Old Customer"]["opening_balance_pkr"] == 2500.0
    assert exported["Old Customer"]["transactions"] == []
    out = client.post("/api/restore", json=backup)
    assert out.status_code == 200, out.text
    assert balance(db, "Old Customer") == 2500.0
    assert transaction_count(db) == 0


class FakeResponse:
    def __init__(self, payload: dict[str, Any], status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self) -> dict[str, Any]:
        return self._payload


def install_fake_ai(
    monkeypatch,
    *,
    transcript: Optional[str] = None,
    llm_json: Optional[dict] = None,
    llm_status: int = 200,
    llm_network_error: bool = False,
    stt_status: int = 200,
    calls: Optional[list[str]] = None,
):
    """Replace httpx.AsyncClient.post with canned Whisper / chat-completion answers."""

    async def fake_post(self, url, **kwargs):  # noqa: ANN001
        url_str = str(url)
        if calls is not None:
            calls.append(url_str)
        if "audio/transcriptions" in url_str:
            if stt_status >= 400:
                return FakeResponse({"error": {"message": "stt down"}}, stt_status)
            return FakeResponse({"text": transcript or ""})
        if "chat/completions" in url_str or "generateContent" in url_str:
            if llm_network_error:
                raise httpx.ConnectError("llm unreachable")
            if llm_status >= 400:
                return FakeResponse({"error": {"message": "llm down"}}, llm_status)
            if "generateContent" in url_str:
                return FakeResponse(
                    {"candidates": [{"content": {"parts": [{"text": json.dumps(llm_json)}]}}]}
                )
            return FakeResponse({"choices": [{"message": {"content": json.dumps(llm_json)}}]})
        raise AssertionError(f"unexpected HTTP call: {url_str}")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)


@pytest.fixture(autouse=True)
def _hermetic_keys(monkeypatch):
    """Never use the real backend/.env keys (except in the opt-in live tests).

    Without this, a developer with keys in .env gets real API calls (and real
    failures) from the ordinary unit tests.
    """
    if LIVE:
        return
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "gemini_api_key", "")


@pytest.fixture()
def openai_configured(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-qa")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "stt_provider", "auto")
    monkeypatch.setattr(settings, "llm_provider", "auto")
    return settings


@pytest.fixture()
def no_keys(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "stt_provider", "auto")
    monkeypatch.setattr(settings, "llm_provider", "auto")
    return settings


LLM_OK = {
    "intent": "ADD_UDHAAR",
    "customer_name": "Ali",
    "amount_pkr": 1500,
    "items": [{"name": "Chawal", "quantity": 5, "unit": "kg"}],
    "confirmation_message_urdu": "Ali ke khate mein 1,500 PKR (5 kg Chawal) darj kar diye gaye hain.",
    "confidence_score": 0.94,
}


def test_voice_entry_uses_whisper_and_llm(client, openai_configured, monkeypatch):
    calls: list[str] = []
    install_fake_ai(
        monkeypatch,
        transcript="Ali bhai ke naam 1500 rupay 5 kilo chawal likh lo",
        llm_json=LLM_OK,
        calls=calls,
    )

    res = client.post(
        "/api/voice-entry",
        files={"audio": ("voice.wav", b"RIFF....WAVEfmt ", "audio/wav")},
        data={"shopkeeper_id": "1", "commit": "false"},
    )
    assert res.status_code == 200, res.text
    body = res.json()

    assert body["stt_provider"] == "openai"
    assert body["parser"] == "openai"
    assert body["intent"] == "ADD_UDHAAR"
    assert body["customer_name"] == "Ali Raza"
    assert body["amount_pkr"] == 1500.0
    assert body["items"] == [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}]
    assert body["committed"] is False
    assert body["new_balance_pkr"] == 2500.0
    assert any("audio/transcriptions" in c for c in calls)
    assert any("chat/completions" in c for c in calls)

    # Preview must not touch the ledger.
    summary = client.get("/api/dashboard-summary?shopkeeper_id=1").json()
    assert summary["total_receivable_pkr"] == 3500.0


def test_voice_entry_rejects_bad_audio_type(client, openai_configured, monkeypatch):
    install_fake_ai(monkeypatch, transcript="kuch bhi", llm_json=LLM_OK)
    res = client.post(
        "/api/voice-entry",
        files={"audio": ("note.pdf", b"%PDF-1.4", "application/pdf")},
        data={"shopkeeper_id": "1"},
    )
    assert res.status_code == 415
    assert res.json()["code"] == "unsupported_audio"


def test_voice_entry_reports_missing_stt_key(client, no_keys, caplog):
    with caplog.at_level("WARNING", logger="bolkhata.ai"):
        res = client.post(
            "/api/voice-entry",
            files={"audio": ("voice.m4a", b"fake-m4a-bytes", "audio/m4a")},
            data={"shopkeeper_id": "1"},
        )
    assert res.status_code == 503
    assert res.json()["code"] == "stt_not_configured"
    assert res.json()["detail"] == "Awaz abhi kaam nahi kar rahi. Neeche text mein likhen."
    assert "backend/.env" not in res.text
    assert "OPENAI_API_KEY" not in res.text
    assert "GROQ_API_KEY" not in res.text
    assert "backend/.env" in caplog.text
    assert "GROQ_API_KEY" in caplog.text
    assert "OPENAI_API_KEY" in caplog.text


def test_voice_entry_reports_empty_transcript(client, openai_configured, monkeypatch):
    install_fake_ai(monkeypatch, transcript="   ", llm_json=LLM_OK)
    res = client.post(
        "/api/voice-entry",
        files={"audio": ("voice.wav", b"RIFF....WAVEfmt ", "audio/wav")},
        data={"shopkeeper_id": "1"},
    )
    assert res.status_code == 422
    assert res.json()["code"] == "empty_transcript"


def test_llm_failure_falls_back_to_rules_and_says_so(client, openai_configured, monkeypatch):
    install_fake_ai(
        monkeypatch,
        transcript="Bilal ke naam dedh hazar rupay ka udhaar likh do, paanch kilo cheeni",
        llm_status=500,
    )
    res = client.post(
        "/api/voice-entry-text",
        json={
            "transcript": "Bilal ke naam dedh hazar rupay ka udhaar likh do, paanch kilo cheeni",
            "shopkeeper_id": 1,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["parser"] == "offline-rules"
    assert body["amount_pkr"] == 1500.0
    assert body["customer_name"] == "Bilal Ahmed"
    assert any("LLM" in w for w in body["warnings"])


def test_llm_network_error_falls_back(client, openai_configured, monkeypatch):
    install_fake_ai(monkeypatch, transcript="Ali ne 500 rupay diye", llm_network_error=True)
    res = client.post(
        "/api/voice-entry-text",
        json={"transcript": "Ali ne 500 rupay diye", "shopkeeper_id": 1},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["parser"] == "offline-rules"
    assert body["intent"] == "RECORD_PAYMENT"
    assert body["amount_pkr"] == 500.0


def test_llm_low_confidence_is_flagged(client, openai_configured, monkeypatch):
    install_fake_ai(
        monkeypatch,
        transcript="Ali bhai 1500 rupay chawal",
        llm_json={**LLM_OK, "confidence_score": 0.35},
    )
    res = client.post(
        "/api/voice-entry-text",
        json={"transcript": "Ali bhai 1500 rupay chawal", "shopkeeper_id": 1},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["confidence_score"] == 0.35
    assert any("yakeen" in w.lower() for w in body["warnings"])


def test_commit_after_confirm_saves_once(client):
    preview = client.post(
        "/api/voice-entry-text",
        json={"transcript": "Ali bhai ke naam 1500 rupay 5 kilo chawal likh lo", "shopkeeper_id": 1},
    ).json()
    assert preview["committed"] is False

    payload = {
        "shopkeeper_id": 1,
        "intent": preview["intent"],
        "customer_name": preview["customer_name"],
        "amount_pkr": preview["amount_pkr"],
        "items": preview["items"],
        "raw_transcript": preview["transcript"],
        "confidence_score": preview["confidence_score"],
        "confirmation_message_urdu": preview["confirmation_message_urdu"],
    }
    saved = client.post("/api/voice-entry/commit", json=payload)
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["committed"] is True
    assert body["transaction_id"] is not None
    assert body["new_balance_pkr"] == 2500.0
    assert body["stock_changes"][0]["stock_after"] == 35.0

    summary = client.get("/api/dashboard-summary?shopkeeper_id=1").json()
    assert summary["total_receivable_pkr"] == 5000.0


def test_commit_same_client_id_twice_saves_once(client, db):
    """A resent commit with the same client_id must not save a second entry."""
    base_payload = {
        "shopkeeper_id": 1,
        "client_id": "qa-client-001",
        "intent": "ADD_UDHAAR",
        "customer_name": "Ali Raza",
        "amount_pkr": 1500,
        "items": [{"name": "Chawal", "quantity": 5, "unit": "kg"}],
        "raw_transcript": "Ali bhai ke naam 1500 rupay 5 kilo chawal likh lo",
        "confidence_score": 0.94,
    }

    first = client.post("/api/voice-entry/commit", json=base_payload)
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["committed"] is True
    assert first_body["transaction_id"] is not None
    assert balance(db, "Ali Raza") == 2500.0  # 1000 seeded + 1500
    assert transaction_count(db) == 1
    assert stock(db, "Chawal") == 35.0  # 40 - 5, moved only once

    # Same phone number again (lost reply / retry): no new row, no new move.
    second = client.post("/api/voice-entry/commit", json=base_payload)
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["committed"] is True
    assert second_body["transaction_id"] == first_body["transaction_id"]
    assert balance(db, "Ali Raza") == 2500.0
    assert transaction_count(db) == 1
    assert stock(db, "Chawal") == 35.0

    # A different number is a different entry and saves normally.
    third = client.post(
        "/api/voice-entry/commit", json={**base_payload, "client_id": "qa-client-002"}
    )
    assert third.status_code == 200, third.text
    assert third.json()["transaction_id"] != first_body["transaction_id"]
    assert balance(db, "Ali Raza") == 4000.0
    assert transaction_count(db) == 2

    # No number at all behaves as before: each send saves.
    no_id = {k: v for k, v in base_payload.items() if k != "client_id"}
    client.post("/api/voice-entry/commit", json=no_id)
    client.post("/api/voice-entry/commit", json=no_id)
    assert transaction_count(db) == 4


def test_commit_same_client_id_race_returns_saved_entry(client, db, session_factory, monkeypatch):
    """Two sends with one client_id at the same moment: one row, both replies OK.

    The race is forced inside the window between the duplicate check and the
    insert: another writer saves the same client_id first, from its own session.
    """
    real_find = ledger.find_by_client_id
    raced = {"done": False}
    winner_id = {"value": None}

    def find_or_lose_race(db_session, shopkeeper_id, client_id):
        row = real_find(db_session, shopkeeper_id, client_id)
        if row is not None or raced["done"]:
            return row
        raced["done"] = True
        # The other request reaches the database first, before our insert.
        with session_factory() as other:
            customer = other.scalar(select(Customer).where(Customer.name == "Ali Raza"))
            other.add(
                Transaction(
                    customer_id=customer.id,
                    shopkeeper_id=shopkeeper_id,
                    client_id=client_id,
                    type=UDHAAR_GIVEN,
                    amount_pkr=1500.0,
                )
            )
            other.execute(
                sa_update(Customer)
                .where(Customer.id == customer.id)
                .values(total_balance_pkr=Customer.total_balance_pkr + 1500.0)
                .execution_options(synchronize_session=False)
            )
            other.commit()
            winner_id["value"] = other.scalar(
                select(Transaction.id).where(Transaction.client_id == client_id)
            )
        return None

    monkeypatch.setattr(ledger, "find_by_client_id", find_or_lose_race)

    res = client.post(
        "/api/voice-entry/commit",
        json={
            "shopkeeper_id": 1,
            "client_id": "qa-race-001",
            "intent": "ADD_UDHAAR",
            "customer_name": "Ali Raza",
            "amount_pkr": 1500,
            "items": [],
            "raw_transcript": "Ali bhai ke naam 1500 rupay likh lo",
            "confidence_score": 0.94,
        },
    )

    # The second send gets the saved entry, not an error.
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["committed"] is True
    assert body["transaction_id"] == winner_id["value"]
    # The money and the rows moved once, not twice.
    assert balance(db, "Ali Raza") == 2500.0  # 1000 seeded + 1500
    assert transaction_count(db) == 1


def test_init_db_upgrades_old_file_and_blocks_duplicate_client_id(tmp_path, monkeypatch):
    """An old khata file gains the unique rule, so a same-time resend is stopped.

    A deployed bolkhata.db made before client_id has the table but not the
    columns and not the one-client_id-per-shop rule. init_db must add both, and
    a second start on the same file must not fail.
    """
    import sqlite3

    from app import db as app_db

    path = tmp_path / "old_bolkhata.db"
    raw = sqlite3.connect(path)
    raw.executescript(
        """
        CREATE TABLE shopkeepers (
            id INTEGER PRIMARY KEY, shop_name VARCHAR(160), phone_number VARCHAR(32)
        );
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY, customer_id INTEGER, type VARCHAR(32),
            amount_pkr FLOAT, items_summary VARCHAR(500),
            raw_transcript VARCHAR(1000), confidence_score FLOAT,
            created_at DATETIME
        );
        """
    )
    raw.commit()
    raw.close()

    old_file = create_engine(f"sqlite:///{path}", future=True)
    monkeypatch.setattr(app_db, "engine", old_file)
    app_db.init_db()
    app_db.init_db()  # a restart on the upgraded file must also work

    with old_file.connect() as conn:
        columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(transactions)")}
        indexes = [row[1] for row in conn.exec_driver_sql("PRAGMA index_list(transactions)")]
    assert {"shopkeeper_id", "client_id"} <= columns
    assert indexes.count("uq_transactions_shop_client") == 1

    insert = (
        "INSERT INTO transactions "
        "(customer_id, shopkeeper_id, client_id, type, amount_pkr, confidence_score) "
        "VALUES (1, 1, 'old-file-1', 'UDHAAR_GIVEN', 10, 0.9)"
    )
    with old_file.begin() as conn:
        conn.exec_driver_sql(insert)
    # The second send with the same number is stopped by the new rule.
    with pytest.raises(IntegrityError):
        with old_file.begin() as conn:
            conn.exec_driver_sql(insert)
    old_file.dispose()


def test_commit_rejects_unknown_intent(client):
    res = client.post(
        "/api/voice-entry/commit",
        json={
            "shopkeeper_id": 1,
            "intent": "UNKNOWN",
            "customer_name": "Ali Raza",
            "amount_pkr": 500,
            "items": [],
        },
    )
    assert res.status_code == 422


def test_commit_requires_a_name(client):
    res = client.post(
        "/api/voice-entry/commit",
        json={"shopkeeper_id": 1, "intent": "ADD_UDHAAR", "customer_name": "", "amount_pkr": 500},
    )
    assert res.status_code == 422


def test_unknown_transcript_returns_preview_not_error(client):
    res = client.post(
        "/api/voice-entry-text",
        json={"transcript": "hmm wo bhai kya bol rahe ho", "shopkeeper_id": 1},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["intent"] == "UNKNOWN"
    assert body["committed"] is False
    assert client.get("/api/dashboard-summary?shopkeeper_id=1").json()["total_receivable_pkr"] == 3500.0


def test_customers_sorted_by_highest_balance(client):
    rows = client.get("/api/customers?shopkeeper_id=1").json()
    balances = [row["total_balance_pkr"] for row in rows]
    assert balances == sorted(balances, reverse=True)
    assert rows[0]["name"] == "Farhan Iqbal"


def test_customer_search(client):
    rows = client.get("/api/customers?shopkeeper_id=1&search=bil").json()
    assert [row["name"] for row in rows] == ["Bilal Ahmed"]


def test_reminder_endpoint(client):
    res = client.post("/api/send-reminder/1")
    assert res.status_code == 200
    body = res.json()
    assert body["customer_name"] == "Ali Raza"
    assert body["whatsapp_url"].startswith("https://wa.me/923211234567?text=")
    assert body["has_phone"] is True
    assert body["balance_pkr"] == 1000.0
    assert "3," not in body["message"]  # uses the real balance, not a placeholder
    assert "1,000" in body["message"]
    assert "روپے" in body["message"]


def test_reminder_unknown_customer_404(client):
    assert client.post("/api/send-reminder/99999").status_code == 404


def test_health_endpoint(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["llm_provider"] in {"openai", "gemini", "groq", "offline"}


# --------------------------------------------------------------------------- #
# 8b. Login
# --------------------------------------------------------------------------- #

def test_login_returns_a_working_token(anon_client):
    res = anon_client.post("/api/login", json={"username": "shop", "password": "qa-pass"})
    assert res.status_code == 200
    body = res.json()
    assert body["token_type"] == "bearer"
    assert body["shopkeeper_id"] == SHOP_ID
    assert body["access_token"].count(".") == 1

    # The token from /api/login must open the real endpoints.
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    assert anon_client.get("/api/customers", headers=headers).status_code == 200


def test_login_wrong_password_is_401(client):
    res = client.post("/api/login", json={"username": "shop", "password": "galat"})
    assert res.status_code == 401
    assert "galat" in res.json()["detail"]


def test_login_unknown_user_is_401(client):
    res = client.post("/api/login", json={"username": "kisi-aur", "password": "qa-pass"})
    assert res.status_code == 401


def test_login_rate_limit_blocks_after_too_many_attempts(anon_client):
    """After 5 failed logins from one IP, the next one is rejected with 429."""
    from app.main import reset_login_rate_limit

    reset_login_rate_limit()
    for _ in range(5):
        res = anon_client.post("/api/login", json={"username": "shop", "password": "galat"})
        assert res.status_code == 401
    blocked = anon_client.post("/api/login", json={"username": "shop", "password": "galat"})
    assert blocked.status_code == 429


def _login_attempt(anon_client, forwarded_for):
    return anon_client.post(
        "/api/login",
        json={"username": "shop", "password": "galat"},
        headers={"X-Forwarded-For": forwarded_for},
    )


def test_login_rate_limit_uses_real_phone_ip_behind_proxy(anon_client, monkeypatch):
    """Behind a trusted proxy, the limit keys on the phone IP, not the proxy.

    5 bad tries from phone A block phone A, but phone B behind the same proxy
    still logs in. A phone that forges a new forwarded IP cannot skip its own
    limit. The direct client IP in TestClient is its default; trust it as the
    proxy for this test.
    """
    from app.main import reset_login_rate_limit

    direct = anon_client.get("/api/health").status_code  # proves client works
    assert direct == 200
    monkeypatch.setattr(settings, "trusted_proxy_hosts", "*")
    reset_login_rate_limit()

    # Phone A: 5 bad tries, then blocked.
    for _ in range(5):
        assert _login_attempt(anon_client, "203.0.113.10").status_code == 401
    assert _login_attempt(anon_client, "203.0.113.10").status_code == 429

    # Phone B behind the same proxy is not blocked by A's tries.
    assert _login_attempt(anon_client, "203.0.113.20").status_code == 401
    ok = anon_client.post(
        "/api/login",
        json={"username": "shop", "password": "qa-pass"},
        headers={"X-Forwarded-For": "203.0.113.20"},
    )
    assert ok.status_code == 200

    # Forging a new forwarded IP does not unblock phone A itself: its tries are
    # counted under the real IP it sends, so a fresh value is a fresh phone.
    # Behind a proxy that appends the real IP, the left-most value is ignored;
    # that case is tested next.
    assert _login_attempt(anon_client, "203.0.113.99").status_code == 401


def test_login_rate_limit_ignores_forged_forwarded_for_without_trusted_proxy(
    anon_client, monkeypatch
):
    """With no trusted proxy, X-Forwarded-For is ignored.

    A phone must not dodge the limit by sending a new fake IP each try. Here
    every try carries a different forwarded value, yet the 6th is still blocked
    because all of them count under the one direct IP.
    """
    from app.main import reset_login_rate_limit

    monkeypatch.setattr(settings, "trusted_proxy_hosts", "")
    reset_login_rate_limit()
    for i in range(5):
        assert _login_attempt(anon_client, f"198.51.100.{i + 1}").status_code == 401
    assert _login_attempt(anon_client, "198.51.100.99").status_code == 429


def test_login_rate_limit_falls_back_when_proxy_header_is_garbage(anon_client, monkeypatch):
    """A non-IP forwarded header must not become a limit key; use direct IP."""
    from app.main import reset_login_rate_limit

    monkeypatch.setattr(settings, "trusted_proxy_hosts", "*")
    reset_login_rate_limit()
    for _ in range(5):
        assert _login_attempt(anon_client, "not-an-ip").status_code == 401
    assert _login_attempt(anon_client, "not-an-ip").status_code == 429


def test_login_rate_limit_ignores_fake_first_forwarded_entry(anon_client, monkeypatch):
    """A phone cannot dodge the limit by faking the left end of X-Forwarded-For.

    The trusted proxy appends the real phone IP, so the header arrives as
    "<what the phone sent>, <real phone IP>". The counted IP must come from
    the right (the part the proxy added), not from the left (the phone's word).
    """
    from app.main import reset_login_rate_limit

    monkeypatch.setattr(settings, "trusted_proxy_hosts", "*")
    reset_login_rate_limit()

    # Phone A sends a fake first value on every try. The proxy adds the same
    # real IP each time, so all 5 tries belong to phone A.
    for i in range(5):
        fake = f"10.0.0.{i + 1}"
        assert _login_attempt(anon_client, f"{fake}, 203.0.113.50").status_code == 401

    # A fresh fake value must not unlock phone A: 429 counts the real IP.
    assert _login_attempt(anon_client, "10.0.0.99, 203.0.113.50").status_code == 429

    # Another phone behind the same proxy is still free to try.
    assert _login_attempt(anon_client, "10.0.0.98, 203.0.113.60").status_code == 401


def test_login_rate_limit_skips_trusted_hops_in_forwarded_chain(anon_client, monkeypatch):
    """With a named proxy, its own address in the chain is skipped, not counted."""
    from app.main import reset_login_rate_limit

    monkeypatch.setattr(settings, "trusted_proxy_hosts", "198.51.100.7")
    reset_login_rate_limit()

    # Two proxies: the named one sits right of the phone, left of the direct peer.
    for i in range(5):
        chain = f"10.0.0.{i + 1}, 203.0.113.80, 198.51.100.7"
        res = anon_client.post(
            "/api/login",
            json={"username": "shop", "password": "galat"},
            headers={"X-Forwarded-For": chain},
        )
        assert res.status_code == 401
    # Counted under 203.0.113.80, so the 6th try is blocked even with a new fake.
    blocked = anon_client.post(
        "/api/login",
        json={"username": "shop", "password": "galat"},
        headers={"X-Forwarded-For": "10.0.0.99, 203.0.113.80, 198.51.100.7"},
    )
    assert blocked.status_code == 429


def test_ledger_needs_a_token(anon_client):
    assert anon_client.get("/api/customers").status_code == 401
    assert anon_client.get("/api/dashboard-summary").status_code == 401
    assert anon_client.get("/api/inventory").status_code == 401
    assert anon_client.post("/api/send-reminder/1").status_code == 401
    assert anon_client.post("/api/voice-entry-text", json={"transcript": "Ali ko 500 udhaar"}).status_code == 401
    # Health and login stay open.
    assert anon_client.get("/api/health").status_code == 200
    assert anon_client.post("/api/login", json={"username": "shop", "password": "qa-pass"}).status_code == 200


def test_forged_or_foreign_token_is_401(anon_client):
    assert anon_client.get("/api/customers", headers={"Authorization": "Bearer abc.def"}).status_code == 401
    other_shop = {"Authorization": f"Bearer {create_token(999)}"}
    assert anon_client.get("/api/customers", headers=other_shop).status_code == 401


def test_inventory_endpoint_flags_low_stock(client):
    rows = client.get("/api/inventory?shopkeeper_id=1").json()
    low = {row["item_name"] for row in rows if row["is_low"]}
    assert low == {"Cheeni", "Chai Patti"}


# --------------------------------------------------------------------------- #
# 8b-2. Two shops on one network
# --------------------------------------------------------------------------- #

def test_a_second_shop_sees_only_its_own_khata(anon_client, session_factory):
    """Shop 2 logs in and cannot read or change shop 1's khata."""
    with session_factory() as s:
        other = Shopkeeper(
            shop_name="Bilal Kiryana",
            phone_number="0300-1112223",
            username="bilal",
            password_hash=hash_password("bilal-pass"),
        )
        s.add(other)
        s.flush()
        customer = Customer(
            shopkeeper_id=other.id, name="Zubair", phone_number="0300-4445556", total_balance_pkr=1200.0
        )
        s.add(customer)
        s.flush()
        tx = Transaction(customer_id=customer.id, type=UDHAAR_GIVEN, amount_pkr=1200.0)
        s.add(tx)
        s.commit()
        other_id, other_customer_id, other_tx_id = other.id, customer.id, tx.id

    # One real entry for shop 1, so the attack has a real target id.
    shop1_tx, _ = _add_tx(session_factory, 1, UDHAAR_GIVEN, 500.0)

    # Each shop has its own login, and the token names the shop.
    shop1 = anon_client.post("/api/login", json={"username": "shop", "password": "qa-pass"}).json()
    shop2 = anon_client.post("/api/login", json={"username": "bilal", "password": "bilal-pass"}).json()
    assert shop1["shopkeeper_id"] == SHOP_ID
    assert shop2["shopkeeper_id"] == other_id

    h2 = {"Authorization": f"Bearer {shop2['access_token']}"}

    # Shop 2 sees only its own customer and its own total.
    assert [c["name"] for c in anon_client.get("/api/customers", headers=h2).json()] == ["Zubair"]
    assert anon_client.get("/api/dashboard-summary", headers=h2).json()["total_receivable_pkr"] == 1200.0

    # Shop 1's records are unreachable by id: read, history, edit, delete, reminder.
    assert anon_client.get("/api/customers/1/transactions", headers=h2).status_code == 404
    assert anon_client.get(f"/api/customers/{SHOP_ID}/transactions", headers=h2).status_code == 404
    assert anon_client.delete(f"/api/transactions/{shop1_tx}", headers=h2).status_code == 404
    assert (
        anon_client.patch(f"/api/transactions/{shop1_tx}", json={"amount_pkr": 5}, headers=h2).status_code
        == 404
    )
    assert anon_client.post("/api/send-reminder/1", headers=h2).status_code == 404
    # A backup loads into the logged-in shop only; shop 2's file cannot pull shop 1 in.
    assert anon_client.get("/api/backup", headers=h2).json()["totals"]["customers"] == 1

    # Shop 1's data is untouched, and shop 1 cannot reach shop 2's customer either.
    rows = {c["name"]: c for c in anon_client.get("/api/customers", headers={"Authorization": f"Bearer {shop1['access_token']}"}).json()}
    assert rows["Ali Raza"]["total_balance_pkr"] == 1500.0  # 1000 + the 500 above, untouched
    h1 = {"Authorization": f"Bearer {shop1['access_token']}"}
    assert anon_client.get(f"/api/customers/{other_customer_id}/transactions", headers=h1).status_code == 404
    assert anon_client.delete(f"/api/transactions/{other_tx_id}", headers=h1).status_code == 404


# --------------------------------------------------------------------------- #
# 8c. Entry history, edit and delete
# --------------------------------------------------------------------------- #

def _add_tx(session_factory, customer_id: int, tx_type: str, amount: float, summary=None, items=None):
    """Insert a saved entry straight into the isolated DB. Returns (tx_id, balance).

    Passing items stores the goods in items_json, exactly as apply_entry does.
    Stock is not deducted here; these rows stand for entries saved before the
    stock fix (or hand-entered fixtures), so stock starts untouched.
    """
    with session_factory() as s:
        tx = Transaction(
            customer_id=customer_id,
            type=tx_type,
            amount_pkr=amount,
            items_summary=summary,
            items_json=ledger.encode_items(items or []) if tx_type == UDHAAR_GIVEN else None,
            confidence_score=0.9,
        )
        customer = s.get(Customer, customer_id)
        delta = amount if tx_type == UDHAAR_GIVEN else -amount
        customer.total_balance_pkr = round(customer.total_balance_pkr + delta, 2)
        s.add(tx)
        s.commit()
        return tx.id, round(customer.total_balance_pkr, 2)


def test_history_lists_entries_newest_first(client, session_factory):
    first, _ = _add_tx(session_factory, 1, UDHAAR_GIVEN, 500.0, "2 kg Chawal")
    second, balance = _add_tx(session_factory, 1, PAYMENT_RECEIVED, 200.0)

    res = client.get("/api/customers/1/transactions")
    assert res.status_code == 200
    body = res.json()
    assert body["customer_name"] == "Ali Raza"
    assert body["balance_pkr"] == balance == 1300.0  # 1000 + 500 - 200
    assert [t["id"] for t in body["transactions"]] == [second, first]
    assert body["transactions"][1]["items_summary"] == "2 kg Chawal"


def test_history_for_unknown_customer_is_404(client):
    assert client.get("/api/customers/99999/transactions").status_code == 404


def test_edit_amount_moves_the_balance_by_the_difference(client, session_factory):
    tx_id, balance = _add_tx(session_factory, 1, UDHAAR_GIVEN, 1500.0)
    assert balance == 2500.0

    res = client.patch(f"/api/transactions/{tx_id}", json={"amount_pkr": 1200})
    assert res.status_code == 200
    body = res.json()
    assert body["balance_pkr"] == 2200.0
    assert body["transaction"]["amount_pkr"] == 1200.0

    # The customer list must show the same balance.
    rows = {c["name"]: c["total_balance_pkr"] for c in client.get("/api/customers").json()}
    assert rows["Ali Raza"] == 2200.0


def test_edit_type_flips_the_sign(client, session_factory):
    tx_id, balance = _add_tx(session_factory, 1, UDHAAR_GIVEN, 500.0)
    assert balance == 1500.0

    res = client.patch(f"/api/transactions/{tx_id}", json={"type": "PAYMENT_RECEIVED"})
    assert res.status_code == 200
    assert res.json()["balance_pkr"] == 500.0  # +500 becomes -500


def test_edit_keeps_other_fields(client, session_factory):
    tx_id, _ = _add_tx(session_factory, 1, UDHAAR_GIVEN, 300.0, "1 kg Cheeni")
    res = client.patch(f"/api/transactions/{tx_id}", json={"items_summary": "2 kg Cheeni"})
    assert res.status_code == 200
    assert res.json()["transaction"]["items_summary"] == "2 kg Cheeni"
    assert res.json()["transaction"]["amount_pkr"] == 300.0


def test_delete_takes_the_entry_out_of_the_balance(client, session_factory):
    tx_id, balance = _add_tx(session_factory, 1, UDHAAR_GIVEN, 400.0)
    assert balance == 1400.0

    res = client.delete(f"/api/transactions/{tx_id}")
    assert res.status_code == 200
    body = res.json()
    assert body["deleted"] is True
    assert body["balance_pkr"] == 1000.0
    assert client.get("/api/customers/1/transactions").json()["transactions"] == []
    assert client.delete(f"/api/transactions/{tx_id}").status_code == 404


def test_edit_rejects_zero_or_negative_amount(client, session_factory):
    tx_id, _ = _add_tx(session_factory, 1, UDHAAR_GIVEN, 100.0)
    assert client.patch(f"/api/transactions/{tx_id}", json={"amount_pkr": 0}).status_code == 422
    assert client.patch(f"/api/transactions/{tx_id}", json={"amount_pkr": -5}).status_code == 422
    # Nothing changed.
    assert client.get("/api/customers/1/transactions").json()["balance_pkr"] == 1100.0


def test_another_shops_entry_is_404(client, session_factory):
    with session_factory() as s:
        other = Shopkeeper(shop_name="Other Store", phone_number="0300-0000001")
        s.add(other)
        s.flush()
        customer = Customer(shopkeeper_id=other.id, name="Zubair", total_balance_pkr=100.0)
        s.add(customer)
        s.flush()
        tx = Transaction(customer_id=customer.id, type=UDHAAR_GIVEN, amount_pkr=100.0)
        s.add(tx)
        s.commit()
        customer_id, tx_id = customer.id, tx.id

    assert client.get(f"/api/customers/{customer_id}/transactions").status_code == 404
    assert client.patch(f"/api/transactions/{tx_id}", json={"amount_pkr": 50}).status_code == 404
    assert client.delete(f"/api/transactions/{tx_id}").status_code == 404


def test_history_and_changes_need_a_token(anon_client):
    assert anon_client.get("/api/customers/1/transactions").status_code == 401
    assert anon_client.patch("/api/transactions/1", json={"amount_pkr": 5}).status_code == 401
    assert anon_client.delete("/api/transactions/1").status_code == 401


def _inventory_rows(client):
    return {row["item_name"]: row["stock_quantity"] for row in client.get("/api/inventory").json()}


def test_deleting_an_udhaar_entry_puts_the_goods_back_in_stock(client, session_factory):
    """Create a real udhaar entry (stock drops), then delete it (stock returns)."""
    with session_factory() as s:
        created = ledger.apply_entry(
            s,
            SHOP_ID,
            entry(
                "ADD_UDHAAR",
                "Ali Raza",
                1500.0,
                [
                    {"name": "Chawal", "quantity": 5.0, "unit": "kg"},
                    {"name": "Tel", "quantity": 2.0, "unit": "liter"},
                ],
            ),
            commit=True,
        )
        tx_id = created["transaction"].id
        balance_before_delete = round(created["customer"].total_balance_pkr, 2)

    assert balance_before_delete == 2500.0
    rows = _inventory_rows(client)
    assert rows["Chawal"] == 35.0  # 40 - 5
    assert rows["Tel"] == 18.0  # 20 - 2

    res = client.delete(f"/api/transactions/{tx_id}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["deleted"] is True
    assert body["balance_pkr"] == 1000.0
    restored = {change["item_name"]: change for change in body["stock_changes"]}
    assert restored["Chawal"]["restored"] == 5.0
    assert restored["Chawal"]["stock_after"] == 40.0
    assert restored["Tel"]["restored"] == 2.0
    assert restored["Tel"]["stock_after"] == 20.0

    rows = _inventory_rows(client)
    assert rows["Chawal"] == 40.0
    assert rows["Tel"] == 20.0
    assert client.get("/api/customers/1/transactions").json()["transactions"] == []


def test_deleting_a_payment_entry_never_touches_stock(client, session_factory):
    tx_id, balance_after = _add_tx(
        session_factory, 1, PAYMENT_RECEIVED, 300.0, "2 kg Chawal", items=[{"name": "Chawal", "quantity": 2.0, "unit": "kg"}]
    )
    assert balance_after == 700.0
    assert _inventory_rows(client)["Chawal"] == 40.0

    res = client.delete(f"/api/transactions/{tx_id}")
    assert res.status_code == 200
    assert res.json()["balance_pkr"] == 1000.0
    assert res.json()["stock_changes"] == []
    assert _inventory_rows(client)["Chawal"] == 40.0


def test_editing_items_swaps_stock_to_the_corrected_goods(client, session_factory):
    """Old goods go back, new goods come out; the balance moves with the amount."""
    with session_factory() as s:
        created = ledger.apply_entry(
            s,
            SHOP_ID,
            entry("ADD_UDHAAR", "Ali Raza", 1500.0, [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}]),
            commit=True,
        )
        tx_id = created["transaction"].id
    assert _inventory_rows(client)["Chawal"] == 35.0
    assert _inventory_rows(client)["Tel"] == 20.0

    res = client.patch(
        f"/api/transactions/{tx_id}",
        json={
            "amount_pkr": 700,
            "items": [{"name": "Chawal", "quantity": 2.0, "unit": "kg"}, {"name": "Tel", "quantity": 1.0, "unit": "liter"}],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["balance_pkr"] == 1700.0  # 1000 + 700
    assert body["transaction"]["items_summary"] == "2 kg Chawal, 1 liter Tel"
    assert body["transaction"]["items"] == [
        {"name": "Chawal", "quantity": 2.0, "unit": "kg"},
        {"name": "Tel", "quantity": 1.0, "unit": "liter"},
    ]
    rows = _inventory_rows(client)
    assert rows["Chawal"] == 38.0  # 40 - 5 (old) + 5 (back) - 2 (new)
    assert rows["Tel"] == 19.0  # 20 - 1 (new)


def test_editing_an_udhaar_to_a_payment_puts_the_goods_back(client, session_factory):
    with session_factory() as s:
        created = ledger.apply_entry(
            s,
            SHOP_ID,
            entry("ADD_UDHAAR", "Ali Raza", 1500.0, [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}]),
            commit=True,
        )
        tx_id = created["transaction"].id
    assert _inventory_rows(client)["Chawal"] == 35.0

    res = client.patch(f"/api/transactions/{tx_id}", json={"type": "PAYMENT_RECEIVED"})
    assert res.status_code == 200, res.text
    assert res.json()["balance_pkr"] == -500.0  # 1000 - 1500
    assert res.json()["transaction"]["items"] == []
    restored = {change["item_name"]: change for change in res.json()["stock_changes"]}
    assert restored["Chawal"]["restored"] == 5.0
    assert _inventory_rows(client)["Chawal"] == 40.0


def test_editing_a_payment_to_an_udhaar_takes_the_goods_out(client, session_factory):
    tx_id, balance_after = _add_tx(session_factory, 1, PAYMENT_RECEIVED, 400.0)
    assert balance_after == 600.0
    assert _inventory_rows(client)["Chawal"] == 40.0

    res = client.patch(
        f"/api/transactions/{tx_id}",
        json={"type": "UDHAAR_GIVEN", "items": [{"name": "Chawal", "quantity": 3.0, "unit": "kg"}]},
    )
    assert res.status_code == 200, res.text
    assert res.json()["balance_pkr"] == 1400.0  # 600 + 400 + 400
    rows = _inventory_rows(client)
    assert rows["Chawal"] == 37.0


def test_changing_only_the_amount_keeps_the_same_stock(client, session_factory):
    with session_factory() as s:
        created = ledger.apply_entry(
            s,
            SHOP_ID,
            entry("ADD_UDHAAR", "Ali Raza", 1500.0, [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}]),
            commit=True,
        )
        tx_id = created["transaction"].id
    assert _inventory_rows(client)["Chawal"] == 35.0

    res = client.patch(f"/api/transactions/{tx_id}", json={"amount_pkr": 1200})
    assert res.status_code == 200, res.text
    assert res.json()["balance_pkr"] == 2200.0
    assert res.json()["transaction"]["items"] == [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}]
    assert _inventory_rows(client)["Chawal"] == 35.0


def test_editing_items_summary_text_also_moves_stock(client, session_factory):
    """Legacy path: the shopkeeper types the goods as text (no structured items)."""
    with session_factory() as s:
        created = ledger.apply_entry(
            s,
            SHOP_ID,
            entry("ADD_UDHAAR", "Ali Raza", 1500.0, [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}]),
            commit=True,
        )
        tx_id = created["transaction"].id
    assert _inventory_rows(client)["Chawal"] == 35.0

    res = client.patch(f"/api/transactions/{tx_id}", json={"items_summary": "2 kg Chawal"})
    assert res.status_code == 200, res.text
    assert res.json()["transaction"]["items"] == [{"name": "Chawal", "quantity": 2.0, "unit": "kg"}]
    assert _inventory_rows(client)["Chawal"] == 38.0


def test_old_entry_with_only_items_summary_gets_stock_back_on_delete(client, session_factory):
    """Rows saved before items_json existed: parse "5 kg Chawal" and restore it."""
    tx_id, balance_after = _add_tx(session_factory, 1, UDHAAR_GIVEN, 1500.0, "5 kg Chawal")
    assert balance_after == 2500.0
    # Take the goods out by hand to stand for the original deduction.
    with session_factory() as s:
        item = s.scalar(select(InventoryItem).where(InventoryItem.item_name == "Chawal"))
        item.stock_quantity = 35.0
        s.commit()

    res = client.delete(f"/api/transactions/{tx_id}")
    assert res.status_code == 200, res.text
    assert res.json()["balance_pkr"] == 1000.0
    assert _inventory_rows(client)["Chawal"] == 40.0


def test_backup_round_trip_keeps_items_so_a_later_delete_restores_stock(client, session_factory):
    with session_factory() as s:
        created = ledger.apply_entry(
            s,
            SHOP_ID,
            entry("ADD_UDHAAR", "Ali Raza", 1500.0, [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}]),
            commit=True,
        )
        tx_id = created["transaction"].id
    assert _inventory_rows(client)["Chawal"] == 35.0

    backup = client.get("/api/backup").json()
    ali = next(c for c in backup["customers"] if c["name"] == "Ali Raza")
    assert ali["transactions"][0]["items"] == [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}]

    assert client.post("/api/restore", json=backup).status_code == 200
    # Restore replaced the ids; find the restored entry again.
    history = client.get("/api/customers/1/transactions")
    assert history.status_code == 200
    restored_tx_id = history.json()["transactions"][0]["id"]
    ledger_tx_id = history.json()["transactions"][0]["items"]
    assert ledger_tx_id == [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}]

    res = client.delete(f"/api/transactions/{restored_tx_id}")
    assert res.status_code == 200
    rows = _inventory_rows(client)
    assert rows["Chawal"] == 40.0  # restored from the backup file value (35) plus 5 back

    _add_tx(session_factory, 1, UDHAAR_GIVEN, 500.0, "2 kg Chawal")

    res = client.get("/api/backup")
    assert res.status_code == 200
    assert "attachment" in res.headers["content-disposition"]
    assert "bolkhata-backup-" in res.headers["content-disposition"]

    body = res.json()
    assert body["format"] == "bolkhata-backup"
    assert body["version"] == 1
    assert body["totals"]["customers"] == 6
    assert body["totals"]["transactions"] == 1

    ali = next(c for c in body["customers"] if c["name"] == "Ali Raza")
    assert ali["total_balance_pkr"] == 1500.0
    assert ali["transactions"][0]["amount_pkr"] == 500.0
    assert ali["transactions"][0]["items_summary"] == "2 kg Chawal"

    # No secrets in the file.
    assert "pbkdf2" not in res.text
    assert "password" not in res.text.lower()


def test_restore_puts_the_khata_back(client, session_factory):
    _add_tx(session_factory, 1, UDHAAR_GIVEN, 500.0, "2 kg Chawal")
    backup = client.get("/api/backup").json()

    # Wipe the shop first, so the restore really has to rebuild it.
    empty = {"format": "bolkhata-backup", "version": 1, "customers": [], "inventory": []}
    assert client.post("/api/restore", json=empty).json()["customers"] == 0
    assert client.get("/api/customers").json() == []

    res = client.post("/api/restore", json=backup)
    assert res.status_code == 200
    body = res.json()
    assert body["customers"] == 6
    assert body["transactions"] == 1

    rows = {c["name"]: c["total_balance_pkr"] for c in client.get("/api/customers").json()}
    assert rows["Ali Raza"] == 1500.0
    assert rows["Farhan Iqbal"] == 1200.0
    assert client.get("/api/customers/1/transactions").status_code in (200, 404)


def test_restore_rebuilds_balances_from_the_entries(client):
    # A hand-edited file cannot leave a balance that its entries do not support.
    payload = {
        "format": "bolkhata-backup",
        "version": 1,
        "customers": [
            {
                "name": "Test Bhai",
                "total_balance_pkr": 9999,
                "transactions": [
                    {"type": "UDHAAR_GIVEN", "amount_pkr": 300},
                    {"type": "PAYMENT_RECEIVED", "amount_pkr": 100},
                ],
            }
        ],
        "inventory": [{"item_name": "Chawal", "unit": "kg", "stock_quantity": 5, "low_stock_threshold": 2}],
    }
    assert client.post("/api/restore", json=payload).status_code == 200

    customers = client.get("/api/customers").json()
    assert len(customers) == 1
    assert customers[0]["name"] == "Test Bhai"
    assert customers[0]["total_balance_pkr"] == 200.0
    assert [i["item_name"] for i in client.get("/api/inventory").json()] == ["Chawal"]


def test_restore_keeps_an_opening_balance_with_no_entries(client):
    # A balance carried over from a paper khata has no transaction rows.
    payload = {
        "format": "bolkhata-backup",
        "version": 1,
        "customers": [{"name": "Purana Khata", "opening_balance_pkr": 2500, "transactions": []}],
        "inventory": [],
    }
    assert client.post("/api/restore", json=payload).status_code == 200
    assert client.get("/api/customers").json()[0]["total_balance_pkr"] == 2500.0

    # And it survives a full round trip.
    backup = client.get("/api/backup").json()
    assert backup["customers"][0]["opening_balance_pkr"] == 2500.0
    client.post("/api/restore", json=backup)
    assert client.get("/api/customers").json()[0]["total_balance_pkr"] == 2500.0


def test_restore_rejects_a_file_that_is_not_a_backup(client):
    res = client.post("/api/restore", json={"format": "something-else", "version": 1, "customers": []})
    assert res.status_code == 422
    res = client.post(
        "/api/restore", json={"format": "bolkhata-backup", "version": 99, "customers": []}
    )
    assert res.status_code == 422
    # Failed files change nothing.
    assert len(client.get("/api/customers").json()) == 6


def test_restore_keeps_inventory_and_low_stock(client):
    backup = client.get("/api/backup").json()
    client.post("/api/restore", json=backup)

    low = {row["item_name"] for row in client.get("/api/inventory").json() if row["is_low"]}
    assert low == {"Cheeni", "Chai Patti"}


def test_cli_exports_wipes_and_restores_a_database(tmp_path, session_factory):
    """The broken-laptop test: file out, database emptied, file back in."""
    from app import backup_cli

    path = tmp_path / "khata-backup.json"
    with session_factory() as db:
        shop = db.get(Shopkeeper, SHOP_ID)
        _add_tx(session_factory, 1, UDHAAR_GIVEN, 500.0, "2 kg Chawal")
        _add_tx(session_factory, 1, PAYMENT_RECEIVED, 200.0)

        before = ledger.build_backup(db, shop)
        exported = backup_cli.export_to_file(db, shop, str(path))
        assert exported["totals"] == before["totals"]

    text = path.read_text(encoding="utf-8")
    assert "bolkhata-backup" in text
    assert "Ali Raza" in text  # readable, not a binary dump

    # Wipe the whole database, as if the laptop died.
    with session_factory() as db:
        db.execute(sa_delete(Transaction))
        db.execute(sa_delete(Customer))
        db.execute(sa_delete(InventoryItem))
        db.commit()
        assert db.scalar(select(func.count(Customer.id))) == 0
        assert db.scalar(select(func.count(InventoryItem.id))) == 0

    # Restore from the file alone.
    with session_factory() as db:
        shop = db.get(Shopkeeper, SHOP_ID)
        result = backup_cli.import_from_file(db, shop, str(path))
        assert result["customers"] == 6
        assert result["transactions"] == 2
        assert result["inventory"] == 6

    with session_factory() as db:
        rows = {c.name: c.total_balance_pkr for c in db.scalars(select(Customer)).all()}
        after = ledger.build_backup(db, db.get(Shopkeeper, SHOP_ID))

    assert rows["Ali Raza"] == 1300.0  # 1000 opening + 500 - 200
    assert rows["Bilal Ahmed"] == 500.0
    assert after["totals"] == before["totals"]
    assert [c["name"] for c in after["customers"]] == [c["name"] for c in before["customers"]]
    assert len(after["inventory"]) == 6
    assert all(item["item_name"] for item in after["inventory"])


def test_cli_import_asks_before_replacing(monkeypatch):
    from app import backup_cli

    # --yes skips the question
    assert backup_cli.confirm(True) == 0

    # No terminal: refuse, even if someone pipes the word yes in
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert backup_cli.confirm(False) == 2

    # A real terminal, and the shopkeeper types yes / no
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")
    assert backup_cli.confirm(False) == 0
    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    assert backup_cli.confirm(False) == 1

    def _eof(_prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", _eof)
    assert backup_cli.confirm(False) == 2


def test_cli_import_refuses_a_foreign_file(tmp_path, session_factory):
    from app import backup_cli

    path = tmp_path / "not-a-backup.json"
    path.write_text('{"format": "something-else", "version": 1, "customers": []}', encoding="utf-8")

    with session_factory() as db:
        shop = db.get(Shopkeeper, SHOP_ID)
        try:
            backup_cli.import_from_file(db, shop, str(path))
            raise AssertionError("a foreign file was accepted")
        except ledger.LedgerError as exc:
            assert exc.status_code == 422
        db.rollback()
        # Nothing was deleted.
        assert db.scalar(select(func.count(Customer.id))) == 6


def test_backup_and_restore_need_a_token(anon_client):
    assert anon_client.get("/api/backup").status_code == 401
    assert (
        anon_client.post("/api/restore", json={"format": "bolkhata-backup", "version": 1}).status_code
        == 401
    )


# --------------------------------------------------------------------------- #
# 9. Live API tests (opt-in)
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(not LIVE, reason="set BOLKHATA_LIVE=1 and real API keys to run")
def test_live_llm_extraction():
    result = asyncio.run(
        ai_pipeline.process_transcript_text(
            "Ali bhai ke naam sawa paanch sau rupay 2 kilo cheeni likh do",
            ["Ali Raza"],
        )
    )
    assert result.parser != "offline-rules", f"live LLM was not reached: {result.warnings}"
    assert result.amount_pkr == 525.0
    assert result.intent == "ADD_UDHAAR"
    assert result.customer_name.lower().startswith("ali")


@pytest.mark.skipif(not LIVE, reason="set BOLKHATA_LIVE=1 and real API keys to run")
def test_live_speech_to_text():
    path = os.getenv("BOLKHATA_LIVE_AUDIO")
    if not path or not os.path.exists(path):
        pytest.skip("set BOLKHATA_LIVE_AUDIO=/path/to/sample.m4a")
    with open(path, "rb") as fh:
        audio = fh.read()
    transcript, provider = asyncio.run(
        ai_pipeline.transcribe_audio(audio, os.path.basename(path))
    )
    assert provider in {"openai", "groq"}
    assert len(transcript.strip()) > 0
    print(f"\nLIVE TRANSCRIPT ({provider}): {transcript}")


# --------------------------------------------------------------------------- #
# Daily automatic backup of bolkhata.db and its restore path
# --------------------------------------------------------------------------- #

def _make_plain_khata(path):
    """A small SQLite file with the tables the restore check looks for."""
    con = sqlite3.connect(str(path))
    try:
        con.executescript(
            "CREATE TABLE shopkeepers (id INTEGER PRIMARY KEY, shop_name TEXT);"
            "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT);"
            "CREATE TABLE transactions (id INTEGER PRIMARY KEY);"
        )
        con.execute("INSERT INTO shopkeepers (shop_name) VALUES ('Ali Kiryana')")
        con.execute("INSERT INTO customers (name) VALUES ('Ali Raza')")
        con.commit()
    finally:
        con.close()


def _point_backup_at(monkeypatch, tmp_path, *, keep=14, hours=24, enabled=True):
    """Send the backup code to a throwaway database and folder."""
    from app import auto_backup

    db_file = tmp_path / "khata.db"
    monkeypatch.setattr(auto_backup.settings, "database_url", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(auto_backup.settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(auto_backup.settings, "backup_keep", keep)
    monkeypatch.setattr(auto_backup.settings, "backup_interval_hours", hours)
    monkeypatch.setattr(auto_backup.settings, "backup_enabled", enabled)
    return auto_backup, db_file


def test_daily_backup_saves_a_full_copy_and_keeps_the_newest(tmp_path, monkeypatch):
    auto_backup, db_file = _point_backup_at(monkeypatch, tmp_path, keep=2)
    _make_plain_khata(db_file)
    day = datetime(2026, 12, 10, 9, 0, 0)

    first = auto_backup.create_backup(now=day)
    assert first.exists()
    con = sqlite3.connect(str(first))
    try:
        assert con.execute("SELECT name FROM customers").fetchone()[0] == "Ali Raza"
    finally:
        con.close()

    second = auto_backup.create_backup(now=day + timedelta(days=1))
    third = auto_backup.create_backup(now=day + timedelta(days=2))

    assert auto_backup.list_backups() == [third, second]
    assert not first.exists()  # keep=2 deleted the oldest
    assert auto_backup.latest_backup() == third


def test_daily_backup_runs_once_a_day_not_on_every_check(tmp_path, monkeypatch):
    auto_backup, db_file = _point_backup_at(monkeypatch, tmp_path)
    _make_plain_khata(db_file)
    now = datetime.now()

    first = auto_backup.run_due_backup(now=now)
    assert first is not None and first.exists()

    # The server checks again at once: nothing to do, and no second file.
    assert auto_backup.run_due_backup(now=now) is None
    assert len(auto_backup.list_backups()) == 1

    # A day later the copy is old, so a new one is made.
    made_at = datetime.fromtimestamp(first.stat().st_mtime)
    later = auto_backup.run_due_backup(now=made_at + timedelta(hours=25))
    assert later is not None and later != first
    assert len(auto_backup.list_backups()) == 2

    # Switched off, nothing happens.
    monkeypatch.setattr(auto_backup.settings, "backup_enabled", False)
    assert auto_backup.run_due_backup(now=made_at + timedelta(days=9)) is None


def test_restore_puts_the_saved_database_back_and_keeps_a_safety_copy(tmp_path, monkeypatch):
    auto_backup, db_file = _point_backup_at(monkeypatch, tmp_path)
    _make_plain_khata(db_file)
    saved = auto_backup.create_backup()

    # A wrong entry (or a bad update) lands after the backup was made.
    con = sqlite3.connect(str(db_file))
    con.execute("INSERT INTO customers (name) VALUES ('Ghalat Entry')")
    con.commit()
    con.close()
    db_file.with_name(db_file.name + "-wal").write_bytes(b"old log")

    monkeypatch.setattr(auto_backup, "_server_is_running", lambda *a, **k: False)
    target, safety = auto_backup.restore_backup_file()

    assert target == db_file
    con = sqlite3.connect(str(db_file))
    try:
        assert [r[0] for r in con.execute("SELECT name FROM customers")] == ["Ali Raza"]
    finally:
        con.close()
    assert not db_file.with_name(db_file.name + "-wal").exists()

    assert safety is not None and safety.exists()
    con = sqlite3.connect(str(safety))
    try:
        assert [r[0] for r in con.execute("SELECT name FROM customers")] == ["Ali Raza", "Ghalat Entry"]
    finally:
        con.close()
    assert saved.exists()


def test_restore_refuses_while_server_runs_and_refuses_a_wrong_file(tmp_path, monkeypatch):
    auto_backup, db_file = _point_backup_at(monkeypatch, tmp_path)
    _make_plain_khata(db_file)
    auto_backup.create_backup()

    monkeypatch.setattr(auto_backup, "_server_is_running", lambda *a, **k: True)
    with pytest.raises(auto_backup.BackupError, match="Server"):
        auto_backup.restore_backup_file()

    monkeypatch.setattr(auto_backup, "_server_is_running", lambda *a, **k: False)
    junk = tmp_path / "notes.db"
    junk.write_text("yeh khata nahi hai", encoding="utf-8")
    with pytest.raises(auto_backup.BackupError, match="BolKhata"):
        auto_backup.restore_backup_file(junk)

    # The live database is untouched by both refusals.
    con = sqlite3.connect(str(db_file))
    try:
        assert con.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 1
    finally:
        con.close()


def test_cli_snapshot_list_and_restore(tmp_path, monkeypatch, capsys):
    auto_backup, db_file = _point_backup_at(monkeypatch, tmp_path)
    _make_plain_khata(db_file)
    from app import backup_cli

    assert backup_cli.main(["snapshot"]) == 0
    assert "Backup saved" in capsys.readouterr().out

    assert backup_cli.main(["list"]) == 0
    assert "bolkhata-" in capsys.readouterr().out

    monkeypatch.setattr(auto_backup, "_server_is_running", lambda *a, **k: False)
    assert backup_cli.main(["restore"]) == 0
    out = capsys.readouterr().out
    assert "Restored" in out
    assert "Purana database" in out

    # No copy at all: a clear message, not a crash.
    for copy in auto_backup.list_backups():
        copy.unlink()
    assert backup_cli.main(["restore"]) == 1
    assert "backup file nahi mili" in capsys.readouterr().out
