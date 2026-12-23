from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from core_ledger.ledger import (
    AlreadyReversed,
    EntryNotFound,
    IdempotencyConflict,
    InvalidEntry,
    account_balance,
    post_entry,
    reverse_entry,
)
from core_ledger.models import AuditLog, JournalEntry
from core_ledger.schemas import EntryIn


def entry(books, key="k1", cents=500, **overrides):
    data = {
        "entity_id": books["us"],
        "description": "sale",
        "idempotency_key": key,
        "postings": [
            {"account_id": books["cash"], "direction": "debit", "amount_cents": cents, "currency": "USD"},
            {"account_id": books["revenue"], "direction": "credit", "amount_cents": cents, "currency": "USD"},
        ],
    }
    return EntryIn(**(data | overrides))


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_same_key_same_body_returns_original_and_posts_once(session, books):
    first = post_entry(session, entry(books), "t")
    again = post_entry(session, entry(books), "t")
    assert again.id == first.id
    assert count(session, JournalEntry) == 1
    assert account_balance(session, books["cash"]) == 500


def test_concurrent_retries_post_once(make_session, books):
    def post(_):
        with make_session() as s:
            return post_entry(s, entry(books), "t").id

    with ThreadPoolExecutor(4) as pool:
        ids = set(pool.map(post, range(8)))
    assert len(ids) == 1


def test_same_key_different_body_raises_idempotency_conflict(session, books):
    post_entry(session, entry(books), "t")
    with pytest.raises(IdempotencyConflict):
        post_entry(session, entry(books, cents=501), "t")


def test_reversal_swaps_directions_and_nets_balances_to_zero(session, books):
    original = post_entry(session, entry(books), "t")
    reversal = reverse_entry(session, original.id, "r1", "t")
    assert reversal.reverses_id == original.id
    assert account_balance(session, books["cash"]) == 0
    assert account_balance(session, books["revenue"]) == 0


def test_reversal_retry_returns_same_reversal(session, books):
    original = post_entry(session, entry(books), "t")
    first = reverse_entry(session, original.id, "r1", "t")
    assert reverse_entry(session, original.id, "r1", "t").id == first.id


def test_second_reversal_raises_already_reversed(session, books):
    original = post_entry(session, entry(books), "t")
    reverse_entry(session, original.id, "r1", "t")
    with pytest.raises(AlreadyReversed):
        reverse_entry(session, original.id, "r2", "t")


def test_reversal_cannot_reuse_another_entrys_key(session, books):
    original = post_entry(session, entry(books), "t")
    with pytest.raises(IdempotencyConflict):
        reverse_entry(session, original.id, "k1", "t")


def test_reversing_missing_entry_raises(session, books):
    with pytest.raises(EntryNotFound):
        reverse_entry(session, 999, "r1", "t")


def test_each_post_writes_one_audit_row(session, books):
    original = post_entry(session, entry(books), "t")
    post_entry(session, entry(books), "t")
    reverse_entry(session, original.id, "r1", "t")
    assert count(session, AuditLog) == 2


@pytest.mark.parametrize("account", ["cash_eur", "other", None])
def test_wrong_account_raises_invalid_entry(session, books, account):
    bad = entry(books)
    postings = [p.model_dump() for p in bad.postings]
    postings[0]["account_id"] = books[account] if account else 999
    with pytest.raises(InvalidEntry):
        post_entry(session, entry(books, postings=postings), "t")
    assert count(session, JournalEntry) == 0


def test_unbalanced_entry_is_refused_by_the_schema(books):
    postings = [p.model_dump() for p in entry(books).postings]
    postings[0]["amount_cents"] = 499
    with pytest.raises(ValidationError):
        entry(books, postings=postings)
