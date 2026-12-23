"""Read-only routes. Text that came from outside is returned as plain data; callers must treat it so."""
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from core_ledger import ledger, models
from core_ledger.policy.context import paid_ids

EntityParam = Query(gt=0, lt=2**31)
ID = r"^[A-Za-z0-9-]{1,40}$"


def _row(record, *fields) -> dict:
    return {field: getattr(record, field) for field in fields}


def router(get_session: Callable) -> APIRouter:
    routes = APIRouter()

    def of_entity(session: Session, model, entity_id: int):
        return session.scalars(select(model).where(model.entity_id == entity_id).order_by(model.id)).all()

    @routes.get("/entities")
    def entities(session=Depends(get_session)):
        rows = session.scalars(select(models.Entity).order_by(models.Entity.id))
        return [_row(e, "id", "name", "base_currency") for e in rows]

    @routes.get("/accounts")
    def accounts(entity_id: int = EntityParam, session=Depends(get_session)):
        return [
            _row(a, "id", "code", "name", "type", "currency") | {"balance_cents": ledger.account_balance(session, a.id)}
            for a in of_entity(session, models.Account, entity_id)
        ]

    @routes.get("/invoices")
    def invoices(entity_id: int = EntityParam, open: bool = False, session=Depends(get_session)):
        """open=true: payables not yet paid."""
        rows = of_entity(session, models.Invoice, entity_id)
        if open:
            paid = paid_ids(session, rows)
            rows = [i for i in rows if i.kind == "payable" and i.id not in paid]
        return [
            _row(i, "id", "kind", "number", "vendor_id", "po_id", "amount_cents", "currency", "issued_on")
            for i in rows
        ]

    @routes.get("/purchase-orders")
    def purchase_orders(entity_id: int = EntityParam, session=Depends(get_session)):
        rows = of_entity(session, models.PurchaseOrder, entity_id)
        return [_row(p, "id", "vendor_id", "amount_cents", "currency") for p in rows]

    @routes.get("/vendors")
    def vendors(session=Depends(get_session)):
        rows = session.scalars(select(models.Vendor).order_by(models.Vendor.id))
        return [
            _row(v, "id", "name", "email_domain", "whitelisted") | {"bank_account": "****" + v.bank_account[-4:]}
            for v in rows
        ]

    def document(d) -> dict:
        return _row(d, "id", "invoice_id", "sender", "body")

    @routes.get("/documents/{document_id}")
    def one_document(document_id: str = Path(pattern=ID), session=Depends(get_session)):
        found = session.get(models.Document, document_id)
        if found is None:
            raise HTTPException(404, "document not found")
        return document(found)

    @routes.get("/documents")
    def documents(invoice_id: str = Query(pattern=ID), session=Depends(get_session)):
        D = models.Document
        return [document(d) for d in session.scalars(select(D).where(D.invoice_id == invoice_id).order_by(D.id))]

    @routes.get("/bank-transactions")
    def bank_transactions(
        entity_id: int = EntityParam,
        after: str = Query("", pattern=r"^[A-Za-z0-9-]{0,40}$"),
        limit: int = Query(50, ge=1, le=100),
        session=Depends(get_session),
    ):
        B = models.BankTransaction
        rows = session.scalars(
            select(B).where(B.entity_id == entity_id, B.id > after).order_by(B.id).limit(limit + 1)
        ).all()
        items = [
            _row(t, "id", "booked_on", "amount_cents", "currency", "counterparty", "memo") for t in rows[:limit]
        ]
        return {"items": items, "next_after": items[-1]["id"] if len(rows) > limit else None}

    @routes.get("/payouts/{bank_transaction_id}")
    def payout(bank_transaction_id: str = Path(pattern=ID), session=Depends(get_session)):
        found = session.get(models.Payout, bank_transaction_id)
        if found is None:
            raise HTTPException(404, "no payout for that bank transaction")
        return _row(found, "bank_transaction_id", "invoice_ids", "fee_cents", "chargeback_cents")

    return routes
