"""Database schema for BolKhata AI."""

from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

UDHAAR_GIVEN = "UDHAAR_GIVEN"
PAYMENT_RECEIVED = "PAYMENT_RECEIVED"
TRANSACTION_TYPES = (UDHAAR_GIVEN, PAYMENT_RECEIVED)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Shopkeeper(Base):
    __tablename__ = "shopkeepers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop_name: Mapped[str] = mapped_column(String(160), nullable=False)
    phone_number: Mapped[str] = mapped_column(String(32), nullable=False)
    # Login for this shop. Nullable so an older database can be upgraded in place.
    username: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    customers: Mapped[list["Customer"]] = relationship(
        back_populates="shopkeeper", cascade="all, delete-orphan"
    )
    inventory: Mapped[list["InventoryItem"]] = relationship(
        back_populates="shopkeeper", cascade="all, delete-orphan"
    )


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shopkeeper_id: Mapped[int] = mapped_column(
        ForeignKey("shopkeepers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Positive = customer owes the shop (udhaar). Negative = shop owes customer.
    total_balance_pkr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    shopkeeper: Mapped["Shopkeeper"] = relationship(back_populates="customers")
    transactions: Mapped[list["Transaction"]] = relationship(
        back_populates="customer", cascade="all, delete-orphan", order_by="Transaction.created_at.desc()"
    )

    __table_args__ = (Index("ix_customers_shop_balance", "shopkeeper_id", "total_balance_pkr"),)

    @property
    def balance_pkr(self) -> float:
        return round(self.total_balance_pkr, 2)


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Denormalized shop id, so the same client_id can be used by two shops
    # without clashing. Null on rows saved before this column existed.
    shopkeeper_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # The phone's own number for this entry. A resend after a lost reply
    # carries the same number, so the server saves the entry only once.
    # Null when the phone sent no number (older app versions).
    client_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_pkr: Mapped[float] = mapped_column(Float, nullable=False)
    items_summary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Structured goods as JSON: [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}].
    # Lets edit/delete put the exact goods back into stock. Older rows have only
    # items_summary; the ledger falls back to parsing that text.
    items_json: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    raw_transcript: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )

    customer: Mapped["Customer"] = relationship(back_populates="transactions")

    __table_args__ = (
        CheckConstraint(
            "type IN ('UDHAAR_GIVEN', 'PAYMENT_RECEIVED')", name="ck_transactions_type"
        ),
        Index("ix_transactions_customer_created", "customer_id", "created_at"),
        # One client_id per shop. Null values never clash in SQLite/Postgres,
        # so old rows without a client_id stay valid.
        UniqueConstraint("shopkeeper_id", "client_id", name="uq_transactions_shop_client"),
    )


class InventoryItem(Base):
    __tablename__ = "inventory_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shopkeeper_id: Mapped[int] = mapped_column(
        ForeignKey("shopkeepers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_name: Mapped[str] = mapped_column(String(120), nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False, default="kg")
    stock_quantity: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    low_stock_threshold: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    shopkeeper: Mapped["Shopkeeper"] = relationship(back_populates="inventory")
