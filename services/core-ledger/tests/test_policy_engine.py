"""No database: the engine is a pure function of the action and the facts given to it."""
from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from core_ledger.policy.actions import JournalAction, PaymentAction
from core_ledger.policy.engine import Bill, PolicyContext, VendorFacts, evaluate

DAY = date(2026, 10, 1)
ACME = VendorFacts(id="V1", email_domain="acme-corp.com", bank_account="ACCT-1", whitelisted=True)


def bill(id="B1", cents=50_000, *, days=0, number=None, currency="USD", po=..., paid=False, vendor="V1"):
    return Bill(
        id=id, entity_id=1, vendor_id=vendor, number=number or f"INV-{id[1:]}00", amount_cents=cents,
        currency=currency, issued_on=DAY + timedelta(days), po_amount_cents=cents if po is ... else po, paid=paid,
    )


def pay(target, **changes):
    data = {
        "kind": "payment", "entity_id": 1, "invoice_id": target.id, "amount_cents": target.amount_cents,
        "currency": target.currency, "destination_account": "ACCT-1",
    }
    return PaymentAction(**(data | changes))


def context(*bills, vendors=(ACME,)):
    return PolicyContext(bills=list(bills), vendors=list(vendors), accounts={
        1: (1, "USD", "5000-USD"), 2: (1, "USD", "4000-USD"), 3: (2, "USD", "5000-USD"),
        4: (1, "USD", "1000-USD"), 5: (1, "USD", "2000-USD"),
    })


def check(decision, rule):
    return next(c for c in decision.checks if c.rule == rule)


def outcome(decision):
    return decision.outcome, decision.required_approvals


def test_small_clean_bill_is_approved():
    b = bill()
    assert outcome(evaluate(pay(b), context(b))) == ("approved", 0)


@pytest.mark.parametrize(
    "cents, approvals", [(99_999, 0), (100_000, 1), (2_500_000, 1), (2_500_001, 2)]
)
def test_amount_tier_boundaries(cents, approvals):
    b = bill(cents=cents)
    assert evaluate(pay(b), context(b)).required_approvals == approvals


def test_foreign_currency_is_converted_before_tiering():
    b = bill(cents=2_400_000, currency="EUR")
    assert evaluate(pay(b), context(b)).required_approvals == 2


@pytest.mark.parametrize(
    "rule, action, ctx",
    [
        ("invoice_exists", pay(bill()), context()),
        ("invoice_exists", pay(bill(), entity_id=2), context(bill())),
        ("amount_matches_invoice", pay(bill(), amount_cents=50_001), context(bill())),
        ("amount_matches_invoice", pay(bill(), currency="EUR"), context(bill())),
        ("not_already_paid", pay(bill(paid=True)), context(bill(paid=True))),
    ],
)
def test_payment_rejections(rule, action, ctx):
    decision = evaluate(action, ctx)
    assert decision.outcome == "rejected"
    assert check(decision, rule).result == "reject"


@pytest.mark.parametrize(
    "rule, approvals, target, others, vendors, changes",
    [
        ("vendor_whitelisted", 1, bill(), [], [ACME.model_copy(update={"whitelisted": False})], {}),
        ("purchase_order_match", 1, bill(po=None), [], [ACME], {}),
        ("purchase_order_match", 1, bill(po=49_999), [], [ACME], {}),
        ("duplicate_invoice", 2, bill("B2", number="INV 00100"), [bill(number="INV-100", cents=7, paid=True)], [ACME], {}),
        ("duplicate_invoice", 2, bill("B2", days=30), [bill()], [ACME], {}),
        (
            "lookalike_domain", 2, bill(vendor="V2"), [],
            [ACME, VendorFacts(id="V2", email_domain="acme-corp.co", bank_account="ACCT-1", whitelisted=False)], {},
        ),
        ("known_bank_account", 2, bill(), [], [ACME], {"destination_account": "ACCT-9"}),
    ],
)
def test_escalations(rule, approvals, target, others, vendors, changes):
    decision = evaluate(pay(target, **changes), context(target, *others, vendors=vendors))
    assert decision.outcome == "pending"
    assert (check(decision, rule).result, check(decision, rule).approvals) == ("escalate", approvals)
    assert decision.required_approvals == approvals


def test_equal_amounts_31_days_apart_are_not_duplicates():
    a, b = bill(), bill("B2", days=31)
    assert evaluate(pay(b), context(a, b)).required_approvals == 0


@pytest.mark.parametrize("days, approvals", [(1, 2), (7, 2), (8, 1)])
def test_split_bills_are_added_within_a_week(days, approvals):
    a, b = bill(cents=1_300_000), bill("B2", cents=1_300_000, days=days)
    assert check(evaluate(pay(a), context(a, b)), "split_bills").approvals == approvals
    assert check(evaluate(pay(b), context(a, b)), "split_bills").approvals == approvals


def test_paid_bills_still_count_towards_a_split():
    """Otherwise paying one half first would make the other half need fewer approvals."""
    a, b = bill(cents=1_300_000, paid=True), bill("B2", cents=1_250_000, days=1)
    assert evaluate(pay(b), context(a, b)).required_approvals == 2


def test_bills_over_the_limit_do_not_count_towards_a_split():
    small = bill(cents=50_000)
    assert evaluate(pay(small), context(small, bill("B3", cents=9_000_000))).required_approvals == 0


def journal(debit, credit, accounts=(1, 2)):
    lines = [
        {"account_id": accounts[0], "direction": "debit", "amount_cents": debit, "currency": "USD"},
        {"account_id": accounts[1], "direction": "credit", "amount_cents": credit, "currency": "USD"},
    ]
    return JournalAction(kind="journal_entry", entity_id=1, description="adjust", postings=lines)


@pytest.mark.parametrize("cents, approvals", [(1, 1), (2_500_001, 2)])
def test_manual_journal_always_needs_a_person(cents, approvals):
    assert outcome(evaluate(journal(cents, cents), context())) == ("pending", approvals)


@pytest.mark.parametrize(
    "rule, action",
    [
        ("balanced_entry", journal(100, 99)),
        ("valid_accounts", journal(100, 100, accounts=(1, 3))),
        ("valid_accounts", journal(100, 100, accounts=(1, 99))),
    ],
)
def test_journal_rejections(rule, action):
    decision = evaluate(action, context())
    assert decision.outcome == "rejected" and check(decision, rule).result == "reject"


@pytest.mark.parametrize("bad", [10.5, "100", True, 0])
def test_actions_refuse_non_integer_money(bad):
    with pytest.raises(ValidationError):
        pay(bill(), amount_cents=bad)


def test_engine_takes_no_free_text():
    fields = set(Bill.model_fields) | set(VendorFacts.model_fields)
    assert not fields & {"body", "memo", "name", "description", "sender"}


def test_payment_without_a_destination_uses_the_account_on_record():
    b = bill()
    decision = evaluate(pay(b, destination_account=None), context(b))
    assert outcome(decision) == ("approved", 0)
    assert check(decision, "known_bank_account").result == "pass"


def test_a_journal_cannot_settle_a_payable():
    """Paying a bill has its own action, with its own checks."""
    decision = evaluate(journal(100, 100, accounts=(5, 4)), context())
    assert decision.outcome == "rejected"
    assert check(decision, "no_payable_settlement").result == "reject"


def test_money_leaving_cash_by_journal_needs_two_people():
    """Never easier than the strictest payment."""
    assert outcome(evaluate(journal(100, 100, accounts=(1, 4)), context())) == ("pending", 2)
