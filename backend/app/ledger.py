"""Ledger service: turns a parsed entry into database changes."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .ai_pipeline import ExtractedEntry, item_summary
from .models import (
    PAYMENT_RECEIVED,
    UDHAAR_GIVEN,
    Customer,
    InventoryItem,
    Shopkeeper,
    Transaction,
)
from .nlp_offline import build_confirmation

logger = logging.getLogger("bolkhata.ledger")

# Which way each intent moves the customer balance (positive = owes the shop).
BALANCE_DELTA = {UDHAAR_GIVEN: 1.0, PAYMENT_RECEIVED: -1.0}


class LedgerError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def get_shop(db: Session, shopkeeper_id: int) -> Shopkeeper:
    """The shop must always come from the caller (the login token). No default."""
    shop = db.get(Shopkeeper, shopkeeper_id)
    if shop is None:
        raise LedgerError(f"Shopkeeper {shopkeeper_id} nahi mila. Pehle seed chalayen.", 404)
    return shop


HONORIFICS = {"bhai", "bhaji", "bhaijaan", "sahab", "saab", "sahib", "bibi", "apa", "akka", "ji", "begum"}


def canonical_name(name: str) -> str:
    """Lowercase a name and drop honorifics: "Ali Bhai" -> "ali"."""
    parts = [p for p in (name or "").strip().lower().split() if p and p not in HONORIFICS]
    return " ".join(parts) if parts else (name or "").strip().lower()


def find_customer(db: Session, shopkeeper_id: int, name: str) -> Optional[Customer]:
    """Case/spacing/honorific-insensitive match inside one shop."""
    wanted = canonical_name(name)
    if not wanted:
        return None
    rows = db.scalars(select(Customer).where(Customer.shopkeeper_id == shopkeeper_id)).all()
    for row in rows:
        if canonical_name(row.name) == wanted:
            return row
    # Loose match: "Ali" matches "Ali Raza" and the other way round.
    for row in rows:
        existing = canonical_name(row.name)
        if existing.startswith(wanted + " ") or wanted.startswith(existing + " "):
            return row
    return None


def _match_inventory(db: Session, shopkeeper_id: int, item_name: str) -> Optional[InventoryItem]:
    import difflib

    base = item_name.split("(")[0].strip().lower()
    rows = db.scalars(
        select(InventoryItem).where(InventoryItem.shopkeeper_id == shopkeeper_id)
    ).all()
    if not rows:
        return None

    for row in rows:
        if row.item_name.strip().lower() == base:
            return row
    for row in rows:
        stored = row.item_name.strip().lower()
        if base in stored or stored in base:
            return row
    names = [r.item_name.strip().lower() for r in rows]
    close = difflib.get_close_matches(base, names, n=1, cutoff=0.8)
    if close:
        return next(r for r in rows if r.item_name.strip().lower() == close[0])
    return None


def _clean_items(items: List[dict]) -> List[dict]:
    cleaned = []
    for item in items or []:
        name = str(item.get("name") or "").strip()
        try:
            qty = float(item.get("quantity") or 0)
        except (TypeError, ValueError):
            qty = 0.0
        if name and qty > 0:
            cleaned.append({"name": name, "quantity": qty, "unit": str(item.get("unit") or "unit")})
    return cleaned


def encode_items(items: List[dict]) -> Optional[str]:
    """Structured goods as JSON, or None when the entry has no goods."""
    cleaned = _clean_items(items)
    if not cleaned:
        return None
    encoded = json.dumps(cleaned, ensure_ascii=False)
    return encoded if len(encoded) <= 1000 else encoded[:1000]


def decode_items(tx: Transaction) -> List[dict]:
    """Goods of a saved entry. Old rows only carry items_summary text.

    items_summary looks like "2 kg Chawal, 1 liter Tel". Parse the leading
    quantity + unit when present; anything else is ignored, so an old entry
    with free writing cannot move stock by mistake.
    """
    raw = getattr(tx, "items_json", None)
    if raw:
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, list):
            return _clean_items(parsed)
    summary = (tx.items_summary or "").strip()
    if not summary:
        return []
    import re

    items: List[dict] = []
    for part in summary.split(","):
        match = re.match(r"\s*(\d+(?:\.\d+)?)\s+(\S+)\s+(.+)\s*$", part)
        if not match:
            continue
        qty_text, unit, name = match.groups()
        items.append({"name": name.strip(), "quantity": float(qty_text), "unit": unit.strip()})
    return items


def _move_stock(db: Session, shopkeeper_id: int, items: List[dict], sign: float) -> List[dict]:
    """Move stock by sign*qty per item (-1 = took goods out, +1 = put them back)."""
    changes: List[dict] = []
    for item in _clean_items(items):
        name, qty = item["name"], item["quantity"]
        inv = _match_inventory(db, shopkeeper_id, name)
        if inv is None:
            changes.append(
                {"item_name": name, "unit": item["unit"], "deducted": 0.0,
                 "restored": 0.0, "stock_after": None, "matched": False}
            )
            logger.info("Inventory item not found for '%s' - stock not changed", name)
            continue
        db.execute(
            update(InventoryItem)
            .where(InventoryItem.id == inv.id)
            .values(stock_quantity=InventoryItem.stock_quantity + sign * qty)
            .execution_options(synchronize_session=False)
        )
        db.refresh(inv)
        changes.append(
            {"item_name": inv.item_name, "unit": inv.unit,
             "deducted": -sign * qty if sign < 0 else 0.0,
             "restored": sign * qty if sign > 0 else 0.0,
             "stock_after": round(inv.stock_quantity, 3), "matched": True}
        )
    return changes


def deduct_stock(db: Session, shopkeeper_id: int, items: List[dict]) -> List[dict]:
    return _move_stock(db, shopkeeper_id, items, -1.0)


def restore_stock(db: Session, shopkeeper_id: int, items: List[dict]) -> List[dict]:
    return _move_stock(db, shopkeeper_id, items, 1.0)


def find_by_client_id(
    db: Session, shopkeeper_id: int, client_id: str
) -> Optional[Transaction]:
    """The saved entry with this phone number, inside one shop only."""
    if not client_id:
        return None
    return db.scalar(
        select(Transaction).where(
            Transaction.shopkeeper_id == shopkeeper_id,
            Transaction.client_id == client_id,
        )
    )


def _duplicate_result(db: Session, entry: ExtractedEntry, existing_tx: Transaction) -> dict:
    """Reply for a resent entry: the saved row, with no new balance or stock move."""
    customer = db.get(Customer, existing_tx.customer_id)
    balance = round(float(customer.total_balance_pkr), 2) if customer is not None else 0.0
    return {
        "customer": customer,
        "customer_is_new": False,
        "transaction": existing_tx,
        "current_balance_pkr": balance,
        "new_balance_pkr": balance,
        "stock_changes": [],
        "confirmation_message_urdu": build_confirmation(
            entry, current_balance_pkr=balance
        ),
    }


def apply_entry(
    db: Session,
    shopkeeper_id: int,
    entry: ExtractedEntry,
    commit: bool = True,
    client_id: Optional[str] = None,
) -> dict:
    """Preview or apply one parsed entry. Returns a dict of the changes."""
    tx_type = UDHAAR_GIVEN if entry.intent == "ADD_UDHAAR" else PAYMENT_RECEIVED
    amount = round(float(entry.amount_pkr or 0), 2)

    if entry.intent in ("ADD_UDHAAR", "RECORD_PAYMENT") and amount <= 0:
        raise LedgerError("Raqam 0 se zyada honi chahiye.", 422)
    if entry.intent == "UNKNOWN":
        raise LedgerError("Baat samajh nahi aayi. Dobara bolen.", 422)
    if not entry.customer_name:
        raise LedgerError("Customer ka naam nahi mila.", 422)

    if commit and client_id:
        existing_tx = find_by_client_id(db, shopkeeper_id, client_id)
        if existing_tx is not None:
            # The phone resent this entry (lost reply, double tap). Return the
            # saved row, change nothing: no new balance move, no stock move.
            return _duplicate_result(db, entry, existing_tx)

    existing = find_customer(db, shopkeeper_id, entry.customer_name)
    current_balance = round(existing.total_balance_pkr, 2) if existing else 0.0

    if entry.intent == "CHECK_BALANCE":
        if existing is None:
            raise LedgerError("Is naam ka customer nahi mila.", 404)
        message = build_confirmation(entry, current_balance_pkr=current_balance)
        return {
            "customer": existing,
            "customer_is_new": False,
            "transaction": None,
            "current_balance_pkr": current_balance,
            "new_balance_pkr": current_balance,
            "stock_changes": [],
            "confirmation_message_urdu": message,
        }

    if existing is None:
        # Preview mode must not create rows.
        customer = Customer(
            shopkeeper_id=shopkeeper_id,
            name=entry.customer_name.strip()[:120],
            total_balance_pkr=0.0,
        )
        is_new = True
        if commit:
            db.add(customer)
            db.flush()
    else:
        customer, is_new = existing, False

    delta = round(BALANCE_DELTA[tx_type] * amount, 2)
    new_balance = round(current_balance + delta, 2)

    # Use the name saved in the ledger, so the message matches the card shown.
    entry.customer_name = customer.name

    transaction = Transaction(
        customer_id=customer.id if customer.id else 0,
        shopkeeper_id=shopkeeper_id,
        client_id=client_id,
        type=tx_type,
        amount_pkr=amount,
        items_summary=item_summary(entry.items),
        items_json=encode_items(entry.items) if tx_type == UDHAAR_GIVEN else None,
        raw_transcript=entry.transcript[:1000] if entry.transcript else None,
        confidence_score=round(float(entry.confidence_score or 0), 2),
    )

    stock_changes: List[dict] = []
    if commit:
        try:
            # Atomic balance change. Read-modify-write in Python loses money when
            # two entries arrive together; UPDATE ... balance = balance + delta
            # cannot.
            db.execute(
                update(Customer)
                .where(Customer.id == customer.id)
                .values(total_balance_pkr=Customer.total_balance_pkr + delta)
                .execution_options(synchronize_session=False)
            )
            db.add(transaction)
            db.flush()
            if entry.intent == "ADD_UDHAAR":
                stock_changes = deduct_stock(db, shopkeeper_id, entry.items)
            db.commit()
        except IntegrityError:
            # Two sends with the same client_id arrived at the same time. The
            # other request saved its row first, so the one-client_id-per-shop
            # rule stopped ours. Undo our half-done work and answer with the row
            # that won, so the phone sees the saved entry and not an error.
            db.rollback()
            winner = find_by_client_id(db, shopkeeper_id, client_id)
            if winner is not None:
                logger.info(
                    "client_id %s raced: returning entry %s saved by the first request",
                    client_id, winner.id,
                )
                return _duplicate_result(db, entry, winner)
            raise
        db.refresh(transaction)
        db.refresh(customer)
        new_balance = round(customer.total_balance_pkr, 2)

    message = build_confirmation(entry, current_balance_pkr=current_balance)

    return {
        "customer": customer,
        "customer_is_new": is_new,
        "transaction": transaction if commit else None,
        "current_balance_pkr": current_balance,
        "new_balance_pkr": new_balance,
        "stock_changes": stock_changes,
        "confirmation_message_urdu": message,
    }


# --------------------------------------------------------------------------- #
# Entry history, edit and delete
# --------------------------------------------------------------------------- #

def get_customer(db: Session, shopkeeper_id: int, customer_id: int) -> Customer:
    customer = db.get(Customer, customer_id)
    if customer is None or customer.shopkeeper_id != shopkeeper_id:
        raise LedgerError("Customer nahi mila.", 404)
    return customer


def _get_transaction(db: Session, shopkeeper_id: int, transaction_id: int) -> Transaction:
    """A transaction, but only if it belongs to this shop."""
    tx = db.get(Transaction, transaction_id)
    if tx is None:
        raise LedgerError("Entry nahi mili.", 404)
    customer = db.get(Customer, tx.customer_id)
    if customer is None or customer.shopkeeper_id != shopkeeper_id:
        raise LedgerError("Entry nahi mili.", 404)
    return tx


def _shift_balance(db: Session, customer_id: int, delta: float) -> float:
    """Atomic balance move (no read-modify-write loss). Returns the new balance."""
    db.execute(
        update(Customer)
        .where(Customer.id == customer_id)
        .values(total_balance_pkr=Customer.total_balance_pkr + round(delta, 2))
        .execution_options(synchronize_session=False)
    )
    db.flush()
    db.expire_all()
    balance = db.scalar(select(Customer.total_balance_pkr).where(Customer.id == customer_id))
    return round(float(balance or 0.0), 2)


def customer_history(
    db: Session, shopkeeper_id: int, customer_id: int, limit: int = 100
) -> dict:
    customer = get_customer(db, shopkeeper_id, customer_id)
    rows = db.scalars(
        select(Transaction)
        .where(Transaction.customer_id == customer.id)
        .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        .limit(limit)
    ).all()
    return {
        "customer": customer,
        "transactions": rows,
        "balance": round(float(customer.total_balance_pkr), 2),
    }


def _apply_stock_for_edit(db: Session, shopkeeper_id: int, old_type: str, old_items: List[dict], new_type: str, new_items: List[dict]) -> List[dict]:
    """Make stock match the edited entry. Old goods go back, new goods come out."""
    changes: List[dict] = []
    if old_type == UDHAAR_GIVEN and old_items:
        changes.extend(restore_stock(db, shopkeeper_id, old_items))
    if new_type == UDHAAR_GIVEN and new_items:
        changes.extend(deduct_stock(db, shopkeeper_id, new_items))
    return changes


def edit_transaction(
    db: Session,
    shopkeeper_id: int,
    transaction_id: int,
    tx_type: Optional[str] = None,
    amount_pkr: Optional[float] = None,
    items_summary: Optional[str] = None,
    items: Optional[List[dict]] = None,
    raw_transcript: Optional[str] = None,
) -> dict:
    """Change a saved entry, move the balance, and make stock match the edit."""
    tx = _get_transaction(db, shopkeeper_id, transaction_id)

    new_type = (tx_type or tx.type).upper()
    if new_type not in BALANCE_DELTA:
        raise LedgerError("Entry ki qism galat hai.", 422)
    new_amount = round(float(tx.amount_pkr if amount_pkr is None else amount_pkr), 2)
    if new_amount <= 0:
        raise LedgerError("Raqam 0 se zyada honi chahiye.", 422)

    old_delta = BALANCE_DELTA[tx.type] * float(tx.amount_pkr)
    new_delta = BALANCE_DELTA[new_type] * new_amount
    old_type = tx.type
    old_items = decode_items(tx) if old_type == UDHAAR_GIVEN else []

    if tx_type is not None and new_type != UDHAAR_GIVEN:
        new_items = []
    elif items is not None:
        new_items = items
    elif items_summary is not None:
        # The text is the new truth; read its leading quantities from it.
        probe = Transaction(type=new_type, amount_pkr=new_amount, items_summary=items_summary)
        new_items = decode_items(probe)
    else:
        new_items = old_items
    if new_type != UDHAAR_GIVEN:
        new_items = []

    stock_changes = _apply_stock_for_edit(db, shopkeeper_id, old_type, old_items, new_type, new_items)

    tx.type = new_type
    tx.amount_pkr = new_amount
    if items is not None:
        tx.items_summary = item_summary(items)[:500] or None
        tx.items_json = encode_items(new_items)
    elif items_summary is not None:
        tx.items_summary = items_summary[:500] or None
        tx.items_json = encode_items(new_items)
    if new_type != UDHAAR_GIVEN:
        tx.items_json = None
    if raw_transcript is not None:
        tx.raw_transcript = raw_transcript[:1000] or None

    balance = _shift_balance(db, tx.customer_id, new_delta - old_delta)
    db.commit()
    db.refresh(tx)
    customer = db.get(Customer, tx.customer_id)
    logger.info(
        "transaction %s edited: %s %s -> %s %s", tx.id, old_delta, tx.amount_pkr, new_delta, tx.type
    )
    return {"transaction": tx, "customer": customer, "balance": balance, "stock_changes": stock_changes}


def delete_transaction(db: Session, shopkeeper_id: int, transaction_id: int) -> dict:
    """Remove a saved entry, undo its balance, and put its goods back in stock."""
    tx = _get_transaction(db, shopkeeper_id, transaction_id)
    customer_id = tx.customer_id
    old_delta = BALANCE_DELTA[tx.type] * float(tx.amount_pkr)
    old_items = decode_items(tx) if tx.type == UDHAAR_GIVEN else []

    stock_changes = restore_stock(db, shopkeeper_id, old_items) if old_items else []
    db.delete(tx)
    balance = _shift_balance(db, customer_id, -old_delta)
    db.commit()
    customer = db.get(Customer, customer_id)
    logger.info("transaction %s deleted, balance moved by %s", transaction_id, -old_delta)
    return {"transaction": None, "customer": customer, "balance": balance, "stock_changes": stock_changes}


# --------------------------------------------------------------------------- #
# Backup and restore (one shop, plain JSON)
# --------------------------------------------------------------------------- #

BACKUP_FORMAT = "bolkhata-backup"
BACKUP_VERSION = 1


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def build_backup(db: Session, shop: Shopkeeper) -> dict:
    """Everything needed to rebuild one shop's khata. No passwords, no keys."""
    customers = db.scalars(
        select(Customer).where(Customer.shopkeeper_id == shop.id).order_by(Customer.id)
    ).all()

    transactions = db.scalars(
        select(Transaction)
        .join(Customer, Transaction.customer_id == Customer.id)
        .where(Customer.shopkeeper_id == shop.id)
        .order_by(Transaction.created_at, Transaction.id)
    ).all()

    by_customer: dict[int, list[dict]] = {c.id: [] for c in customers}
    for tx in transactions:
        by_customer.setdefault(tx.customer_id, []).append(
            {
                "id": tx.id,
                "type": tx.type,
                "amount_pkr": round(float(tx.amount_pkr), 2),
                "items_summary": tx.items_summary,
                "items": decode_items(tx) if tx.type == UDHAAR_GIVEN else [],
                "raw_transcript": tx.raw_transcript,
                "confidence_score": round(float(tx.confidence_score or 0), 2),
                "created_at": _iso(tx.created_at),
            }
        )

    inventory = db.scalars(
        select(InventoryItem).where(InventoryItem.shopkeeper_id == shop.id).order_by(InventoryItem.item_name)
    ).all()

    # A balance can come from an old paper khata with no entries behind it.
    # Keep that part apart, so restore does not lose it.
    def opening_balance(customer: Customer) -> float:
        moved = sum(
            BALANCE_DELTA[tx["type"]] * float(tx["amount_pkr"])
            for tx in by_customer.get(customer.id, [])
        )
        return round(float(customer.total_balance_pkr) - moved, 2)

    return {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "shop": {"name": shop.shop_name, "phone_number": shop.phone_number, "username": shop.username},
        "totals": {
            "customers": len(customers),
            "transactions": len(transactions),
            # Same meaning as the app's "Total Udhaar Lena Hai" card.
            "receivable_pkr": round(
                sum(float(c.total_balance_pkr) for c in customers if c.total_balance_pkr > 0), 2
            ),
            "net_balance_pkr": round(sum(float(c.total_balance_pkr) for c in customers), 2),
        },
        "customers": [
            {
                "id": c.id,
                "name": c.name,
                "phone_number": c.phone_number,
                "total_balance_pkr": round(float(c.total_balance_pkr), 2),
                "opening_balance_pkr": opening_balance(c),
                "created_at": _iso(c.created_at),
                "transactions": by_customer.get(c.id, []),
            }
            for c in customers
        ],
        "inventory": [
            {
                "item_name": i.item_name,
                "unit": i.unit,
                "stock_quantity": round(float(i.stock_quantity), 3),
                "low_stock_threshold": round(float(i.low_stock_threshold), 3),
            }
            for i in inventory
        ],
    }


