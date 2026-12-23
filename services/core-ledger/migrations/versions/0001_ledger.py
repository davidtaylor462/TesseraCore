"""Ledger tables, append-only and balance triggers.

A database superuser can still disable triggers; acceptable for a local demo.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None

APPEND_ONLY = ("journal_entries", "postings", "audit_logs")


def upgrade() -> None:
    op.create_table(
        "entities",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String, nullable=False, unique=True),
        sa.Column("base_currency", sa.String(3), nullable=False),
    )
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("entity_id", sa.Integer, sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("code", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("type", sa.String, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.UniqueConstraint("entity_id", "code"),
    )
    op.create_table(
        "journal_entries",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("entity_id", sa.Integer, sa.ForeignKey("entities.id"), nullable=False),
        sa.Column("description", sa.String, nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("posting_count", sa.Integer, nullable=False),
        sa.Column("idempotency_key", sa.String, nullable=False, unique=True),
        sa.Column("reverses_id", sa.Integer, sa.ForeignKey("journal_entries.id"), unique=True),
    )
    op.create_table(
        "postings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("entry_id", sa.Integer, sa.ForeignKey("journal_entries.id"), nullable=False, index=True),
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id"), nullable=False, index=True),
        sa.Column("direction", sa.String, nullable=False),
        sa.Column("amount_cents", sa.BigInteger, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.CheckConstraint("amount_cents > 0"),
        sa.CheckConstraint("direction IN ('debit', 'credit')"),
    )
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actor", sa.String, nullable=False),
        sa.Column("action", sa.String, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
    )

    op.execute("""
        CREATE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
        END $$
    """)
    for table in APPEND_ONLY:
        op.execute(
            f"CREATE TRIGGER {table}_no_change BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_change()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()"
        )
    # Changing these would silently change the meaning of existing postings.
    op.execute(
        "CREATE TRIGGER accounts_fixed BEFORE UPDATE OF entity_id, currency, type ON accounts "
        "FOR EACH ROW EXECUTE FUNCTION forbid_change()"
    )

    op.execute("""
        CREATE FUNCTION check_posting() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.currency <> (SELECT currency FROM accounts WHERE id = NEW.account_id) THEN
                RAISE EXCEPTION 'posting currency differs from account currency';
            END IF;
            IF (SELECT entity_id FROM accounts WHERE id = NEW.account_id)
               <> (SELECT entity_id FROM journal_entries WHERE id = NEW.entry_id) THEN
                RAISE EXCEPTION 'posting account belongs to another entity';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute(
        "CREATE TRIGGER postings_match BEFORE INSERT ON postings "
        "FOR EACH ROW EXECUTE FUNCTION check_posting()"
    )

    op.execute("""
        CREATE FUNCTION check_entry() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            target integer := CASE WHEN TG_TABLE_NAME = 'postings'
                                   THEN (to_jsonb(NEW)->>'entry_id')::integer ELSE NEW.id END;
            expected integer;
            actual integer;
        BEGIN
            SELECT posting_count INTO expected FROM journal_entries WHERE id = target;
            SELECT count(*) INTO actual FROM postings WHERE entry_id = target;
            IF expected < 2 OR actual <> expected THEN
                RAISE EXCEPTION 'entry % has % postings, expected % (minimum 2)', target, actual, expected;
            END IF;
            IF EXISTS (
                SELECT 1 FROM postings WHERE entry_id = target GROUP BY currency
                HAVING sum(CASE direction WHEN 'debit' THEN amount_cents ELSE -amount_cents END) <> 0
            ) THEN
                RAISE EXCEPTION 'entry % is unbalanced', target;
            END IF;
            RETURN NULL;
        END $$
    """)
    for table in ("journal_entries", "postings"):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER {table}_balanced AFTER INSERT ON {table} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_entry()"
        )
