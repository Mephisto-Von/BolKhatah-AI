"""Pydantic request/response models."""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

Intent = Literal["ADD_UDHAAR", "RECORD_PAYMENT", "CHECK_BALANCE", "UNKNOWN"]


class ItemOut(BaseModel):
    name: str
    quantity: float
    unit: str


class CustomerOut(BaseModel):
    id: int
    name: str
    phone_number: Optional[str] = None
    total_balance_pkr: float
    last_transaction_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class LowStockOut(BaseModel):
    id: int
    item_name: str
    unit: str
    stock_quantity: float
    low_stock_threshold: float


class DashboardSummaryOut(BaseModel):
    shop_name: str
    total_receivable_pkr: float
    today_collected_pkr: float
    today_udhaar_pkr: float
    customers_count: int
    udhaar_customers_count: int
    low_stock: List[LowStockOut]
    low_stock_count: int


class StockChangeOut(BaseModel):
    item_name: str
    unit: str
    deducted: float
    restored: float = 0.0
    stock_after: Optional[float] = None
    matched: bool


class VoiceEntryOut(BaseModel):
    """Result of the voice pipeline. Same shape for preview and committed."""

    transcript: str
    stt_provider: str
    parser: str  # openai | gemini | offline-rules | manual
    intent: Intent
    customer_id: Optional[int] = None
    customer_name: Optional[str] = None
    customer_is_new: bool = False
    amount_pkr: float = 0.0
    items: List[ItemOut] = Field(default_factory=list)
    confirmation_message_urdu: str = ""
    confidence_score: float = 0.0
    current_balance_pkr: Optional[float] = None
    new_balance_pkr: Optional[float] = None
    committed: bool = False
    transaction_id: Optional[int] = None
    stock_changes: List[StockChangeOut] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class TransactionOut(BaseModel):
    id: int
    type: str
    amount_pkr: float
    items_summary: Optional[str] = None
    items: List[ItemOut] = Field(default_factory=list)
    raw_transcript: Optional[str] = None
    confidence_score: float = 0.0
    created_at: datetime

    model_config = {"from_attributes": True}


class CustomerHistoryOut(BaseModel):
    customer_id: int
    customer_name: str
    balance_pkr: float
    transactions: List[TransactionOut]


class TransactionEditIn(BaseModel):
    """Only the fields that are sent are changed."""

    type: Optional[Literal["UDHAAR_GIVEN", "PAYMENT_RECEIVED"]] = None
    amount_pkr: Optional[float] = Field(default=None, gt=0)
    items_summary: Optional[str] = Field(default=None, max_length=500)
    items: Optional[List[ItemOut]] = None
    raw_transcript: Optional[str] = Field(default=None, max_length=1000)


class TransactionChangeOut(BaseModel):
    transaction: Optional[TransactionOut] = None
    customer_id: int
    customer_name: str
    deleted: bool = False
    balance_pkr: float
    stock_changes: List[StockChangeOut] = Field(default_factory=list)


class BackupTransactionIn(BaseModel):
    type: Literal["UDHAAR_GIVEN", "PAYMENT_RECEIVED"]
    amount_pkr: float = Field(gt=0)
    items_summary: Optional[str] = None
    items: List[ItemOut] = Field(default_factory=list)
    raw_transcript: Optional[str] = None
    confidence_score: float = 0.0
    created_at: Optional[datetime] = None


class BackupCustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone_number: Optional[str] = None
    # Balance that has no entry behind it (an old paper khata).
    opening_balance_pkr: float = 0.0
    created_at: Optional[datetime] = None
    transactions: List[BackupTransactionIn] = Field(default_factory=list)


class BackupInventoryIn(BaseModel):
    item_name: str = Field(min_length=1, max_length=120)
    unit: str = "kg"
    stock_quantity: float = 0.0
    low_stock_threshold: float = 0.0


class BackupIn(BaseModel):
    """A file made by GET /api/backup. Extra keys are ignored on purpose."""

    format: str
    version: int
    customers: List[BackupCustomerIn] = Field(default_factory=list)
    inventory: List[BackupInventoryIn] = Field(default_factory=list)


class RestoreOut(BaseModel):
    shop_name: str
    customers: int
    transactions: int
    inventory: int
    balances_recalculated: bool = True


class OpeningCustomerIn(BaseModel):
    """One paper-khata row: a name and the balance written on paper."""

    name: str = Field(min_length=1, max_length=120)
    phone_number: Optional[str] = None
    opening_balance_pkr: float = 0.0

    @field_validator("opening_balance_pkr")
    @classmethod
    def _round_opening(cls, v: float) -> float:
        return round(float(v), 2)


class OpeningImportIn(BaseModel):
    """Paper balances for a new shop. Mirrors the backup customer shape."""

    customers: List[OpeningCustomerIn] = Field(default_factory=list)


class OpeningImportOut(BaseModel):
    shop_name: str
    customers_added: int
    total_receivable_pkr: float
    skipped: List[str] = Field(default_factory=list)


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    shopkeeper_id: int
    shop_name: str
    username: str


class TextEntryIn(BaseModel):
    transcript: str = Field(min_length=1, max_length=1000)
    commit: bool = False
    allow_unknown_customer: bool = False


class CommitIn(BaseModel):
    """Payload sent by the UI after the shopkeeper taps 'Theek Hai'.

    client_id is the phone-made number for this entry. It stays the same on a
    resend, so the server can say "already saved" instead of saving twice.
    Optional: older app versions send none, and they behave as before.
    """

    client_id: Optional[str] = Field(default=None, max_length=64)
    intent: Intent
    customer_name: str = Field(min_length=1, max_length=120)
    amount_pkr: float = Field(ge=0)
    items: List[ItemOut] = Field(default_factory=list)
    raw_transcript: str = ""
    confidence_score: float = 0.0
    confirmation_message_urdu: str = ""

    @field_validator("amount_pkr")
    @classmethod
    def _round_amount(cls, v: float) -> float:
        return round(float(v), 2)


class ReminderOut(BaseModel):
    customer_id: int
    customer_name: str
    balance_pkr: float
    phone_number: Optional[str]
    has_phone: bool = False
    whatsapp_url: str
    message: str


class HealthOut(BaseModel):
    status: str
    database: str
    stt_provider: Optional[str]
    llm_provider: str