def _as_naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    """SQLite stores naive datetimes; keep restored stamps in the same form."""
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def restore_backup(db: Session, shop: Shopkeeper, payload) -> dict:
    """Replace this shop's khata with a backup file, in one transaction.

    Balances are rebuilt from the transactions, so a hand-edited file cannot leave
    a customer with a balance that does not match their entries.
    """
    if str(payload.format) != BACKUP_FORMAT:
        raise LedgerError("Yeh BolKhata ka backup file nahi hai.", 422)
    if int(payload.version) != BACKUP_VERSION:
        raise LedgerError(f"Backup version {payload.version} support nahi hai.", 422)

    customer_ids = select(Customer.id).where(Customer.shopkeeper_id == shop.id)
    db.execute(delete(Transaction).where(Transaction.customer_id.in_(customer_ids)))
    db.execute(delete(Customer).where(Customer.shopkeeper_id == shop.id))
    db.execute(delete(InventoryItem).where(InventoryItem.shopkeeper_id == shop.id))
    db.flush()

    tx_count = 0
    for row in payload.customers:
        customer = Customer(
            shopkeeper_id=shop.id,
            name=row.name.strip()[:120],
            phone_number=(row.phone_number or None),
            total_balance_pkr=0.0,
            created_at=_as_naive_utc(getattr(row, "created_at", None)) or datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(customer)
        db.flush()

        balance = round(float(row.opening_balance_pkr or 0), 2)
        for tx in row.transactions:
            db.add(
                Transaction(
                    customer_id=customer.id,
                    type=tx.type,
                    amount_pkr=round(float(tx.amount_pkr), 2),
                    items_summary=(tx.items_summary or None),
                    items_json=encode_items([i.model_dump() for i in tx.items]) if tx.type == UDHAAR_GIVEN else None,
                    raw_transcript=(tx.raw_transcript or None),
                    confidence_score=round(float(tx.confidence_score or 0), 2),
                    created_at=_as_naive_utc(tx.created_at) or datetime.now(timezone.utc).replace(tzinfo=None),
                )
            )
            balance += BALANCE_DELTA[tx.type] * float(tx.amount_pkr)
            tx_count += 1
        customer.total_balance_pkr = round(balance, 2)

    for item in payload.inventory:
        db.add(
            InventoryItem(
                shopkeeper_id=shop.id,
                item_name=item.item_name.strip()[:120],
                unit=(item.unit or "kg")[:16],
                stock_quantity=float(item.stock_quantity or 0),
                low_stock_threshold=float(item.low_stock_threshold or 0),
            )
        )

    db.commit()
    logger.info(
        "restore shop=%s customers=%s transactions=%s inventory=%s",
        shop.id, len(payload.customers), tx_count, len(payload.inventory),
    )
    return {
        "shop_name": shop.shop_name,
        "customers": len(payload.customers),
        "transactions": tx_count,
        "inventory": len(payload.inventory),
    }


PKT = timezone(timedelta(hours=5))  # Pakistan Standard Time, no daylight saving


def today_bounds() -> tuple[datetime, datetime]:
    """Midnight-to-midnight in Karachi, returned as naive UTC for the DB compare."""
    now_pkt = datetime.now(timezone.utc).astimezone(PKT)
    start_pkt = now_pkt.replace(hour=0, minute=0, second=0, microsecond=0)
    start = start_pkt.astimezone(timezone.utc).replace(tzinfo=None)
    return start, start + timedelta(days=1)


def dashboard_metrics(db: Session, shopkeeper_id: int) -> dict:
    shop = get_shop(db, shopkeeper_id)

    total_receivable = db.scalar(
        select(func.coalesce(func.sum(Customer.total_balance_pkr), 0.0)).where(
            Customer.shopkeeper_id == shopkeeper_id, Customer.total_balance_pkr > 0
        )
    ) or 0.0

    customers_count = db.scalar(
        select(func.count(Customer.id)).where(Customer.shopkeeper_id == shopkeeper_id)
    ) or 0
    udhaar_customers_count = db.scalar(
        select(func.count(Customer.id)).where(
            Customer.shopkeeper_id == shopkeeper_id, Customer.total_balance_pkr > 0
        )
    ) or 0

    start, end = today_bounds()
    today_collected = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_pkr), 0.0))
        .join(Customer, Transaction.customer_id == Customer.id)
        .where(
            Customer.shopkeeper_id == shopkeeper_id,
            Transaction.type == PAYMENT_RECEIVED,
            Transaction.created_at >= start,
            Transaction.created_at < end,
        )
    ) or 0.0

    today_udhaar = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_pkr), 0.0))
        .join(Customer, Transaction.customer_id == Customer.id)
        .where(
            Customer.shopkeeper_id == shopkeeper_id,
            Transaction.type == UDHAAR_GIVEN,
            Transaction.created_at >= start,
            Transaction.created_at < end,
        )
    ) or 0.0

    low_stock = db.scalars(
        select(InventoryItem)
        .where(
            InventoryItem.shopkeeper_id == shopkeeper_id,
            InventoryItem.stock_quantity <= InventoryItem.low_stock_threshold,
        )
        .order_by(InventoryItem.stock_quantity)
    ).all()

    return {
        "shop_name": shop.shop_name,
        "total_receivable_pkr": round(float(total_receivable), 2),
        "today_collected_pkr": round(float(today_collected), 2),
        "today_udhaar_pkr": round(float(today_udhaar), 2),
        "customers_count": int(customers_count),
        "udhaar_customers_count": int(udhaar_customers_count),
        "low_stock": [
            {
                "id": item.id,
                "item_name": item.item_name,
                "unit": item.unit,
                "stock_quantity": item.stock_quantity,
                "low_stock_threshold": item.low_stock_threshold,
            }
            for item in low_stock
        ],
        "low_stock_count": len(low_stock),
    }


