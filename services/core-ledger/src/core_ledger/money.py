"""Money as whole minor units. All supported currencies have 2 decimal places."""
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

AmountCents = Annotated[int, Field(strict=True, gt=0, le=10**15)]
Currency = Literal["USD", "EUR", "GBP"]


class Money(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    amount_cents: AmountCents
    currency: Currency


def convert(money: Money, rate: Decimal, to: Currency) -> Money:
    if not isinstance(rate, Decimal):
        raise TypeError("rate must be a Decimal")
    cents = (money.amount_cents * rate).quantize(Decimal(1), rounding=ROUND_HALF_EVEN)
    return Money(amount_cents=int(cents), currency=to)
