from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from core_ledger import models, workflow
from core_ledger.policy.actions import ProposalIn

SMALL, MID, LARGE = 50_000, 500_000, 3_000_000


def proposal(world, invoice="INV-M", cents=MID, key="k1", evidence=(), **changes):
    action = {
        "kind": "payment", "entity_id": world["entity"], "invoice_id": invoice, "amount_cents": cents,
        "currency": "USD", "destination_account": "ACCT-1",
    } | changes
    return ProposalIn(proposer="agent", idempotency_key=key, action=action, rationale="due", evidence_ids=list(evidence))


def entries(session):
    return session.scalar(select(func.count()).select_from(models.JournalEntry))


def approve(session, p, who, verdict="approve", action_hash=None):
    return workflow.decide(session, p.id, who, verdict, action_hash or p.action_hash, "")


def test_small_clean_bill_executes_without_approval(session, world):
    p = workflow.submit(session, proposal(world, "INV-S", SMALL))
    assert p.state == "executed" and p.entry_id and entries(session) == 1


def test_one_approval_executes_a_mid_bill(session, world):
    p = workflow.submit(session, proposal(world))
    assert (p.state, p.required_approvals, entries(session)) == ("pending", 1, 0)
    assert approve(session, p, "controller").state == "executed"
    assert entries(session) == 1


def test_two_distinct_approvers_needed_and_one_approver_twice_raises_already_decided(session, world):
    p = workflow.submit(session, proposal(world, "INV-L", LARGE))
    assert approve(session, p, "controller").state == "pending"
    with pytest.raises(workflow.AlreadyDecided):
        approve(session, p, "controller")
    session.rollback()
    assert entries(session) == 0
    assert approve(session, p, "cfo").state == "executed"


def test_one_decline_ends_the_proposal(session, world):
    p = workflow.submit(session, proposal(world, "INV-L", LARGE))
    assert approve(session, p, "controller", "decline").state == "declined"
    with pytest.raises(workflow.NotPending):
        approve(session, p, "cfo")


def test_stale_action_hash_raises_hash_mismatch_and_records_nothing(session, world):
    p = workflow.submit(session, proposal(world))
    with pytest.raises(workflow.HashMismatch):
        approve(session, p, "controller", action_hash="0" * 64)
    session.rollback()
    assert session.scalar(select(func.count()).select_from(models.Approval)) == 0


def test_unknown_proposal(session, world):
    with pytest.raises(workflow.ProposalNotFound):
        workflow.decide(session, 999, "cfo", "approve", "0" * 64, "")


def test_same_key_same_action_returns_original_else_idempotency_conflict(session, world):
    first = workflow.submit(session, proposal(world))
    assert workflow.submit(session, proposal(world)).id == first.id
    with pytest.raises(workflow.IdempotencyConflict):
        workflow.submit(session, proposal(world, destination_account="ACCT-2"))


def test_second_proposal_for_a_paid_invoice_is_rejected(session, world):
    workflow.submit(session, proposal(world, "INV-S", SMALL))
    assert workflow.submit(session, proposal(world, "INV-S", SMALL, key="k2")).state == "rejected"
    assert entries(session) == 1


@pytest.mark.parametrize("round", range(3))
def test_concurrent_approvals_of_two_proposals_for_one_invoice_post_once(make_session, world, round):
    with make_session() as s:
        ids = [(p.id, p.action_hash) for p in (workflow.submit(s, proposal(world, key=k)) for k in ("a", "b"))]
    barrier = Barrier(2)

    def run(item):
        with make_session() as s:
            barrier.wait()
            return workflow.decide(s, item[0], "controller", "approve", item[1], "").state

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, ids)) == ["executed", "rejected"]
    with make_session() as s:
        assert entries(s) == 1


def test_bill_paid_between_proposal_and_approval_is_rejected_at_execution(session, world):
    p = workflow.submit(session, proposal(world))
    session.add(models.BankTransaction(
        id="T1", entity_id=world["entity"], booked_on=date(2026, 4, 9), amount_cents=-MID, currency="USD",
        counterparty="Acme", memo="Payment A-22",
    ))
    session.commit()
    assert approve(session, p, "controller").state == "rejected"
    assert entries(session) == 0


def test_rejected_and_pending_proposals_post_nothing(session, world):
    assert workflow.submit(session, proposal(world, cents=MID + 1)).state == "rejected"
    assert workflow.submit(session, proposal(world, "NOPE", MID, key="k2")).state == "rejected"
    assert workflow.submit(session, proposal(world, key="k3")).state == "pending"
    assert entries(session) == 0


def test_unknown_evidence_rejects_and_known_evidence_is_hashed(session, world):
    assert workflow.submit(session, proposal(world, evidence=["DOC9"])).state == "rejected"
    workflow.submit(session, proposal(world, key="k2", evidence=["DOC1"]))
    rows = session.scalars(select(models.AuditLog).order_by(models.AuditLog.id)).all()
    assert len(rows[-1].payload["evidence"]["DOC1"]) == 64


def test_manual_journal_posts_after_approval(session, world):
    accounts = session.scalars(select(models.Account.id).order_by(models.Account.id)).all()
    lines = [
        {"account_id": a, "direction": d, "amount_cents": 100, "currency": "USD"}
        for a, d in zip(accounts, ("debit", "credit"))
    ]
    p = workflow.submit(session, ProposalIn(
        proposer="agent", idempotency_key="j1",
        action={"kind": "journal_entry", "entity_id": world["entity"], "description": "adjust", "postings": lines},
    ))
    assert approve(session, p, "controller").state == "executed"
    assert entries(session) == 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE proposals SET action = '{}'",
        "UPDATE proposals SET action_hash = 'x'",
        "DELETE FROM proposals",
        "DELETE FROM approvals",
        "UPDATE approvals SET approver = 'x'",
    ],
)
def test_app_role_cannot_change_a_stored_action_or_delete_an_approval(session, world, statement):
    p = workflow.submit(session, proposal(world, "INV-L", LARGE))
    approve(session, p, "controller")
    with pytest.raises(DBAPIError, match="permission denied"):
        session.execute(text(statement))


def test_paying_one_half_of_a_split_does_not_cheapen_the_other(session, world):
    from datetime import date

    for id, cents in (("INV-A", 1_300_000), ("INV-B", 1_250_000)):
        session.add(models.Invoice(
            id=id, entity_id=world["entity"], kind="payable", number=id, vendor_id="V1", po_id=None,
            amount_cents=cents, currency="USD", issued_on=date(2026, 12, 1 if id == "INV-A" else 2),
        ))
    session.commit()
    first = workflow.submit(session, proposal(world, "INV-A", 1_300_000, key="a"))
    second = workflow.submit(session, proposal(world, "INV-B", 1_250_000, key="b"))
    approve(session, first, "controller")
    assert approve(session, first, "cfo").state == "executed"
    assert approve(session, second, "controller").state == "pending"


def test_the_account_on_record_is_pinned_when_proposed(session, owner_session, world):
    p = workflow.submit(session, proposal(world, destination_account=None))
    assert p.action["destination_account"] == "ACCT-1"
    owner_session.execute(text("UPDATE vendors SET bank_account = 'ACCT-2' WHERE id = 'V1'"))
    owner_session.commit()
    after = approve(session, p, "controller")
    assert (after.state, after.required_approvals) == ("pending", 2)
    # the same request retried is still the same proposal
    assert workflow.submit(session, proposal(world, destination_account=None)).id == p.id
