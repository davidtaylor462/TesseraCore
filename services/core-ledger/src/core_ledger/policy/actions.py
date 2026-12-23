"""What an agent is allowed to ask for. Asking is all it can do."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from core_ledger.money import AmountCents, Currency
from core_ledger.schemas import PostingIn


def _text(max_length: int, min_length: int = 1):
    # No control characters: Postgres refuses NUL, and none of these fields needs any.
    return Annotated[
        str, StringConstraints(min_length=min_length, max_length=max_length, pattern=r"^[^\x00-\x1f\x7f]*$")
    ]


EntityId = Annotated[int, Field(strict=True, gt=0, lt=2**31)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PaymentAction(Strict):
    kind: Literal["payment"]
    entity_id: EntityId
    invoice_id: _text(40)
    amount_cents: AmountCents
    currency: Currency
    destination_account: _text(80) | None = None  # None: the account on record


class JournalAction(Strict):
    """Balance is deliberately not validated here: the policy engine records and rejects it."""

    kind: Literal["journal_entry"]
    entity_id: EntityId
    description: _text(500)
    postings: list[PostingIn] = Field(min_length=1, max_length=500)


Action = Annotated[PaymentAction | JournalAction, Field(discriminator="kind")]


class ProposalIn(Strict):
    proposer: _text(80)  # self-declared, never trusted
    idempotency_key: _text(200)
    action: Action
    rationale: _text(2000, 0) = ""
    evidence_ids: list[_text(40)] = Field(default_factory=list, max_length=50)
