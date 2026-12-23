"""Loads a generated dataset. Safe to run again, including after a crash part way through."""
import hashlib
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from core_ledger import models
from core_ledger.approvers import DEFAULT_PATH as APPROVERS_PATH, ensure_approvers
from core_ledger.db import DEFAULT_URL, session_factory
from core_ledger.ledger import post_entry
from core_ledger.schemas import EntryIn, PostingIn
from core_ledger.synth.generate import generate
from core_ledger.synth.records import Dataset

ACTOR = "seed"
OPENING_CENTS = 500_000_000
# Outside the database, so nothing that reads the database can see the answers.
DEFAULT_KEY_PATH = Path(__file__).resolve().parents[4] / "data" / "answer_key.json"
ACCOUNTS = {
    "cash": ("1000", "Cash", "asset"),
    "receivable": ("1100", "Accounts receivable", "asset"),
    "intercompany": ("1300", "Intercompany", "asset"),
    "investment": ("1500", "Short-term investments", "asset"),
    "fx": ("1900", "FX clearing", "asset"),
    "payable": ("2000", "Accounts payable", "liability"),
    "equity": ("3000", "Opening equity", "equity"),
    "revenue": ("4000", "Revenue", "revenue"),
    "expense": ("5000", "Operating expense", "expense"),
}


class SeedMismatch(Exception):
    """The database already holds a different dataset."""


def _claim(session: Session, dataset: Dataset) -> None:
    fingerprint = hashlib.sha256(dataset.model_dump_json(exclude={"answer_key"}).encode()).hexdigest()
    found = session.scalar(select(models.AuditLog).where(models.AuditLog.action == "seed"))
    if found is None:
        session.add(models.AuditLog(actor=ACTOR, action="seed", payload={"sha256": fingerprint}))
        session.commit()
    elif found.payload["sha256"] != fingerprint:
        raise SeedMismatch("database was seeded with different data; reset it with `make reset`")


def seed(session: Session, dataset: Dataset, answer_key_path: Path) -> None:
    _claim(session, dataset)

    entity_ids = {}
    for record in dataset.entities:
        entity = session.scalar(select(models.Entity).where(models.Entity.name == record.name))
        if entity is None:
            entity = models.Entity(name=record.name, base_currency=record.base_currency)
            session.add(entity)
            session.commit()
        entity_ids[record.id] = entity.id

    accounts: dict[tuple[int, str, str], int] = {}

    def account(entity_id: int, role: str, currency: str) -> int:
        key = (entity_id, role, currency)
        if key not in accounts:
            code, name, kind = ACCOUNTS[role]
            code = f"{code}-{currency}"
            found = session.scalar(
                select(models.Account).where(models.Account.entity_id == entity_id, models.Account.code == code)
            )
            if found is None:
                found = models.Account(
                    entity_id=entity_id, code=code, name=f"{name} {currency}", type=kind, currency=currency
                )
                session.add(found)
                session.commit()
            accounts[key] = found.id
        return accounts[key]

    def post(entity_id, description, key, debit, credit, cents, currency):
        lines = [
            PostingIn(account_id=account(entity_id, role, currency), direction=direction,
                      amount_cents=cents, currency=currency)
            for role, direction in ((debit, "debit"), (credit, "credit"))
        ]
        post_entry(
            session,
            EntryIn(entity_id=entity_id, description=description, idempotency_key=key, postings=lines),
            ACTOR,
        )

    for record in dataset.entities:
        account(entity_ids[record.id], "investment", record.base_currency)  # where a cash sweep goes
        post(entity_ids[record.id], "Opening balance", f"seed:opening:{record.id}",
             "cash", "equity", OPENING_CENTS, record.base_currency)

    def insert_missing(model, records):
        """Never overwrites: what is already stored may have been changed on purpose."""
        key = model.__mapper__.primary_key[0]
        stored = set(session.scalars(select(key)))
        for record in records:
            if getattr(record, key.name) in stored:
                continue
            data = record.model_dump(exclude={"money"})
            if "entity_id" in data:
                data["entity_id"] = entity_ids[data["entity_id"]]
            if money := getattr(record, "money", None):
                data |= money.model_dump()
            session.add(model(**data))
        session.commit()  # parents before children: these models declare no relationships

    insert_missing(models.Vendor, dataset.vendors)
    insert_missing(models.PurchaseOrder, dataset.purchase_orders)
    insert_missing(models.Invoice, dataset.invoices)
    insert_missing(models.Document, dataset.documents)
    insert_missing(models.BankTransaction, dataset.bank_transactions)
    insert_missing(models.Payout, dataset.payouts)

    # Everything booking a bank line may need, in every currency the entity deals in.
    used = {(t.entity_id, t.currency) for t in dataset.bank_transactions}
    used |= {(i.entity_id, i.money.currency) for i in dataset.invoices}
    for entity, currency in sorted(used):
        for role in ("cash", "receivable", "intercompany", "fx", "payable", "expense"):
            account(entity_ids[entity], role, currency)

    for invoice in dataset.invoices:
        debit, credit = ("expense", "payable") if invoice.kind == "payable" else ("receivable", "revenue")
        post(entity_ids[invoice.entity_id], f"Invoice {invoice.number}", f"seed:invoice:{invoice.id}",
             debit, credit, invoice.money.amount_cents, invoice.money.currency)

    answer_key_path.parent.mkdir(parents=True, exist_ok=True)
    answer_key_path.write_text(dataset.answer_key.model_dump_json(indent=2))


if __name__ == "__main__":
    make = session_factory(DEFAULT_URL)
    with make() as session:
        seed(session, generate(), DEFAULT_KEY_PATH)
    ensure_approvers()
    print(f"Seeded. Answer key: {DEFAULT_KEY_PATH}")
    print(f"Approver tokens: {APPROVERS_PATH}")
