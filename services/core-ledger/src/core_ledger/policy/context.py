"""Gathers the facts the engine needs. Reads no document text."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from core_ledger import models
from core_ledger.policy.actions import Action, PaymentAction
from core_ledger.policy.engine import Bill, PolicyContext, VendorFacts


def paid_ids(session: Session, invoices) -> set[str]:
    """Which of these have gone out already, by bank line or through the gate.

    A bank memo is untrusted, but here it can only block a payment, never allow one.
    """
    B = models.BankTransaction
    memos = session.execute(select(B.entity_id, B.memo).where(B.amount_cents < 0)).all()
    executed = set(session.scalars(select(models.Proposal.invoice_id).where(models.Proposal.state == "executed")))
    return {
        i.id for i in invoices
        if i.id in executed
        or any(entity == i.entity_id and memo.endswith(f" {i.number}") for entity, memo in memos)
    }


def _bills(session: Session, vendor_id: str) -> list[Bill]:
    """Every payable from one vendor, with whether it has already been paid."""
    invoices = session.scalars(
        select(models.Invoice).where(models.Invoice.vendor_id == vendor_id, models.Invoice.kind == "payable")
    ).all()
    po = dict(
        session.execute(
            select(models.PurchaseOrder.id, models.PurchaseOrder.amount_cents).where(
                models.PurchaseOrder.vendor_id == vendor_id
            )
        ).all()
    )
    paid = paid_ids(session, invoices)
    return [
        Bill(
            id=i.id, entity_id=i.entity_id, vendor_id=i.vendor_id, number=i.number, amount_cents=i.amount_cents,
            currency=i.currency, issued_on=i.issued_on, po_amount_cents=po.get(i.po_id),
            paid=i.id in paid,
        )
        for i in invoices
    ]


def load_context(session: Session, action: Action) -> PolicyContext:
    bills = []
    if isinstance(action, PaymentAction):
        invoice = session.get(models.Invoice, action.invoice_id)
        if invoice is not None and invoice.vendor_id is not None:
            bills = _bills(session, invoice.vendor_id)
    vendors = [
        VendorFacts(id=v.id, email_domain=v.email_domain, bank_account=v.bank_account, whitelisted=v.whitelisted)
        for v in session.scalars(select(models.Vendor))
    ]
    accounts = {a.id: (a.entity_id, a.currency, a.code) for a in session.scalars(select(models.Account))}
    return PolicyContext(bills=bills, vendors=vendors, accounts=accounts)
