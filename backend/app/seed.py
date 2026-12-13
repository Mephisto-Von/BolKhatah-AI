"""Demo data for a Pakistani karyana store.

Run from the backend folder:
    python -m app.seed
"""

import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .auth import hash_password
from .config import settings
from .db import SessionLocal, init_db
from .models import (
    PAYMENT_RECEIVED,
    UDHAAR_GIVEN,
    Customer,
    InventoryItem,
    Shopkeeper,
    Transaction,
)

SHOP_NAME = "Al-Madina Karyana Store"
SHOP_PHONE = "0300-1234567"

CUSTOMERS = [
    ("Ali Raza", "0321-1234567", 3450.0),
    ("Usman Tariq", "0300-5556677", 800.0),
    ("Bilal Ahmed", "0333-4455667", 1500.0),
    ("Farhan Iqbal", "0345-1112233", 0.0),
    ("Ayesha Bibi", "0312-3334455", 2750.0),
    ("Hamza Khan", "0321-9998877", 620.0),
]

INVENTORY = [
    ("Chawal", "kg", 40, 10),
    ("Cheeni", "kg", 12, 15),
    ("Tel", "liter", 20, 5),
    ("Doodh", "pack", 30, 10),
    ("Aata", "kg", 25, 8),
    ("Daal", "kg", 6, 10),
    ("Chai Patti", "pack", 9, 10),
    ("Sabun", "piece", 24, 6),
]

# (customer index, type, amount, items summary, transcript, hours ago)
HISTORY = [
    (0, UDHAAR_GIVEN, 3450.0, "10 kg Chawal, 2 liter Tel",
     "Ali bhai ke naam dedh hazar rupay 10 kilo chawal aur 2 liter tel likh lo", 30),
    (1, UDHAAR_GIVEN, 1600.0, "8 kg Cheeni", "Usman ke naam 1600 rupay 8 kilo cheeni udhaar", 26),
    (1, PAYMENT_RECEIVED, 800.0, None, "Usman ne 800 rupay jama karwa diye", 2),
    (2, UDHAAR_GIVEN, 1500.0, "5 kg Chawal", "Bilal ke naam 1500 rupay 5 kilo chawal likh do", 20),
    (3, PAYMENT_RECEIVED, 250.0, None, "dhai sau rupay Farhan se wasool ho gaye", 4),
    (4, UDHAAR_GIVEN, 2750.0, "5 kg Cheeni, 3 liter Tel, 2 pack Doodh",
     "Ayesha bibi ke khate mein dhai hazar paanch sau rupay likh do", 48),
    (5, UDHAAR_GIVEN, 620.0, "1 pack Chai Patti", "Hamza ke naam 620 rupay chai patti likh lo", 8),
]


def _set_login(db, shop: Shopkeeper) -> None:
    """Create the shop login, or repair one that has no password yet."""
    password = settings.shop_password or secrets.token_urlsafe(9)
    shop.username = settings.shop_username.strip().lower()
    shop.password_hash = hash_password(password)
    db.commit()
    print(f"Login ready -> username: {shop.username}   password: {password}")
    if not settings.shop_password:
        print("Random password (SHOP_PASSWORD was empty). Put it in backend/.env to keep it.")


def seed(force: bool = False) -> None:
    init_db()
    db = SessionLocal()
    try:
        existing = db.scalar(select(Shopkeeper).where(Shopkeeper.phone_number == SHOP_PHONE))
        if existing and not force:
            if existing.password_hash is None:
                _set_login(db, existing)
            print(f"Seed already present: shop_id={existing.id} ({existing.shop_name}). Nothing to do.")
            return

        shop = existing or Shopkeeper(shop_name=SHOP_NAME, phone_number=SHOP_PHONE)
        if existing is None:
            db.add(shop)
            db.flush()
        _set_login(db, shop)

        for name, unit, stock, threshold in INVENTORY:
            db.add(
                InventoryItem(
                    shopkeeper_id=shop.id,
                    item_name=name,
                    unit=unit,
                    stock_quantity=stock,
                    low_stock_threshold=threshold,
                )
            )

        customers = []
        for name, phone, _balance in CUSTOMERS:
            customer = Customer(shopkeeper_id=shop.id, name=name, phone_number=phone, total_balance_pkr=0.0)
            db.add(customer)
            customers.append(customer)
        db.flush()

        now = datetime.now(timezone.utc)
        for idx, tx_type, amount, summary, transcript, hours_ago in HISTORY:
            customer = customers[idx]
            db.add(
                Transaction(
                    customer_id=customer.id,
                    type=tx_type,
                    amount_pkr=amount,
                    items_summary=summary,
                    raw_transcript=transcript,
                    confidence_score=0.92,
                    created_at=now - timedelta(hours=hours_ago),
                )
            )
            delta = amount if tx_type == UDHAAR_GIVEN else -amount
            customer.total_balance_pkr = round(customer.total_balance_pkr + delta, 2)

        db.commit()
        print(f"Seeded shop '{shop.shop_name}' (id={shop.id}) with {len(customers)} customers.")
        print("Demo: Ali Raza 3,450 | Usman 800 | Bilal 1,500 | Farhan 0 | Ayesha 2,750 | Hamza 620")
    finally:
        db.close()


def create_shop(name: str, phone: str, username: str, password: str | None = None) -> Shopkeeper:
    """Add another shop with its own login. Used for a second shop on one Wi-Fi."""
    init_db()
    db = SessionLocal()
    try:
        login = username.strip().lower()
        if db.scalar(select(Shopkeeper).where(Shopkeeper.username == login)):
            raise SystemExit(f"Username '{login}' pehle se maujood hai. Doosra chunen.")
        pwd = password or secrets.token_urlsafe(9)
        shop = Shopkeeper(
            shop_name=name.strip()[:160],
            phone_number=(phone or "").strip()[:32],
            username=login,
            password_hash=hash_password(pwd),
        )
        db.add(shop)
        db.commit()
        db.refresh(shop)
        print(f"Shop '{shop.shop_name}' (id={shop.id}) -> username: {shop.username}   password: {pwd}")
        return shop
    finally:
        db.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Seed the demo shop, or add another shop.")
    parser.add_argument("--new-shop", metavar="NAME", help="Create another shop account with this name")
    parser.add_argument("--phone", default="", help="Phone for --new-shop")
    parser.add_argument("--username", help="Login name for --new-shop")
    parser.add_argument("--password", help="Password for --new-shop (random if left out)")
    args = parser.parse_args()

    if args.new_shop:
        if not args.username:
            parser.error("--new-shop needs --username")
        create_shop(args.new_shop, args.phone, args.username, args.password)
    else:
        seed()
