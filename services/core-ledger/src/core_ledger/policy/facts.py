"""What the rules are given and what they return."""
from datetime import date
from decimal import Decimal
from typing import Literal

from core_ledger.policy.actions import Strict

USD_RATES = {"USD": Decimal("1"), "EUR": Decimal("1.08"), "GBP": Decimal("1.27")}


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


class BankLine(Strict):
    """A line from the bank feed. Its memo and counterparty are untrusted: they can only escalate."""

    id: str
    entity_id: int
    booked_on: date
    amount_cents: int  # signed, positive is money in
    currency: str
    counterparty: str
    memo: str


class OpenInvoice(Strict):
    id: str
    entity_id: int
    kind: str
    number: str
    currency: str
    amount_cents: int
    open_cents: int
    vendor_name: str | None
    paid_by_proposal: bool


class PayoutFacts(Strict):
    invoice_ids: list[str]
    fee_cents: int
    chargeback_cents: list[int]


class SweepLimit(Strict):
    currency: str
    sweepable_cents: int


class PolicyContext(Strict):
    bills: list[Bill]
    vendors: list[VendorFacts]
    accounts: dict[int, tuple[int, str, str]]  # account id -> (entity id, currency, code)
    line: BankLine | None = None
    counter: BankLine | None = None
    line_reconciled: bool = False
    counter_taken: bool = False  # booked as something else, or one of the two is paired elsewhere
    counter_rivals: bool = False  # another unbooked line could claim the same counter
    invoices: list[OpenInvoice] = []
    payout: PayoutFacts | None = None
    flags: list[int] = []  # ids of agent flags that touch this action
    sweep: SweepLimit | None = None


class Check(Strict):
    rule: str
    result: Literal["pass", "escalate", "reject"]
    approvals: Literal[0, 1, 2] = 0
    detail: str = ""


class Decision(Strict):
    outcome: Literal["rejected", "pending", "approved"]
    required_approvals: int
    checks: tuple[Check, ...]


def escalate(rule: str, approvals: int, tripped: bool, detail: str = "") -> Check:
    if not tripped or not approvals:
        return Check(rule=rule, result="pass", detail=detail)
    return Check(rule=rule, result="escalate", approvals=approvals, detail=detail)


def reject(rule: str, tripped: bool, detail: str = "") -> Check:
    return Check(rule=rule, result="reject" if tripped else "pass", detail=detail)
