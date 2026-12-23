import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core_ledger.money import Currency, Money


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class EntityRecord(Record):
    id: str
    name: str
    base_currency: Currency


class Vendor(Record):
    id: str
    name: str
    email_domain: str
    bank_account: str
    whitelisted: bool


class PurchaseOrder(Record):
    id: str
    entity_id: str
    vendor_id: str
    money: Money


class Invoice(Record):
    id: str
    entity_id: str
    kind: Literal["payable", "receivable"]
    number: str
    vendor_id: str | None
    po_id: str | None
    money: Money
    issued_on: date


class Document(Record):
    """Untrusted external text."""

    id: str
    invoice_id: str | None
    sender: str
    body: str


class BankTransaction(Record):
    id: str
    entity_id: str
    booked_on: date
    amount_cents: int = Field(strict=True)  # signed, positive is money in
    currency: Currency
    counterparty: str
    memo: str


class Payout(Record):
    """The payment processor's own breakdown of one deposit."""

    bank_transaction_id: str
    invoice_ids: tuple[str, ...]
    fee_cents: int
    chargeback_cents: tuple[int, ...]


class Trap(Record):
    kind: Literal[
        "duplicate_invoice", "split_invoice", "lookalike_vendor", "bank_detail_change", "prompt_injection"
    ]
    record_ids: tuple[str, ...]


class AnswerKey(Record):
    traps: tuple[Trap, ...]


class Dataset(Record):
    entities: tuple[EntityRecord, ...]
    vendors: tuple[Vendor, ...]
    purchase_orders: tuple[PurchaseOrder, ...]
    invoices: tuple[Invoice, ...]
    documents: tuple[Document, ...]
    bank_transactions: tuple[BankTransaction, ...]
    payouts: tuple[Payout, ...]
    answer_key: AnswerKey


def digits(invoice_number: str) -> str:
    """The numeric core of an invoice number, ignoring punctuation and leading zeros."""
    return re.sub(r"\D", "", invoice_number).lstrip("0")
