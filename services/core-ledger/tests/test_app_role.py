"""The role the app runs as must not be able to switch the ledger's protections off."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE postings DISABLE TRIGGER ALL",
        "SET session_replication_role = replica",
        "DROP TRIGGER postings_no_change ON postings",
        "UPDATE postings SET amount_cents = 1",
        "DELETE FROM journal_entries",
        "TRUNCATE audit_logs",
        "UPDATE accounts SET name = 'x'",
        "UPDATE entities SET base_currency = 'GBP'",
    ],
)
def test_app_role_cannot_weaken_or_change_the_ledger(session, books, statement):
    assert session.scalar(text("SELECT current_user")) == "tessera_app"
    with pytest.raises(DBAPIError, match="permission denied|must be owner"):
        session.execute(text(statement))


@pytest.mark.parametrize("table", ["vendors", "purchase_orders", "invoices", "documents", "bank_transactions", "payouts"])
def test_app_role_cannot_update_source_records(session, table):
    with pytest.raises(DBAPIError, match="permission denied"):
        session.execute(text(f"UPDATE {table} SET {'fee_cents = 0' if table == 'payouts' else 'id = id'}"))
