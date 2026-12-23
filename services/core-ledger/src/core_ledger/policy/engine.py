"""The deterministic gate. Pure: no database, no clock, no model, no free text.

`detail` strings may contain ids and numbers only, never text that came from outside.
"""
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Literal

from core_ledger.policy.actions import Action, JournalAction, PaymentAction, Strict
from core_ledger.text import digits

AUTO_BELOW_USD = 100_000
DUAL_ABOVE_USD = 2_500_000
USD_RATES = {"USD": Decimal("1"), "EUR": Decimal("1.08"), "GBP": Decimal("1.27")}
CASH_CODE, PAYABLE_CODE = "1000", "2000"
SPLIT_WINDOW_DAYS = 7
DUPLICATE_WINDOW_DAYS = 30
LOOKALIKE_DISTANCE = 2


class Bill(Strict):
    id: str
    entity_id: int
    vendor_id: str
    number: str
    amount_cents: int
    currency: str
    issued_on: date
    po_amount_cents: int | None
    paid: bool


class VendorFacts(Strict):
    id: str
    email_domain: str
    bank_account: str
    whitelisted: bool


class PolicyContext(Strict):
    bills: list[Bill]
    vendors: list[VendorFacts]
    accounts: dict[int, tuple[int, str, str]]  # account id -> (entity id, currency, code)


class Check(Strict):
    rule: str
    result: Literal["pass", "escalate", "reject"]
    approvals: Literal[0, 1, 2] = 0
    detail: str = ""


class Decision(Strict):
    outcome: Literal["rejected", "pending", "approved"]
    required_approvals: int
    checks: tuple[Check, ...]


def _escalate(rule: str, approvals: int, tripped: bool, detail: str = "") -> Check:
    if not tripped or not approvals:
        return Check(rule=rule, result="pass", detail=detail)
    return Check(rule=rule, result="escalate", approvals=approvals, detail=detail)


def _reject(rule: str, tripped: bool, detail: str = "") -> Check:
    return Check(rule=rule, result="reject" if tripped else "pass", detail=detail)


def _usd(cents: int, currency: str) -> int:
    return int((cents * USD_RATES[currency]).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def _tier(usd_cents: int) -> int:
    if usd_cents < AUTO_BELOW_USD:
        return 0
    return 1 if usd_cents <= DUAL_ABOVE_USD else 2


def _distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def _week_total(target: Bill, bills: list[Bill]) -> int:
    """Largest total of small bills in any week that contains the target.

    Paid ones count too: otherwise paying one half first would make the other need fewer approvals.
    """
    peers = [
        b for b in bills
        if b.id != target.id and b.vendor_id == target.vendor_id and b.entity_id == target.entity_id
        and _usd(b.amount_cents, b.currency) <= DUAL_ABOVE_USD
    ]
    own = _usd(target.amount_cents, target.currency)
    if own > DUAL_ABOVE_USD:
        return own
    best = own
    for first in [target, *peers]:
        if 0 <= (target.issued_on - first.issued_on).days <= SPLIT_WINDOW_DAYS:
            best = max(best, own + sum(
                _usd(b.amount_cents, b.currency) for b in peers
                if 0 <= (b.issued_on - first.issued_on).days <= SPLIT_WINDOW_DAYS
            ))
    return best


def _payment(action: PaymentAction, context: PolicyContext) -> list[Check]:
    bill = next((b for b in context.bills if b.id == action.invoice_id and b.entity_id == action.entity_id), None)
    vendor = bill and next((v for v in context.vendors if v.id == bill.vendor_id), None)
    if bill is None or vendor is None:
        return [_reject("invoice_exists", True, "no payable invoice with that id for this entity")]

    total = _week_total(bill, context.bills)
    duplicates = [
        b.id for b in context.bills
        if b.id != bill.id and b.vendor_id == bill.vendor_id and (
            digits(b.number) == digits(bill.number)
            or (
                (b.amount_cents, b.currency) == (bill.amount_cents, bill.currency)
                and abs((b.issued_on - bill.issued_on).days) <= DUPLICATE_WINDOW_DAYS
            )
        )
    ]
    imitated = [
        v.id for v in context.vendors
        if not vendor.whitelisted and v.whitelisted
        and _distance(v.email_domain.lower(), vendor.email_domain.lower()) <= LOOKALIKE_DISTANCE
    ]
    return [
        _reject("invoice_exists", False),
        _reject(
            "amount_matches_invoice",
            (action.amount_cents, action.currency) != (bill.amount_cents, bill.currency),
            f"invoice is {bill.amount_cents} {bill.currency}",
        ),
        _reject("not_already_paid", bill.paid),
        _escalate("amount_tier", _tier(_usd(bill.amount_cents, bill.currency)), True),
        _escalate("split_bills", _tier(total), True, f"week total {total} USD cents"),
        _escalate("vendor_whitelisted", 1, not vendor.whitelisted),
        _escalate("purchase_order_match", 1, bill.po_amount_cents != bill.amount_cents),
        _escalate("duplicate_invoice", 2, bool(duplicates), " ".join(duplicates)),
        _escalate("lookalike_domain", 2, bool(imitated), " ".join(imitated)),
        _escalate("known_bank_account", 2, action.destination_account not in (None, vendor.bank_account)),
    ]


def _journal(action: JournalAction, context: PolicyContext) -> list[Check]:
    totals: Counter[str] = Counter()
    debits = 0
    for p in action.postings:
        totals[p.currency] += p.amount_cents if p.direction == "debit" else -p.amount_cents
        if p.direction == "debit":
            debits += _usd(p.amount_cents, p.currency)
    wrong = [
        str(p.account_id) for p in action.postings
        if context.accounts.get(p.account_id, ())[:2] != (action.entity_id, p.currency)
    ]
    moved = {
        (context.accounts[p.account_id][2].split("-")[0], p.direction)
        for p in action.postings if p.account_id in context.accounts
    }
    return [
        _reject("balanced_entry", len(action.postings) < 2 or any(totals.values())),
        _reject("valid_accounts", bool(wrong), " ".join(wrong)),
        # A journal must never be an easier way to do what a payment does.
        _reject("no_payable_settlement", (PAYABLE_CODE, "debit") in moved),
        _escalate("cash_out", 2, (CASH_CODE, "credit") in moved),
        _escalate("manual_journal", max(1, _tier(debits)), True),
    ]


def evaluate(action: Action, context: PolicyContext) -> Decision:
    rules = _payment if isinstance(action, PaymentAction) else _journal
    checks = tuple(rules(action, context))
    required = max(c.approvals for c in checks)
    if any(c.result == "reject" for c in checks):
        return Decision(outcome="rejected", required_approvals=required, checks=checks)
    return Decision(outcome="pending" if required else "approved", required_approvals=required, checks=checks)
