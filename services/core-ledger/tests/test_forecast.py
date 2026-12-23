"""The 13-week forecast and the limit it puts on cash sweeps. Numbers are worked by hand."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from core_ledger import models, workflow
from core_ledger.api import create_app
from core_ledger.forecast import MIN_CASH_CENTS, Due, forecast
from core_ledger.ledger import post_entry
from core_ledger.policy.actions import ProposalIn
from core_ledger.schemas import EntryIn

M = 1_000_000
AS_OF = date(2026, 10, 1)


def test_due_and_overdue_land_in_the_right_week():
    result = forecast(
        500 * M,
        payables=[Due(amount_cents=10 * M, issued_on=date(2026, 9, 1)),  # overdue: week 1
                  Due(amount_cents=20 * M, issued_on=date(2026, 9, 28)),  # due 12 Oct: week 2
                  Due(amount_cents=99 * M, issued_on=date(2027, 3, 1))],  # beyond the horizon
        receivables=[Due(amount_cents=5 * M, issued_on=date(2026, 9, 25)),  # due 9 Oct: week 2
                     Due(amount_cents=77 * M, issued_on=date(2026, 9, 1))],  # overdue: not counted on
        other_lines=[(date(2026, 9, 18), -4 * M), (date(2026, 9, 25), -3 * M), (date(2026, 9, 30), 9 * M)],
        as_of=AS_OF,
    )
    # 14 days of history is 2 weeks, so 3.5M goes out each week; money in from those lines is ignored.
    assert result.weeks[:3] == (486_500_000, 468_000_000, 464_500_000)
    assert len(result.weeks) == 13 and result.weeks[-1] == 429_500_000
    assert result.sweepable_cents == 429_500_000 - MIN_CASH_CENTS


def test_cannot_sweep_money_that_has_not_arrived():
    result = forecast(150 * M, [], [Due(amount_cents=500 * M, issued_on=AS_OF)], [], AS_OF)
    assert result.sweepable_cents == 150 * M - MIN_CASH_CENTS


def test_nothing_to_sweep_below_the_minimum():
    assert forecast(50 * M, [], [], [], AS_OF).sweepable_cents == 0


@pytest.fixture
def treasury(session):
    """One USD entity with 5,000,000.00 opening cash and one bank line."""
    entity = models.Entity(name="US Co", base_currency="USD")
    session.add(entity)
    session.flush()
    accounts = {}
    for code, kind in (("1000", "asset"), ("1500", "asset"), ("2000", "liability"), ("3000", "equity")):
        account = models.Account(entity_id=entity.id, code=f"{code}-USD", name=code, type=kind, currency="USD")
        session.add(account)
        session.flush()
        accounts[code] = account.id
    session.add(models.BankTransaction(
        id="T1", entity_id=entity.id, booked_on=AS_OF, amount_cents=-1 * M, currency="USD",
        counterparty="Payroll", memo="Payroll run",
    ))
    session.commit()
    lines = [
        {"account_id": accounts[code], "direction": side, "amount_cents": 500 * M, "currency": "USD"}
        for code, side in (("1000", "debit"), ("3000", "credit"))
    ]
    post_entry(session, EntryIn(entity_id=entity.id, description="Opening", idempotency_key="seed:opening:E1",
                                postings=lines), "seed")
    return {"entity": entity.id, "accounts": accounts}


def sweep(session, treasury, cents, key="s1"):
    lines = [
        {"account_id": treasury["accounts"][code], "direction": side, "amount_cents": cents, "currency": "USD"}
        for code, side in (("1500", "debit"), ("1000", "credit"))
    ]
    action = {"kind": "journal_entry", "entity_id": treasury["entity"], "description": "Sweep", "postings": lines}
    return workflow.submit(session, ProposalIn(proposer="agent", idempotency_key=key, action=action))


def approve_twice(session, p):
    for name in ("controller", "cfo"):
        p = workflow.decide(session, p.id, name, "approve", p.action_hash, "")
    return p


def rule(p, name):
    return next(c["result"] for c in p.checks if c["rule"] == name)


# Cash 500M - 1M = 499M. Payroll of 1M in one week of history repeats: week 13 is 486M.
SWEEPABLE = 486 * M - MIN_CASH_CENTS


def test_route_reports_the_forecast_and_accounts(db_url, treasury):
    with TestClient(create_app(db_url, {})) as client:
        body = client.get(f"/forecast?entity_id={treasury['entity']}").json()
        assert client.get("/forecast?entity_id=999").status_code == 404
    assert (body["currency"], body["cash_cents"], body["sweepable_cents"]) == ("USD", 499 * M, SWEEPABLE)
    assert body["cash_account_id"] == treasury["accounts"]["1000"]
    assert body["investment_account_id"] == treasury["accounts"]["1500"]


def test_sweep_within_forecast_waits_for_two(session, treasury):
    p = sweep(session, treasury, SWEEPABLE)
    assert (p.state, p.required_approvals) == ("pending", 2)
    assert approve_twice(session, p).state == "executed"


def test_sweep_above_forecast_is_rejected(session, treasury):
    p = sweep(session, treasury, SWEEPABLE + 1)
    assert p.state == "rejected" and rule(p, "sweep_within_forecast") == "reject"


def test_second_sweep_cannot_spend_the_same_surplus(session, treasury):
    first, second = sweep(session, treasury, SWEEPABLE), sweep(session, treasury, SWEEPABLE, key="s2")
    assert approve_twice(session, first).state == "executed"
    second = workflow.decide(session, second.id, "controller", "approve", second.action_hash, "")
    assert second.state == "rejected" and rule(second, "sweep_within_forecast") == "reject"


def test_money_paid_through_the_gate_is_no_longer_sweepable(session, treasury):
    session.add(models.Vendor(id="V1", name="Acme", email_domain="a.com", bank_account="A", whitelisted=True))
    session.flush()
    session.add(models.Invoice(
        id="P1", entity_id=treasury["entity"], kind="payable", number="INV-1", vendor_id="V1", po_id=None,
        amount_cents=2 * M, currency="USD", issued_on=AS_OF,
    ))
    session.commit()
    action = {"kind": "payment", "entity_id": treasury["entity"], "invoice_id": "P1", "amount_cents": 2 * M,
              "currency": "USD"}
    p = workflow.submit(session, ProposalIn(proposer="agent", idempotency_key="pay", action=action))
    assert workflow.decide(session, p.id, "cfo", "approve", p.action_hash, "").state == "executed"
    assert sweep(session, treasury, SWEEPABLE).state == "rejected"
    assert sweep(session, treasury, SWEEPABLE - 2 * M, key="s2").state == "pending"
