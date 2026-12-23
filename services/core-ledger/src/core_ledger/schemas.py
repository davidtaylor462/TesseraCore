from collections import Counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core_ledger.money import AmountCents, Currency

Key = Field(min_length=1, max_length=200)


class PostingIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    account_id: int = Field(strict=True, gt=0, lt=2**31)
    direction: Literal["debit", "credit"]
    amount_cents: AmountCents
    currency: Currency


class EntryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: int = Field(strict=True, gt=0, lt=2**31)
    description: str = Field(min_length=1, max_length=500)
    idempotency_key: str = Key
    postings: list[PostingIn] = Field(min_length=2, max_length=5000)

    @model_validator(mode="after")
    def balanced_per_currency(self):
        totals: Counter[str] = Counter()
        for p in self.postings:
            totals[p.currency] += p.amount_cents if p.direction == "debit" else -p.amount_cents
        if any(totals.values()):
            raise ValueError("debits and credits must be equal in each currency")
        return self


class ReverseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Key
