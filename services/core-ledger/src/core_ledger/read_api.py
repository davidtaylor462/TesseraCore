"""Read-only routes. Text that came from outside is returned as plain data; callers must treat it so."""
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core_ledger import ledger, models, workflow
from core_ledger.policy.actions import Action, JournalAction, PaymentAction, ReconcileAction
from core_ledger.policy.context import cash_position, executed_payments, gate_flags, paid_ids, settled_cents

EntityParam = Query(gt=0, lt=2**31)
ID = r"^[A-Za-z0-9-]{1,40}$"


def _row(record, *fields) -> dict:
    return {field: getattr(record, field) for field in fields}


ACTION = TypeAdapter(Action)


def _overview(session: Session) -> dict:
    """The screen only formats these. Every sum is made here."""
    B, R, A = models.BankTransaction, models.Reconciliation, models.Account
    entities = []
    for e in session.scalars(select(models.Entity).order_by(models.Entity.id)):
        position = cash_position(session, e.id)
        cash = session.scalars(select(A).where(A.entity_id == e.id, A.code.like("1000%")).order_by(A.code))
        unbooked = session.scalar(
            select(func.count()).select_from(B).where(B.entity_id == e.id, B.id.not_in(select(R.bank_transaction_id)))
        )
        entities.append(_row(e, "id", "name") | {
            "currency": e.base_currency,
            "bank_cash_cents": position and position.cash_cents,
            "sweepable_cents": position and position.sweepable_cents,
            "ledger_cash": [
                {"currency": a.currency, "balance_cents": ledger.account_balance(session, a.id)} for a in cash
            ],
            "unbooked_lines": unbooked,
        })
    P, F = models.Proposal, models.Flag
    return {
        "entities": entities,
        "pending": session.scalar(select(func.count()).select_from(P).where(P.state == "pending")),
        "flags": session.scalar(select(func.count()).select_from(F)),
    }


def _records(session: Session, model, ids) -> list:
    return session.scalars(select(model).where(model.id.in_(list(ids))).order_by(model.id)).all()


def _evidence(session: Session, proposal: models.Proposal) -> dict:
    """The records behind one proposal: what its action names, what was cited, and what the gate flagged."""
    action, cited = ACTION.validate_python(proposal.action), set(proposal.evidence_ids)
    line_ids, invoice_ids, account_ids = set(cited), set(cited), set()
    payout = forecast = None
    if isinstance(action, PaymentAction):
        invoice_ids.add(action.invoice_id)
    elif isinstance(action, ReconcileAction):
        line_ids |= {action.bank_transaction_id, action.counter_transaction_id} - {None}
        invoice_ids |= set(action.invoice_ids)
        if found := session.get(models.Payout, action.bank_transaction_id):
            payout = _row(found, "bank_transaction_id", "invoice_ids", "fee_cents", "chargeback_cents")
            invoice_ids |= set(found.invoice_ids)
    elif isinstance(action, JournalAction):
        account_ids = {p.account_id for p in action.postings}

    lines = _records(session, models.BankTransaction, line_ids)
    invoices = _records(session, models.Invoice, invoice_ids)
    accounts = _records(session, models.Account, account_ids)
    if any(a.code.startswith("1500-") for a in accounts):
        position = cash_position(session, action.entity_id)
        forecast = position and position.model_dump()

    flagged = gate_flags(session, action, proposal.evidence_ids)
    F, D = models.Flag, models.Document
    flags = session.scalars(select(F).where(F.id.in_(flagged))).all()
    documents = session.scalars(
        select(D).where(
            D.invoice_id.in_([i.id for i in invoices]) | D.id.in_(list(cited | {f.record_id for f in flags}))
        ).order_by(D.id)
    ).all()
    vendors = _records(session, models.Vendor, cited | {i.vendor_id for i in invoices if i.vendor_id})
    shown = {r.id for r in (*lines, *invoices, *documents, *vendors)}
    flags = session.scalars(select(F).where(F.id.in_(flagged) | F.record_id.in_(list(shown))).order_by(F.id))
    names = dict(session.execute(select(models.Entity.id, models.Entity.name)).all())
    return {
        "now": workflow.preview(session, proposal),
        "bank_lines": [
            _row(t, "id", "entity_id", "booked_on", "amount_cents", "currency", "counterparty", "memo")
            | {"entity": names.get(t.entity_id)}
            for t in lines
        ],
        "invoices": [
            _row(i, "id", "kind", "number", "vendor_id", "amount_cents", "currency", "issued_on") for i in invoices
        ],
        "vendors": [_vendor(v) for v in vendors],
        "documents": [_row(d, "id", "invoice_id", "sender", "body") for d in documents],
        "flags": [_row(f, "id", "record_id", "kind", "raised_by", "note") for f in flags],
        "payout": payout,
        "forecast": forecast,
        "accounts": [_row(a, "id", "code", "name") for a in accounts],
    }


