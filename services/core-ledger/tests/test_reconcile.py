"""Booking bank lines that have already happened. The agent names records; code builds the postings."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from core_ledger import ledger, models, workflow
from core_ledger.policy.actions import ProposalIn

CURRENCIES = ("USD", "EUR")
CODES = {"1000": "asset", "1100": "asset", "1300": "asset", "1900": "asset", "2000": "liability", "5000": "expense"}


@pytest.fixture
def bank(session):
    us = models.Entity(name="US Co", base_currency="USD")
    eu = models.Entity(name="EU Co", base_currency="EUR")
    session.add_all([us, eu])
    session.flush()
    accounts = {}
    for entity in (us, eu):
        for currency in CURRENCIES:
            for code, kind in CODES.items():
                account = models.Account(
                    entity_id=entity.id, code=f"{code}-{currency}", name=code, type=kind, currency=currency
                )
                session.add(account)
                session.flush()
                accounts[entity.id, f"{code}-{currency}"] = account.id
    session.add(models.Vendor(id="V1", name="Acme", email_domain="acme.com", bank_account="ACCT-1", whitelisted=True))
    session.flush()

    def invoice(id, kind, number, cents, currency="USD", entity=us):
        session.add(models.Invoice(
            id=id, entity_id=entity.id, kind=kind, number=number, vendor_id="V1" if kind == "payable" else None,
            po_id=None, amount_cents=cents, currency=currency, issued_on=date(2026, 9, 1),
        ))

    def line(id, cents, memo, counterparty="Acme", currency="USD", entity=us, on=date(2026, 9, 10)):
        session.add(models.BankTransaction(
            id=id, entity_id=entity.id, booked_on=on, amount_cents=cents, currency=currency,
            counterparty=counterparty, memo=memo,
        ))

    invoice("P1", "payable", "INV-1", 3_000_000)
    invoice("PX", "payable", "INV-2", 100_000, "EUR")
    invoice("R1", "receivable", "AR-1", 500_000)
    invoice("R2", "receivable", "AR-2", 30_000)
    invoice("R3", "receivable", "AR-3", 20_000)
    session.flush()
    line("T-PAY", -3_000_000, "Payment INV-1")
    line("T-PAY2", -3_000_000, "Payment INV-1")
    line("T-SHORT", -2_000_000, "Payment INV-1")
    line("T-OVER", -3_000_001, "Payment INV-1")
    line("T-NOREF", -3_000_000, "Payment")
    line("T-WHO", -3_000_000, "Payment INV-1", counterparty="Somebody")
    line("T-PART", 200_000, "Part payment AR-1", "Customer 1")
    line("T-REST", 300_000, "Rest of AR-1", "Customer 1")
    line("T-AGAIN", 1, "AR-1", "Customer 1")
    line("T-FX", -108_200, "FX settlement INV-2")  # 100,000 EUR at 1.08 is 108,000
    line("T-FX2", -110_000, "FX settlement INV-2")  # 1.9% out
    line("T-FX9", -120_000, "FX settlement INV-2")  # 11% out
    line("T-POUT", 47_000, "STRIPE PAYOUT", "Stripe")
    line("T-BADPOUT", 46_999, "STRIPE PAYOUT", "Stripe")
    line("T-IC-OUT", -900_000, "Intercompany IC-001", "E2")
    line("T-IC-IN", 900_000, "Intercompany IC-001", "E1", entity=eu, on=date(2026, 9, 11))
    line("T-IC-LATE", 900_000, "Intercompany IC-001", "E1", entity=eu, on=date(2026, 9, 20))
    session.flush()
    for id in ("T-POUT", "T-BADPOUT"):
        session.add(models.Payout(
            bank_transaction_id=id, invoice_ids=["R2", "R3"], fee_cents=1_000, chargeback_cents=[2_000]
        ))
    session.commit()
    return {"us": us.id, "eu": eu.id, "accounts": accounts}


def reconcile(session, bank, line, invoices=(), key=None, entity="us", counter=None):
    action = {
        "kind": "reconcile", "entity_id": bank[entity], "bank_transaction_id": line,
        "invoice_ids": list(invoices), "counter_transaction_id": counter,
    }
    return workflow.submit(session, ProposalIn(proposer="agent", idempotency_key=key or line, action=action))


def balance(session, bank, code, entity="us"):
    return ledger.account_balance(session, bank["accounts"][bank[entity], code])


def tripped(p):
    return {c["rule"]: c["result"] for c in p.checks if c["result"] != "pass"}


def test_vendor_payment_books_at_once_whatever_its_size(session, bank):
    p = reconcile(session, bank, "T-PAY", ["P1"])
    assert (p.state, p.required_approvals) == ("executed", 0)
    assert balance(session, bank, "2000-USD") == 3_000_000
    assert balance(session, bank, "1000-USD") == -3_000_000


def test_part_receipt_leaves_the_rest_open(session, bank):
    assert reconcile(session, bank, "T-PART", ["R1"]).state == "executed"
    assert balance(session, bank, "1000-USD") == 200_000 and balance(session, bank, "1100-USD") == -200_000
    assert reconcile(session, bank, "T-REST", ["R1"]).state == "executed"
    assert tripped(reconcile(session, bank, "T-AGAIN", ["R1"]))["invoices_valid"] == "reject"
    assert balance(session, bank, "1100-USD") == -500_000


def test_fx_settlement_books_both_currencies_through_clearing(session, bank):
    assert reconcile(session, bank, "T-FX", ["PX"]).state == "executed"
    assert (balance(session, bank, "2000-EUR"), balance(session, bank, "1900-EUR")) == (100_000, -100_000)
    assert (balance(session, bank, "1900-USD"), balance(session, bank, "1000-USD")) == (108_200, -108_200)


@pytest.mark.parametrize("line,state,result", [("T-FX2", "pending", "escalate"), ("T-FX9", "rejected", "reject")])
def test_fx_outside_tolerance(session, bank, line, state, result):
    p = reconcile(session, bank, line, ["PX"])
    assert p.state == state and tripped(p)["fx_within_tolerance"] == result


def test_payout_books_net_fees_and_gross(session, bank):
    assert reconcile(session, bank, "T-POUT").state == "executed"
    assert balance(session, bank, "1000-USD") == 47_000
    assert balance(session, bank, "5000-USD") == 3_000
    assert balance(session, bank, "1100-USD") == -50_000


def test_payout_that_does_not_add_up_is_rejected(session, bank):
    assert tripped(reconcile(session, bank, "T-BADPOUT"))["payout_ties"] == "reject"


def test_intercompany_books_each_side(session, bank):
    assert reconcile(session, bank, "T-IC-OUT", counter="T-IC-IN").state == "executed"
    assert reconcile(session, bank, "T-IC-IN", counter="T-IC-OUT", entity="eu").state == "executed"
    assert (balance(session, bank, "1300-USD"), balance(session, bank, "1000-USD")) == (900_000, -900_000)
    assert balance(session, bank, "1300-USD", "eu") == -900_000


@pytest.mark.parametrize("counter", ["T-IC-LATE", "T-PART", "NOPE", None])
def test_intercompany_needs_the_other_side(session, bank, counter):
    p = reconcile(session, bank, "T-IC-OUT", counter=counter)
    assert p.state == "rejected"


@pytest.mark.parametrize(
    "line,entity,invoices,rule",
    [
        ("NOPE", "us", ["P1"], "bank_line_exists"),
        ("T-PAY", "eu", ["P1"], "bank_line_exists"),
        ("T-PAY", "us", ["NOPE"], "invoices_valid"),
        ("T-PAY", "us", ["R1"], "invoices_valid"),  # money out cannot settle a receivable
        ("T-PAY", "us", [], "shape_valid"),
        ("T-PAY", "us", ["P1", "PX"], "shape_valid"),
        ("T-POUT", "us", ["R2"], "shape_valid"),
        ("T-OVER", "us", ["P1"], "amounts_tie"),
    ],
)
def test_rejections(session, bank, line, entity, invoices, rule):
    p = reconcile(session, bank, line, invoices, entity=entity)
    assert p.state == "rejected" and tripped(p)[rule] == "reject"


@pytest.mark.parametrize(
    "line,rule",
    [("T-SHORT", "amounts_tie"), ("T-NOREF", "reference_in_memo"), ("T-WHO", "counterparty_matches")],
)
def test_differences_need_one_person(session, bank, line, rule):
    p = reconcile(session, bank, line, ["P1"])
    assert (p.state, p.required_approvals, tripped(p)) == ("pending", 1, {rule: "escalate"})
    assert balance(session, bank, "1000-USD") == 0
    assert workflow.decide(session, p.id, "controller", "approve", p.action_hash, "").state == "executed"


def test_line_cannot_be_reconciled_twice(session, bank):
    reconcile(session, bank, "T-PART", ["R1"])
    p = reconcile(session, bank, "T-PART", ["R1"], key="again")
    assert tripped(p)["not_already_reconciled"] == "reject"


def test_second_bank_line_cannot_settle_same_invoice(session, bank):
    reconcile(session, bank, "T-PAY", ["P1"])
    assert tripped(reconcile(session, bank, "T-PAY2", ["P1"]))["invoices_valid"] == "reject"
    assert balance(session, bank, "2000-USD") == 3_000_000


@pytest.mark.parametrize("round", range(3))
def test_two_approvals_at_once_settle_once(make_session, bank, round):
    with make_session() as s:
        a, b = (reconcile(s, bank, line, ["P1"]) for line in ("T-NOREF", "T-WHO"))
        ids = [(p.id, p.action_hash) for p in (a, b)]
    barrier = Barrier(2)

    def approve(pair):
        with make_session() as s:
            barrier.wait()
            return workflow.decide(s, pair[0], "controller", "approve", pair[1], "").state

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(approve, ids)) == ["executed", "rejected"]
    with make_session() as s:
        assert s.scalar(select(func.count()).select_from(models.Settlement)) == 1


def payment(session, bank, key="pay"):
    action = {
        "kind": "payment", "entity_id": bank["us"], "invoice_id": "P1", "amount_cents": 3_000_000,
        "currency": "USD",
    }
    return workflow.submit(session, ProposalIn(proposer="agent", idempotency_key=key, action=action))


def test_paid_bill_cannot_be_reconciled_again_after_executed_payment(session, bank):
    # The bank memo must not already mark it paid, so the payment rules let it through.
    session.add(models.Invoice(
        id="P9", entity_id=bank["us"], kind="payable", number="INV-9", vendor_id="V1", po_id=None,
        amount_cents=50_000, currency="USD", issued_on=date(2026, 8, 1),
    ))
    session.add(models.BankTransaction(
        id="T-P9", entity_id=bank["us"], booked_on=date(2026, 9, 12), amount_cents=-50_000, currency="USD",
        counterparty="Acme", memo="ref INV-9 paid",
    ))
    session.commit()
    action = {"kind": "payment", "entity_id": bank["us"], "invoice_id": "P9", "amount_cents": 50_000, "currency": "USD"}
    p = workflow.submit(session, ProposalIn(proposer="agent", idempotency_key="p9", action=action))
    workflow.decide(session, p.id, "controller", "approve", p.action_hash, "")
    assert p.state == "executed"
    assert tripped(reconcile(session, bank, "T-P9", ["P9"]))["invoices_valid"] == "reject"


def test_a_reconciled_bill_cannot_be_paid_again_even_in_part(session, bank):
    p = reconcile(session, bank, "T-SHORT", ["P1"])
    workflow.decide(session, p.id, "controller", "approve", p.action_hash, "")
    assert tripped(payment(session, bank))["not_already_paid"] == "reject"


def test_app_role_cannot_change_settlements(session, bank):
    reconcile(session, bank, "T-PAY", ["P1"])
    for statement in ("DELETE FROM settlements", "UPDATE reconciliations SET proposal_id = 1"):
        with pytest.raises(DBAPIError, match="permission denied"):
            session.execute(text(statement))
        session.rollback()


def test_every_invoice_line_in_the_demo_books_cleanly(session, tmp_path):
    """The rules must fit the data the agents will see: a plain matcher books it all with no approval."""
    from collections import Counter

    from core_ledger.seed import seed
    from core_ledger.synth.generate import generate

    seed(session, generate(), tmp_path / "key.json")
    invoices = {i.number: i.id for i in session.scalars(select(models.Invoice))}
    payouts = set(session.scalars(select(models.Payout.bank_transaction_id)))
    lines = session.scalars(select(models.BankTransaction).order_by(models.BankTransaction.id)).all()
    other_side = {(t.memo, t.entity_id): t.id for t in lines if t.memo.startswith("Intercompany")}
    states, failures = Counter(), []
    for t in lines:
        action = {"kind": "reconcile", "entity_id": t.entity_id, "bank_transaction_id": t.id}
        number = next((n for n in invoices if t.memo.endswith(n)), None)
        if t.memo.startswith("Intercompany"):
            action["counter_transaction_id"] = next(
                id for (memo, entity), id in other_side.items() if memo == t.memo and entity != t.entity_id
            )
        elif number:
            action["invoice_ids"] = [invoices[number]]
        elif t.id not in payouts:
            continue  # fees, interest, payroll, card settlement: no invoice
        p = workflow.submit(session, ProposalIn(proposer="matcher", idempotency_key=t.id, action=action))
        states[p.state] += 1
        if p.state != "executed":
            failures.append((t.memo, tripped(p)))
    assert failures == []
    assert states["executed"] > 200
    from core_ledger.policy.context import cash_position

    for entity in session.scalars(select(models.Entity)):
        assert cash_position(session, entity.id).sweepable_cents > 0, entity.name


@pytest.mark.parametrize("record", ["T-PAY", "P1", "V1"])
def test_a_flag_holds_a_reconciliation_for_one_person(session, bank, record):
    session.add(models.Flag(record_id=record, kind="duplicate_invoice", raised_by="sentinel", note=""))
    session.commit()
    p = reconcile(session, bank, "T-PAY", ["P1"])
    assert (p.state, p.required_approvals, tripped(p)) == ("pending", 1, {"agent_flag": "escalate"})


def add_line(session, bank, id, cents, memo, entity="us", on=date(2026, 9, 10)):
    session.add(models.BankTransaction(
        id=id, entity_id=bank[entity], booked_on=on, amount_cents=cents, currency="USD",
        counterparty="E2", memo=memo,
    ))
    session.commit()


def test_an_intercompany_counter_line_is_used_once(session, bank):
    assert reconcile(session, bank, "T-IC-OUT", counter="T-IC-IN").state == "executed"
    add_line(session, bank, "T-IC-OUT2", -900_000, "Intercompany IC-001")
    again = reconcile(session, bank, "T-IC-OUT2", counter="T-IC-IN")
    assert again.state == "rejected"
    assert balance(session, bank, "1300-USD") == 900_000


def test_a_paired_line_can_only_be_booked_against_its_partner(session, bank):
    assert reconcile(session, bank, "T-IC-OUT", counter="T-IC-IN").state == "executed"
    add_line(session, bank, "T-IC-OUT2", -900_000, "Intercompany IC-001")
    assert reconcile(session, bank, "T-IC-IN", entity="eu", counter="T-IC-OUT2").state == "rejected"


def test_a_line_booked_as_something_else_is_no_counter(session, bank):
    session.add(models.Invoice(
        id="RE", entity_id=bank["eu"], kind="receivable", number="AR-9", vendor_id=None, po_id=None,
        amount_cents=900_000, currency="USD", issued_on=date(2026, 9, 1),
    ))
    add_line(session, bank, "T-EU-RCPT", 900_000, "AR-9", entity="eu")
    assert reconcile(session, bank, "T-EU-RCPT", ["RE"], entity="eu").state == "executed"
    assert reconcile(session, bank, "T-IC-OUT", counter="T-EU-RCPT").state == "rejected"


def test_two_lines_competing_for_one_counter_need_a_person(session, bank):
    add_line(session, bank, "T-IC-OUT2", -900_000, "Intercompany IC-001")
    first = reconcile(session, bank, "T-IC-OUT2", counter="T-IC-IN")
    assert (first.state, first.required_approvals) == ("pending", 1)
