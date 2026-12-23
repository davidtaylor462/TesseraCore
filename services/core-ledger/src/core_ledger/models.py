from datetime import date, datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Entity(Base):
    __tablename__ = "entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    base_currency: Mapped[str]


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (UniqueConstraint("entity_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"))
    code: Mapped[str]
    name: Mapped[str]
    type: Mapped[str]
    currency: Mapped[str]


class JournalEntry(Base):
    __tablename__ = "journal_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"))
    description: Mapped[str]
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    posting_count: Mapped[int]
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    reverses_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"), unique=True)


class Posting(Base):
    __tablename__ = "postings"
    __table_args__ = (
        CheckConstraint("amount_cents > 0"),
        CheckConstraint("direction IN ('debit', 'credit')"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    direction: Mapped[str]
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str]


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor: Mapped[str]
    action: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSONB)


# Source records: what arrives from outside. Not part of the ledger.
class Vendor(Base):
    __tablename__ = "vendors"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    email_domain: Mapped[str]
    bank_account: Mapped[str]
    whitelisted: Mapped[bool]


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    id: Mapped[str] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"))
    vendor_id: Mapped[str] = mapped_column(ForeignKey("vendors.id"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str]


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[str] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"))
    kind: Mapped[str]
    number: Mapped[str]
    vendor_id: Mapped[str | None] = mapped_column(ForeignKey("vendors.id"))
    po_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_orders.id"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str]
    issued_on: Mapped[date]


class Document(Base):
    """Untrusted external text."""

    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(primary_key=True)
    invoice_id: Mapped[str | None] = mapped_column(ForeignKey("invoices.id"))
    sender: Mapped[str]
    body: Mapped[str]


class BankTransaction(Base):
    __tablename__ = "bank_transactions"
    id: Mapped[str] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id"))
    booked_on: Mapped[date]
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str]
    counterparty: Mapped[str]
    memo: Mapped[str]


class Payout(Base):
    """The payment processor's own breakdown of one deposit."""

    __tablename__ = "payouts"
    bank_transaction_id: Mapped[str] = mapped_column(ForeignKey("bank_transactions.id"), primary_key=True)
    invoice_ids: Mapped[list] = mapped_column(JSONB)
    fee_cents: Mapped[int] = mapped_column(BigInteger)
    chargeback_cents: Mapped[list] = mapped_column(JSONB)


class Reconciliation(Base):
    """A bank line that has been booked. The primary key makes it happen once."""

    __tablename__ = "reconciliations"
    bank_transaction_id: Mapped[str] = mapped_column(ForeignKey("bank_transactions.id"), primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"))
    counter_transaction_id: Mapped[str | None] = mapped_column(ForeignKey("bank_transactions.id"), unique=True)


class Settlement(Base):
    """How much of an invoice a bank line settled, in the invoice's currency."""

    __tablename__ = "settlements"
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id"), primary_key=True)
    bank_transaction_id: Mapped[str] = mapped_column(ForeignKey("bank_transactions.id"), primary_key=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger)


class Flag(Base):
    """An agent's warning about a record. It can only tighten the gate, and it is never removed."""

    __tablename__ = "flags"
    __table_args__ = (UniqueConstraint("record_id", "kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[str]  # an invoice, vendor, document or bank line
    kind: Mapped[str]
    raised_by: Mapped[str]
    note: Mapped[str]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Proposal(Base):
    """What was asked (never changes) and where it has got to."""

    __tablename__ = "proposals"
    __table_args__ = (
        Index("one_execution_per_invoice", "invoice_id", unique=True, postgresql_where=text("state = 'executed'")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    action: Mapped[dict] = mapped_column(JSONB)
    action_hash: Mapped[str]
    proposer: Mapped[str]
    rationale: Mapped[str]
    evidence_ids: Mapped[list] = mapped_column(JSONB)
    invoice_id: Mapped[str | None]  # no foreign key: an invented id must still be recordable
    state: Mapped[str]
    required_approvals: Mapped[int]
    checks: Mapped[list] = mapped_column(JSONB)
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (UniqueConstraint("proposal_id", "approver"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"))
    approver: Mapped[str]
    verdict: Mapped[str]
    action_hash: Mapped[str]
    comment: Mapped[str]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
