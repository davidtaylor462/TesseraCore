"""Payout breakdowns, and source records the app can add to but not change."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.create_table(
        "payouts",
        sa.Column("bank_transaction_id", sa.String, sa.ForeignKey("bank_transactions.id"), primary_key=True),
        sa.Column("invoice_ids", JSONB, nullable=False),
        sa.Column("fee_cents", sa.BigInteger, nullable=False),
        sa.Column("chargeback_cents", JSONB, nullable=False),
    )
    op.execute("GRANT SELECT, INSERT ON payouts TO tessera_app")
    op.execute("REVOKE UPDATE ON vendors, purchase_orders, invoices, documents, bank_transactions FROM tessera_app")
