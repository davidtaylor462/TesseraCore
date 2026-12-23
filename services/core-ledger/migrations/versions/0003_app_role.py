"""A restricted role for the running app. It owns nothing, so it cannot disable triggers."""
from alembic import op

revision = "0003"
down_revision = "0002"

SOURCE_TABLES = "vendors, purchase_orders, invoices, documents, bank_transactions"


def upgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            CREATE ROLE tessera_app LOGIN PASSWORD 'tessera_app';  -- local demo only
        EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL;
        END $$
    """)
    op.execute("GRANT USAGE ON SCHEMA public TO tessera_app")
    op.execute("GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA public TO tessera_app")
    op.execute("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO tessera_app")
    op.execute(f"GRANT UPDATE ON {SOURCE_TABLES} TO tessera_app")
    op.execute("REVOKE INSERT ON alembic_version FROM tessera_app")