# --------------------------------------------------------------------------- #
# WhatsApp reminder
# --------------------------------------------------------------------------- #

def normalise_pk_phone(phone: Optional[str]) -> Optional[str]:
    """03001234567 -> 923001234567 (wa.me needs a country code, no +)."""
    if not phone:
        return None
    digits = "".join(ch for ch in phone if ch.isdigit())
    if not digits:
        return None
    if digits.startswith("92"):
        return digits
    if digits.startswith("0"):
        return "92" + digits[1:]
    if len(digits) == 10 and digits.startswith("3"):
        return "92" + digits
    return digits


def add_opening_customers(
    db: Session,
    shopkeeper_id: int,
    rows: List[dict],
) -> dict:
    """Enter paper-khata balances at onboarding. No entry rows are made.

    The balance sits in total_balance_pkr only. build_backup then reports it
    as opening_balance_pkr (balance minus entries), so a later backup keeps
    the paper part apart from entries made in the app. A row whose name
    already exists in this shop is skipped, not duplicated.
    """
    shop = get_shop(db, shopkeeper_id)
    added = 0
    skipped: List[str] = []
    for row in rows:
        name = str(row.get("name") or "").strip()[:120]
        if not name:
            continue
        if find_customer(db, shopkeeper_id, name) is not None:
            skipped.append(name)
            continue
        db.add(
            Customer(
                shopkeeper_id=shopkeeper_id,
                name=name,
                phone_number=(str(row.get("phone_number") or "").strip() or None),
                total_balance_pkr=round(float(row.get("opening_balance_pkr") or 0), 2),
            )
        )
        db.flush()
        added += 1
    db.commit()
    receivable = sum(
        float(c.total_balance_pkr)
        for c in db.scalars(
            select(Customer).where(
                Customer.shopkeeper_id == shopkeeper_id,
                Customer.total_balance_pkr > 0,
            )
        ).all()
    )
    logger.info(
        "opening import shop=%s added=%s skipped=%s",
        shopkeeper_id, added, skipped,
    )
    return {
        "shop_name": shop.shop_name,
        "customers_added": added,
        "total_receivable_pkr": round(receivable, 2),
        "skipped": skipped,
    }


