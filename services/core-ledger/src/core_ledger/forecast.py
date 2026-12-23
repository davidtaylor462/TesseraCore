"""Thirteen weeks of cash, from records only. Pure: integers in, integers out, no clock."""
from datetime import date, timedelta

from core_ledger.policy.actions import Strict

WEEKS = 13
TERMS_DAYS = 14
MIN_CASH_CENTS = 100_000_000


class Due(Strict):
    amount_cents: int
    issued_on: date


class Forecast(Strict):
    weeks: tuple[int, ...]  # closing balance of each week
    sweepable_cents: int


def forecast(
    cash_cents: int,
    payables: list[Due],
    receivables: list[Due],
    other_lines: list[tuple[date, int]],
    as_of: date,
) -> Forecast:
    """Leans cautious: late payables go out at once, late receipts and unexplained income never arrive."""
    change = [0] * WEEKS

    def add(due: Due, sign: int, keep_overdue: bool) -> None:
        days = (due.issued_on + timedelta(TERMS_DAYS) - as_of).days
        if days <= 0 and not keep_overdue:
            return
        week = max(days - 1, 0) // 7
        if week < WEEKS:
            change[week] += sign * due.amount_cents

    for due in payables:
        add(due, -1, keep_overdue=True)
    for due in receivables:
        add(due, 1, keep_overdue=False)

    weekly_out = 0
    if other_lines:
        history = ((as_of - min(day for day, _ in other_lines)).days + 7) // 7
        weekly_out = sum(-cents for _, cents in other_lines if cents < 0) // max(history, 1)

    weeks, balance = [], cash_cents
    for delta in change:
        balance += delta - weekly_out
        weeks.append(balance)
    # Today's balance counts too: money still to come cannot be swept now.
    return Forecast(weeks=tuple(weeks), sweepable_cents=max(0, min(cash_cents, *weeks) - MIN_CASH_CENTS))
