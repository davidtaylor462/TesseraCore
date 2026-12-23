"""Which bank lines have been booked, and what they settled."""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.create_table(
        "reconciliations",
        sa.Column("bank_transaction_id", sa.String, sa.ForeignKey("bank_transactions.id"), primary_key=True),
        sa.Column("proposal_id", sa.Integer, sa.ForeignKey("proposals.id"), nullable=False),
        # Set for intercompany lines. Unique, so a line is the other side of one booking at most.
        sa.Column("counter_transaction_id", sa.String, sa.ForeignKey("bank_transactions.id"), unique=True),
    )
    op.create_table(
        "settlements",
        sa.Column("invoice_id", sa.String, sa.ForeignKey("invoices.id"), primary_key=True),
        sa.Column("bank_transaction_id", sa.String, sa.ForeignKey("bank_transactions.id"), primary_key=True),
        sa.Column("amount_cents", sa.BigInteger, nullable=False),
        sa.CheckConstraint("amount_cents > 0"),
    )
    for table in ("reconciliations", "settlements"):
        op.execute(
            f"CREATE TRIGGER {table}_no_change BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_change()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()"
        )
    op.execute("GRANT SELECT, INSERT ON reconciliations, settlements TO tessera_app")
