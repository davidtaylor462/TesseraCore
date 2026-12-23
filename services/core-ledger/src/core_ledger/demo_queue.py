"""Fills the approval queue from plain code, so the control room can be tried without Claude.

Everything goes through the same gate an agent's proposals do. Safe to run again.
`python -m core_ledger.demo_queue`
"""
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from core_ledger import models, workflow
from core_ledger.db import DEFAULT_URL, session_factory
from core_ledger.policy.context import cash_position
from core_ledger.policy.engine import AUTO_BELOW_USD
from core_ledger.policy.facts import USD_RATES
from core_ledger.policy.actions import ProposalIn

PROPOSER = "demo-script"
NEW_ACCOUNT = "DEMO-NEW-ACCOUNT-9999"
WANTED = {1: 3, 2: 2}  # payments to leave waiting, by approvals needed


def _submit(session: Session, key: str, action: dict, rationale: str) -> models.Proposal:
    return workflow.submit(session, ProposalIn(
        proposer=PROPOSER, idempotency_key=f"demo:{key}", action=action, rationale=rationale
    ))


def _book_bank_lines(session: Session) -> None:
    """Exact matches only: a memo naming an invoice, a payout, or the same memo in another entity."""
    invoices = {i.number: i.id for i in session.scalars(select(models.Invoice))}
    payouts = set(session.scalars(select(models.Payout.bank_transaction_id)))
    lines = session.scalars(select(models.BankTransaction).order_by(models.BankTransaction.id)).all()
    intercompany = [t for t in lines if t.memo.startswith("Intercompany")]
    for t in lines:
        action = {"kind": "reconcile", "entity_id": t.entity_id, "bank_transaction_id": t.id}
        number = next((n for n in invoices if t.memo.endswith(n)), None)
        if t in intercompany:
            other = next((o for o in intercompany if o.memo == t.memo and o.entity_id != t.entity_id), None)
            if other is None:
                continue
            action["counter_transaction_id"] = other.id
        elif number:
            action["invoice_ids"] = [invoices[number]]
        elif t.id not in payouts:
            continue
        _submit(session, f"book:{t.id}", action, "The bank line matches by its memo.")


def _payments(session: Session) -> None:
    """A few open bills at each approval level, and one asking to pay a new account."""
    settled = set(session.scalars(select(models.Settlement.invoice_id)))
    bills = [
        i for i in session.scalars(
            select(models.Invoice).where(models.Invoice.kind == "payable").order_by(models.Invoice.id)
        )
        # Big enough that nothing is paid without a person.
        if i.id not in settled and i.amount_cents * USD_RATES[i.currency] >= AUTO_BELOW_USD
    ]

    def pay(bill, key: str, rationale: str, account: str | None = None) -> models.Proposal:
        action = {
            "kind": "payment", "entity_id": bill.entity_id, "invoice_id": bill.id,
            "amount_cents": bill.amount_cents, "currency": bill.currency, "destination_account": account,
        }
        return _submit(session, key, action, rationale)

    have, used = Counter(), 0
    for used, bill in enumerate(bills, 1):
        if all(have[n] >= wanted for n, wanted in WANTED.items()):
            break
        p = pay(bill, f"pay:{bill.id}", "Open bill.")
        if p.state != "rejected":
            have[p.required_approvals] += 1
    for bill in bills[used:]:
        p = pay(bill, f"new-account:{bill.id}", "Pays an account that is not on record.", NEW_ACCOUNT)
        if p.state != "rejected":
            break


def _sweeps(session: Session) -> None:
    for entity in session.scalars(select(models.Entity).order_by(models.Entity.id)).all():
        key = f"sweep:{entity.id}"
        # The surplus moves as things are approved, so a second sweep would not be the same request.
        if session.scalar(select(models.Proposal.id).where(models.Proposal.idempotency_key == f"demo:{key}")):
            continue
        position = cash_position(session, entity.id)
        if position is None or position.investment_account_id is None or position.sweepable_cents <= 0:
            continue
        postings = [
            {"account_id": account, "direction": direction, "amount_cents": position.sweepable_cents,
             "currency": position.currency}
            for account, direction in ((position.investment_account_id, "debit"), (position.cash_account_id, "credit"))
        ]
        action = {"kind": "journal_entry", "entity_id": entity.id, "description": "Cash sweep", "postings": postings}
        _submit(session, key, action, "Surplus over the 13-week forecast.")


def fill(session: Session) -> dict[str, int]:
    """Returns the number of scripted proposals in each state."""
    _book_bank_lines(session)
    _payments(session)
    _sweeps(session)
    mine = select(models.Proposal.state).where(models.Proposal.proposer == PROPOSER)
    return dict(Counter(session.scalars(mine)))


if __name__ == "__main__":
    with session_factory(DEFAULT_URL)() as session:
        print(f"Scripted proposals (not Claude): {fill(session)}")
