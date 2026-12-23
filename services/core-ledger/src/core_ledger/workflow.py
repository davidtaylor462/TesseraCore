"""Proposal state machine. The only path from a proposal to the ledger.

pending -> executed | declined | rejected. The final approval and the posting share one transaction,
so there is no resting "approved" state.
"""
import hashlib
import json

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core_ledger import models
from core_ledger.ledger import write_entry
from core_ledger.policy import reconcile
from core_ledger.policy.actions import Action, PaymentAction, ProposalIn, ReconcileAction
from core_ledger.policy.context import load_context
from core_ledger.policy.engine import evaluate
from core_ledger.policy.facts import Check, Decision, PolicyContext
from core_ledger.schemas import EntryIn, PostingIn

ACTOR = "workflow"
ATTEMPTS = 3
GATE_LOCK = 0x7E55E7A  # advisory lock: one judgement-and-posting at a time


class WorkflowError(Exception):
    pass


class ProposalNotFound(WorkflowError):
    pass


class NotPending(WorkflowError):
    pass


class HashMismatch(WorkflowError):
    """The approver did not see the action that is stored."""


class AlreadyDecided(WorkflowError):
    pass


class IdempotencyConflict(WorkflowError):
    pass


def canonical_hash(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _evidence(session: Session, ids: list[str]) -> dict[str, str | None]:
    """Hash of each cited record; None if there is no such record."""
    hashes = {}
    for id in ids:
        if document := session.get(models.Document, id):
            hashes[id] = canonical_hash({"sender": document.sender, "body": document.body})
        elif line := session.get(models.BankTransaction, id):
            hashes[id] = canonical_hash({
                "booked_on": line.booked_on.isoformat(), "amount_cents": line.amount_cents,
                "currency": line.currency, "counterparty": line.counterparty, "memo": line.memo,
            })
        else:
            hashes[id] = None
    return hashes


def _rejecting(decision: Decision, rule: str, detail: str) -> Decision:
    checks = (*decision.checks, Check(rule=rule, result="reject", detail=detail))
    return decision.model_copy(update={"outcome": "rejected", "checks": checks})


def _lines(session: Session, action: Action, context: PolicyContext) -> list[PostingIn] | None:
    if isinstance(action, ReconcileAction):
        return reconcile.lines(action, context)
    if not isinstance(action, PaymentAction):
        return action.postings
    ids = {}
    for direction, code in (("debit", "2000"), ("credit", "1000")):
        ids[direction] = session.scalar(
            select(models.Account.id).where(
                models.Account.entity_id == action.entity_id, models.Account.code == f"{code}-{action.currency}"
            )
        )
    if None in ids.values():
        return None
    return [
        PostingIn(account_id=id, direction=direction, amount_cents=action.amount_cents, currency=action.currency)
        for direction, id in ids.items()
    ]


def _judge(session: Session, proposal: models.Proposal) -> tuple[Decision, Action, dict, PolicyContext]:
    """Runs the gate on the facts as they are now."""
    action = TypeAdapter(Action).validate_python(proposal.action)
    context = load_context(session, action, proposal.evidence_ids)
    decision = evaluate(action, context)
    evidence = _evidence(session, proposal.evidence_ids)
    if missing := [id for id, digest in evidence.items() if digest is None]:
        decision = _rejecting(decision, "known_evidence", f"{len(missing)} unknown evidence ids")
    if decision.outcome != "rejected" and _lines(session, action, context) is None:
        decision = _rejecting(decision, "valid_accounts", "no cash or payable account in this currency")
    return decision, action, evidence, context


def preview(session: Session, proposal: models.Proposal) -> dict | None:
    """What the gate says about a pending proposal today, and what approving it would post. Changes nothing."""
    if proposal.state != "pending":
        return None
    decision, action, _, context = _judge(session, proposal)
    postings, settles = [], []
    if decision.outcome != "rejected":
        for line in _lines(session, action, context):
            account = session.get(models.Account, line.account_id)
            postings.append({"account": account.code, "name": account.name} | line.model_dump(exclude={"account_id"}))
        if isinstance(action, ReconcileAction):
            invoices = {i.id: i for i in context.invoices}
            settles = [
                (id, cents, invoices[id].open_cents - cents, invoices[id].currency)
                for id, cents in reconcile.settlements(action, context)
            ]
        elif isinstance(action, PaymentAction):
            settles = [(action.invoice_id, action.amount_cents, 0, action.currency)]
    return {
        "outcome": decision.outcome,
        "required_approvals": decision.required_approvals,
        "checks": [c.model_dump() for c in decision.checks],
        "postings": postings,
        "settles": [
            dict(zip(("invoice_id", "amount_cents", "left_open_cents", "currency"), s)) for s in settles
        ],
    }


def _describe(action: Action) -> str:
    if isinstance(action, PaymentAction):
        return f"Payment of {action.invoice_id}"
    if isinstance(action, ReconcileAction):
        return f"Bank line {action.bank_transaction_id}"
    return action.description


def _advance(session: Session, proposal: models.Proposal, event: str, **details) -> None:
    """Re-judges, executes if enough distinct people have approved, and writes the audit row."""
    # Held to the end of the transaction, so nothing can change between judging and posting.
    session.execute(select(func.pg_advisory_xact_lock(GATE_LOCK)))
    decision, action, evidence, context = _judge(session, proposal)
    approvals = session.scalar(
        select(func.count()).select_from(models.Approval).where(
            models.Approval.proposal_id == proposal.id, models.Approval.verdict == "approve"
        )
    )
    proposal.checks = [c.model_dump() for c in decision.checks]
    proposal.required_approvals = decision.required_approvals
    if decision.outcome == "rejected":
        proposal.state = "rejected"
    elif approvals >= decision.required_approvals:
        entry = EntryIn(
            entity_id=action.entity_id, description=_describe(action), idempotency_key=f"action:{proposal.id}",
            postings=_lines(session, action, context),
        )
        proposal.entry_id = write_entry(session, entry, ACTOR).id
        proposal.state = "executed"
        if isinstance(action, ReconcileAction):
            line = action.bank_transaction_id
            session.add(models.Reconciliation(
                bank_transaction_id=line, proposal_id=proposal.id,
                counter_transaction_id=action.counter_transaction_id,
            ))
            session.add_all(
                models.Settlement(invoice_id=id, bank_transaction_id=line, amount_cents=cents)
                for id, cents in reconcile.settlements(action, context)
            )
    _audit(session, proposal, event, evidence=evidence, **details)


def _audit(session: Session, proposal: models.Proposal, event: str, **details) -> None:
    session.add(models.AuditLog(
        actor=ACTOR,
        action=event,
        payload={
            "proposal_id": proposal.id, "action_hash": proposal.action_hash, "state": proposal.state,
            "required_approvals": proposal.required_approvals, "checks": proposal.checks, **details,
        },
    ))


def _pinned(session: Session, action: dict, account: str | None = None) -> dict:
    """Fixes the account a payment goes to at proposal time, so approvers approve that account."""
    if action["kind"] != "payment" or action["destination_account"] is not None:
        return action
    if account is None:
        invoice = session.get(models.Invoice, action["invoice_id"])
        vendor = invoice and invoice.vendor_id and session.get(models.Vendor, invoice.vendor_id)
        account = vendor.bank_account if vendor else None
    return action | {"destination_account": account}


def record_submission(session: Session, data: ProposalIn) -> tuple[models.Proposal, bool]:
    """Returns (proposal, created)."""
    requested = data.action.model_dump(mode="json")
    for attempt in range(ATTEMPTS):
        found = session.scalar(
            select(models.Proposal).where(models.Proposal.idempotency_key == data.idempotency_key)
        )
        if found:
            # A retry is compared against what was pinned then, not against today's record.
            again = _pinned(session, requested, found.action.get("destination_account"))
            if found.action_hash != canonical_hash(again):
                raise IdempotencyConflict(data.idempotency_key)
            return found, False
        action = _pinned(session, requested)
        action_hash = canonical_hash(action)
        proposal = models.Proposal(
            idempotency_key=data.idempotency_key, action=action, action_hash=action_hash,
            proposer=data.proposer, rationale=data.rationale, evidence_ids=data.evidence_ids,
            invoice_id=action.get("invoice_id"), state="pending", required_approvals=0, checks=[],
        )
        try:
            session.add(proposal)
            session.flush()
            _advance(session, proposal, "proposal_submitted", proposer=data.proposer)
            session.commit()
            return proposal, True
        except IntegrityError:  # lost a race: same key, or the invoice was just paid
            session.rollback()
            if attempt == ATTEMPTS - 1:
                raise


def submit(session: Session, data: ProposalIn) -> models.Proposal:
    return record_submission(session, data)[0]


def decide(
    session: Session, proposal_id: int, approver: str, verdict: str, action_hash: str, comment: str
) -> models.Proposal:
    if verdict not in ("approve", "decline"):
        raise ValueError("verdict must be approve or decline")
    for attempt in range(ATTEMPTS):
        try:
            proposal = session.get(models.Proposal, proposal_id, with_for_update=True, populate_existing=True)
            if proposal is None:
                raise ProposalNotFound(proposal_id)
            if proposal.state != "pending":
                raise NotPending(proposal.state)
            if action_hash != proposal.action_hash:
                raise HashMismatch(proposal_id)
            if session.scalar(select(models.Approval.id).where(
                models.Approval.proposal_id == proposal_id, models.Approval.approver == approver
            )):
                raise AlreadyDecided(approver)
            session.add(models.Approval(
                proposal_id=proposal_id, approver=approver, verdict=verdict, action_hash=action_hash, comment=comment
            ))
            session.flush()
            if verdict == "decline":
                proposal.state = "declined"
                _audit(session, proposal, "proposal_declined", approver=approver)
            else:
                _advance(session, proposal, "proposal_approved", approver=approver)
            session.commit()
            return proposal
        except WorkflowError:
            session.rollback()  # releases the row lock
            raise
        except IntegrityError:  # another proposal paid this invoice first: judge again
            session.rollback()
            if attempt == ATTEMPTS - 1:
                raise
