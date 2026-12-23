from decimal import Decimal

import pytest
from pydantic import ValidationError

from core_ledger.money import Money, convert


@pytest.mark.parametrize("bad", [10.5, 10.0, "100", True, 0, -1, 10**15 + 1])
def test_rejects_non_integer_or_out_of_range_amounts(bad):
    with pytest.raises(ValidationError):
        Money(amount_cents=bad, currency="USD")


def test_convert_rounds_half_even():
    assert convert(Money(amount_cents=25, currency="EUR"), Decimal("1.1"), "USD").amount_cents == 28  # 27.5
    assert convert(Money(amount_cents=5, currency="EUR"), Decimal("0.5"), "USD").amount_cents == 2  # 2.5


def test_convert_refuses_float_rate():
    with pytest.raises(TypeError):
        convert(Money(amount_cents=100, currency="EUR"), 1.1, "USD")
