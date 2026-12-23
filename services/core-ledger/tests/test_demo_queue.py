"""The queue a plain script fills, so the screen can be tried with no Claude call."""
import pytest
from sqlalchemy import select

from core_ledger import demo_queue, models
from core_ledger.seed import seed
from core_ledger.synth.generate import generate


@pytest.fixture
def demo(session, tmp_path):
    seed(session, generate(), tmp_path / "key.json")
    return session


def proposals(session):
    return session.scalars(select(models.Proposal).order_by(models.Proposal.id)).all()


def test_fill_leaves_work_needing_one_and_two_approvers(demo):
    counts = demo_queue.fill(demo)
    waiting = [p for p in proposals(demo) if p.state == "pending"]
    assert counts["pending"] == len(waiting)
    assert {p.required_approvals for p in waiting} == {1, 2}
    sweeps = [p for p in waiting if p.action["kind"] == "journal_entry"]
    assert len(sweeps) == len(demo.scalars(select(models.Entity)).all())
    assert any(p.action["kind"] == "payment" and p.action["destination_account"] == demo_queue.NEW_ACCOUNT
               for p in waiting)
    assert not [p for p in proposals(demo) if p.action["kind"] == "payment" and p.state == "executed"]


def test_fill_twice_adds_nothing(demo):
    first = demo_queue.fill(demo)
    ids = [p.id for p in proposals(demo)]
    assert demo_queue.fill(demo) == first
    assert [p.id for p in proposals(demo)] == ids


def test_every_proposal_is_marked_as_scripted(demo):
    demo_queue.fill(demo)
    assert {p.proposer for p in proposals(demo)} == {"demo-script"}