def _vendor(v) -> dict:
    return _row(v, "id", "name", "email_domain", "whitelisted") | {"bank_account": "****" + v.bank_account[-4:]}


def router(get_session: Callable) -> APIRouter:
    routes = APIRouter()

    def of_entity(session: Session, model, entity_id: int):
        return session.scalars(select(model).where(model.entity_id == entity_id).order_by(model.id)).all()

    @routes.get("/entities")
    def entities(session=Depends(get_session)):
        rows = session.scalars(select(models.Entity).order_by(models.Entity.id))
        return [_row(e, "id", "name", "base_currency") for e in rows]

    @routes.get("/overview")
    def overview(session=Depends(get_session)):
        return _overview(session)

    @routes.get("/proposals/{proposal_id}/evidence")
    def evidence(proposal_id: int = Path(gt=0, lt=2**31), session=Depends(get_session)):
        found = session.get(models.Proposal, proposal_id)
        if found is None:
            raise HTTPException(404, "proposal not found")
        return _evidence(session, found)

    @routes.get("/accounts")
    def accounts(entity_id: int = EntityParam, session=Depends(get_session)):
        return [
            _row(a, "id", "code", "name", "type", "currency") | {"balance_cents": ledger.account_balance(session, a.id)}
            for a in of_entity(session, models.Account, entity_id)
        ]

    @routes.get("/invoices")
    def invoices(
        entity_id: int = EntityParam, open: bool = False, unreconciled: bool = False, session=Depends(get_session)
    ):
        """open=true: payables not yet paid. unreconciled=true: any invoice not yet fully booked against the bank."""
        rows = of_entity(session, models.Invoice, entity_id)
        if open:
            paid = paid_ids(session, rows)
            rows = [i for i in rows if i.kind == "payable" and i.id not in paid]
        if unreconciled:
            settled, paid = settled_cents(session), executed_payments(session)
            rows = [i for i in rows if i.id not in paid and settled.get(i.id, 0) < i.amount_cents]
        return [
            _row(i, "id", "kind", "number", "vendor_id", "po_id", "amount_cents", "currency", "issued_on")
            for i in rows
        ]

    @routes.get("/forecast")
    def cash_forecast(entity_id: int = EntityParam, session=Depends(get_session)):
        position = cash_position(session, entity_id)
        if position is None:
            raise HTTPException(404, "nothing to forecast for that entity")
        return {"entity_id": entity_id} | position.model_dump()

    @routes.get("/purchase-orders")
    def purchase_orders(entity_id: int = EntityParam, session=Depends(get_session)):
        rows = of_entity(session, models.PurchaseOrder, entity_id)
        return [_row(p, "id", "vendor_id", "amount_cents", "currency") for p in rows]

    @routes.get("/vendors")
    def vendors(session=Depends(get_session)):
        rows = session.scalars(select(models.Vendor).order_by(models.Vendor.id))
        return [_vendor(v) for v in rows]

    def document(d) -> dict:
        return _row(d, "id", "invoice_id", "sender", "body")

    @routes.get("/documents/{document_id}")
    def one_document(document_id: str = Path(pattern=ID), session=Depends(get_session)):
        found = session.get(models.Document, document_id)
        if found is None:
            raise HTTPException(404, "document not found")
        return document(found)

    @routes.get("/documents")
    def documents(invoice_id: str | None = Query(None, pattern=ID), session=Depends(get_session)):
        D = models.Document
        query = select(D).order_by(D.id)
        if invoice_id is not None:
            query = query.where(D.invoice_id == invoice_id)
        return [document(d) for d in session.scalars(query)]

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
        R = models.Reconciliation
        done = set(session.scalars(
            select(R.bank_transaction_id).where(R.bank_transaction_id.in_([t.id for t in rows]))
        ))
        items = [
            _row(t, "id", "booked_on", "amount_cents", "currency", "counterparty", "memo") | {"reconciled": t.id in done}
            for t in rows[:limit]
        ]
        return {"items": items, "next_after": items[-1]["id"] if len(rows) > limit else None}

    @routes.get("/payouts/{bank_transaction_id}")
    def payout(bank_transaction_id: str = Path(pattern=ID), session=Depends(get_session)):
        found = session.get(models.Payout, bank_transaction_id)
        if found is None:
            raise HTTPException(404, "no payout for that bank transaction")
        return _row(found, "bank_transaction_id", "invoice_ids", "fee_cents", "chargeback_cents")

    return routes