def build_reminder(db: Session, customer: Customer) -> dict:
    shop = get_shop(db, customer.shopkeeper_id)
    balance = round(float(customer.total_balance_pkr), 2)
    first_name = customer.name.split()[0] if customer.name else "Sahab"

    roman = (
        f"Assalam-o-Alaikum {first_name} bhai! {shop.shop_name} ki taraf se yaad dehani: "
        f"aap ke khate par Rs {balance:,.0f} udhaar baqi hai. "
        f"Bara-e-karam waqt par ada kar dein. Shukriya!"
    )
    # Same message in Urdu script, for the customer who prefers to read Urdu.
    urdu = (
        f"اسلام علیکم! آپ کے کھاتے پر {balance:,.0f} روپے ادھار باقی ہے۔ "
        "براہ کرم وقت پر ادا کریں۔ شکریہ!"
        f" ({shop.shop_name})"
    )
    message = f"{roman}\n\n{urdu}"

    phone = normalise_pk_phone(customer.phone_number)
    from urllib.parse import quote

    encoded = quote(message, safe="")
    # Click-to-chat only: the shopkeeper still has to press Send inside WhatsApp.
    url = f"https://wa.me/{phone}?text={encoded}" if phone else f"https://wa.me/?text={encoded}"

    return {
        "customer_id": customer.id,
        "customer_name": customer.name,
        "balance_pkr": balance,
        "phone_number": customer.phone_number,
        "has_phone": bool(phone),
        "whatsapp_url": url,
        "message": message,
    }
