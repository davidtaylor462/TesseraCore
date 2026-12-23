import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from core_ledger.models import AuditLog, JournalEntry, Posting


@pytest.fixture
def db_url(owner_url):
    """Connect as the owner, so the triggers are what is tested, not the app role's permissions."""
    return owner_url


def insert_entry(session, books, lines, posting_count=None):
    """Writes rows directly, bypassing the service. lines: (account, direction, cents, currency)."""
    entry = JournalEntry(
        entity_id=books["us"],
        description="test",
        posting_count=len(lines) if posting_count is None else posting_count,
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(entry)
    session.flush()
    for account, direction, cents, currency in lines:
        session.add(
            Posting(
                entry_id=entry.id,
                account_id=books[account],
                direction=direction,
                amount_cents=cents,
                currency=currency,
            )
        )
    session.flush()
    return entry


def balanced(cents=100):
    return [("cash", "debit", cents, "USD"), ("revenue", "credit", cents, "USD")]


@pytest.mark.parametrize(
    "lines",
    [
        [("cash", "debit", 100, "USD"), ("revenue", "credit", 99, "USD")],
        [("cash", "debit", 100, "USD"), ("cash_eur", "credit", 100, "EUR")],
        [("cash", "debit", 100, "USD")],
        [],
    ],
    ids=["unbalanced", "not-per-currency", "single", "zero"],
)
def test_bad_entry_rejected(session, books, lines):
    with pytest.raises(DBAPIError):
        insert_entry(session, books, lines)
        session.commit()


def test_balanced_entry_commits(session, books):
    insert_entry(session, books, balanced())
    session.commit()
    assert session.scalar(select(func.count()).select_from(Posting)) == 2


def test_appending_balanced_pair_to_old_entry_rejected(session, books):
    entry = insert_entry(session, books, balanced())
    session.commit()
    with pytest.raises(DBAPIError):
        for account, direction, cents, currency in balanced():
            session.add(
                Posting(entry_id=entry.id, account_id=books[account], direction=direction,
                        amount_cents=cents, currency=currency)
            )
        session.commit()


@pytest.mark.parametrize(
    "statement",
    [
        f"{verb}"
        for table, column in [("journal_entries", "description"), ("postings", "currency"), ("audit_logs", "actor")]
        for verb in (
            f"UPDATE {table} SET {column} = {column}",
            f"DELETE FROM {table}",
            f"TRUNCATE {table} CASCADE",
        )
    ],
)
def test_update_delete_truncate_rejected(session, books, statement):
    insert_entry(session, books, balanced())
    session.add(AuditLog(actor="t", action="t", payload={}))
    session.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        session.execute(text(statement))


@pytest.mark.parametrize("amount", [0, -5])
def test_non_positive_posting_rejected(session, books, amount):
    with pytest.raises(DBAPIError):
        insert_entry(session, books, balanced(amount))
        session.commit()


def test_posting_currency_mismatch_rejected(session, books):
    with pytest.raises(DBAPIError, match="currency"):
        insert_entry(session, books, [("cash", "debit", 100, "EUR"), ("revenue", "credit", 100, "EUR")])


def test_posting_entity_mismatch_rejected(session, books):
    with pytest.raises(DBAPIError, match="entity"):
        insert_entry(session, books, [("other", "debit", 100, "USD"), ("revenue", "credit", 100, "USD")])


@pytest.mark.parametrize("column, value", [("currency", "EUR"), ("type", "liability"), ("entity_id", "2")])
def test_account_meaning_cannot_change(session, books, column, value):
    with pytest.raises(DBAPIError, match="append-only"):
        session.execute(text(f"UPDATE accounts SET {column} = '{value}' WHERE id = {books['cash']}"))
