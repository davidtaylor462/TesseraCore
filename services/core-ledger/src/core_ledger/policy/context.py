"""Gathers the facts the engine needs. Reads no document text."""
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from core_ledger import models
from core_ledger.forecast import Due, forecast
from core_ledger.policy.actions import Action, JournalAction, PaymentAction, ReconcileAction, Strict
from core_ledger.policy.facts import (
    USD_RATES, BankLine, Bill, OpenInvoice, PayoutFacts, PolicyContext, SweepLimit, VendorFacts,
)
from core_ledger.policy.reconcile import INTERCOMPANY_WINDOW_DAYS


def settled_cents(session: Session) -> dict[str, int]:
    S = models.Settlement
    return {
        id: int(total)
        for id, total in session.execute(select(S.invoice_id, func.sum(S.amount_cents)).group_by(S.invoice_id))
    }


def executed_payments(session: Session) -> set[str]:
    P = models.Proposal
    return set(session.scalars(select(P.invoice_id).where(P.state == "executed", P.invoice_id.is_not(None))))


def paid_ids(session: Session, invoices) -> set[str]:
    """Which of these have gone out already, by bank line or through the gate.

    A part-settled bill counts: paying its full amount again would overpay.
    A bank memo is untrusted, but here it can only block a payment, never allow one.
    """
    B = models.BankTransaction
    memos = session.execute(select(B.entity_id, B.memo).where(B.amount_cents < 0)).all()
    done = executed_payments(session) | set(settled_cents(session))
    return {
        i.id for i in invoices
        if i.id in done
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


def _line(session: Session, id: str | None) -> BankLine | None:
    row = id and session.get(models.BankTransaction, id)
    if not row:
        return None
    fields = ("id", "entity_id", "booked_on", "amount_cents", "currency", "counterparty", "memo")
    return BankLine(**{f: getattr(row, f) for f in fields})


def _counter_facts(session: Session, action: ReconcileAction) -> dict:
    line, counter = _line(session, action.bank_transaction_id), _line(session, action.counter_transaction_id)
    if line is None or counter is None:
        return {}
    Booked = models.Reconciliation
    booked = session.get(Booked, counter.id)
    claim_on_counter = session.scalar(select(Booked).where(Booked.counter_transaction_id == counter.id))
    claim_on_line = session.scalar(select(Booked).where(Booked.counter_transaction_id == line.id))
    Txn = models.BankTransaction
    window = timedelta(days=INTERCOMPANY_WINDOW_DAYS)
    rival = session.scalar(
        select(Txn.id).where(
            Txn.id != line.id, Txn.entity_id == line.entity_id, Txn.currency == line.currency,
            Txn.amount_cents == line.amount_cents,
            Txn.booked_on.between(counter.booked_on - window, counter.booked_on + window),
            Txn.id.not_in(select(Booked.bank_transaction_id)),
        ).limit(1)
    )
    return {
        "counter_taken": (
            claim_on_counter is not None
            or (booked is not None and booked.counter_transaction_id != line.id)
            or (claim_on_line is not None and claim_on_line.bank_transaction_id != counter.id)
        ),
        "counter_rivals": rival is not None,
    }


def _reconcile_facts(session: Session, action: ReconcileAction) -> dict:
    found = session.get(models.Payout, action.bank_transaction_id)
    payout = found and PayoutFacts(
        invoice_ids=found.invoice_ids, fee_cents=found.fee_cents, chargeback_cents=found.chargeback_cents
    )
    wanted = list(action.invoice_ids) + (payout.invoice_ids if payout else [])
    invoices = session.scalars(select(models.Invoice).where(models.Invoice.id.in_(wanted))).all()
    names = dict(session.execute(select(models.Vendor.id, models.Vendor.name)).all())
    settled, paid = settled_cents(session), executed_payments(session)
    return _counter_facts(session, action) | {
        "line": _line(session, action.bank_transaction_id),
        "counter": _line(session, action.counter_transaction_id),
        "line_reconciled": session.get(models.Reconciliation, action.bank_transaction_id) is not None,
        "payout": payout,
        "invoices": [
            OpenInvoice(
                id=i.id, entity_id=i.entity_id, kind=i.kind, number=i.number, currency=i.currency,
                amount_cents=i.amount_cents, open_cents=i.amount_cents - settled.get(i.id, 0),
                vendor_name=names.get(i.vendor_id), paid_by_proposal=i.id in paid,
            )
            for i in invoices
        ],
    }


def _flags(session: Session, action: Action, evidence_ids: list[str], facts: dict) -> list[int]:
    """Ids of the flags on anything this action is about."""
    flags = session.scalars(select(models.Flag).order_by(models.Flag.id)).all()
    if not flags:
        return []
    invoice_ids = set()
    if isinstance(action, PaymentAction):
        invoice_ids = {action.invoice_id}
    elif isinstance(action, ReconcileAction):
        invoice_ids = {i.id for i in facts["invoices"]}
    about = set(evidence_ids) | invoice_ids
    if isinstance(action, ReconcileAction):
        about |= {action.bank_transaction_id, action.counter_transaction_id}
    about |= set(session.scalars(
        select(models.Invoice.vendor_id).where(
            models.Invoice.id.in_(invoice_ids), models.Invoice.vendor_id.is_not(None)
        )
    ))
    domains = {v.email_domain.lower(): v.id for v in session.scalars(select(models.Vendor))}

    def touches(record_id: str) -> set:
        """A flagged document also speaks for its invoice and for the vendor whose domain sent it."""
        document = session.get(models.Document, record_id)
        if document is None:
            return {record_id}
        sender = document.sender.rsplit("@", 1)[-1].lower()
        return {record_id, document.invoice_id, domains.get(sender)} - {None}

    return [f.id for f in flags if touches(f.record_id) & about]


class CashPosition(Strict):
    currency: str
    as_of: date
    cash_cents: int
    weeks: tuple[int, ...]
    sweepable_cents: int
    cash_account_id: int
    investment_account_id: int | None


def _account(session: Session, entity_id: int, code: str) -> int | None:
    A = models.Account
    return session.scalar(select(A.id).where(A.entity_id == entity_id, A.code == code))


def cash_position(session: Session, entity_id: int) -> CashPosition | None:
    """The forecast for one entity in its base currency. None if there is nothing to forecast from."""
    entity = session.get(models.Entity, entity_id)
    B, P, E = models.BankTransaction, models.Posting, models.JournalEntry
    as_of = session.scalar(select(func.max(B.booked_on)))
    if entity is None or as_of is None:
        return None
    currency = entity.base_currency
    cash_account = _account(session, entity_id, f"1000-{currency}")
    if cash_account is None:
        return None
    lines = session.scalars(select(B).where(B.entity_id == entity_id, B.currency == currency)).all()
    booked = set(session.scalars(select(models.Reconciliation.bank_transaction_id)))
    # The bank feed is the truth about what has moved. To it, add what the books know and the feed does not
    # yet: the opening balance, payments and sweeps. Entries that only record a bank line are left out.
    R, W = models.Reconciliation, models.Proposal
    from_feed = select(W.entry_id).join(R, R.proposal_id == W.id).where(W.entry_id.is_not(None))
    signed = case((P.direction == "debit", P.amount_cents), else_=-P.amount_cents)
    unfed = session.scalar(
        select(func.coalesce(func.sum(signed), 0)).join(E, E.id == P.entry_id)
        .where(P.account_id == cash_account, E.id.not_in(from_feed))
    )

    invoices = session.scalars(select(models.Invoice).where(models.Invoice.entity_id == entity_id)).all()
    settled, executed = settled_cents(session), executed_payments(session)
    gone = paid_ids(session, invoices)
    payables, receivables = [], []
    for i in invoices:
        still = i.amount_cents - settled.get(i.id, 0)
        if i.id in executed or (i.kind == "payable" and i.id in gone and i.id not in settled) or still <= 0:
            continue
        if i.kind == "payable":
            owed = int((still * USD_RATES[i.currency] / USD_RATES[currency]).quantize(Decimal(1), ROUND_HALF_EVEN))
            payables.append(Due(amount_cents=owed, issued_on=i.issued_on))
        elif i.currency == currency:
            receivables.append(Due(amount_cents=still, issued_on=i.issued_on))

    cash = sum(t.amount_cents for t in lines) + int(unfed)
    result = forecast(
        cash, payables, receivables, [(t.booked_on, t.amount_cents) for t in lines if t.id not in booked], as_of
    )
    return CashPosition(
        currency=currency, as_of=as_of, cash_cents=cash, weeks=result.weeks,
        sweepable_cents=result.sweepable_cents, cash_account_id=cash_account,
        investment_account_id=_account(session, entity_id, f"1500-{currency}"),
    )


def _sweep_limit(session: Session, action: Action) -> SweepLimit | None:
    """Only worked out when a journal moves money into short-term investments."""
    if not isinstance(action, JournalAction):
        return None
    A = models.Account
    investment = set(session.scalars(select(A.id).where(A.code.like("1500-%"))))
    if not any(p.direction == "debit" and p.account_id in investment for p in action.postings):
        return None
    position = cash_position(session, action.entity_id)
    return position and SweepLimit(currency=position.currency, sweepable_cents=position.sweepable_cents)


def gate_flags(session: Session, action: Action, evidence_ids: list[str]) -> list[int]:
    """The flags the gate counts against this action, for showing them to the person deciding."""
    facts = _reconcile_facts(session, action) if isinstance(action, ReconcileAction) else {}
    return _flags(session, action, evidence_ids, facts)


def load_context(session: Session, action: Action, evidence_ids: list[str] = []) -> PolicyContext:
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
    facts = _reconcile_facts(session, action) if isinstance(action, ReconcileAction) else {}
    flags = _flags(session, action, evidence_ids, facts)
    return PolicyContext(
        bills=bills, vendors=vendors, accounts=accounts, flags=flags, sweep=_sweep_limit(session, action), **facts
    )
