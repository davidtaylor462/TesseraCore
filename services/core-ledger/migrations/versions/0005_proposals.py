"""Proposals and approvals."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005"
down_revision = "0004"


def _text(name):
    return sa.Column(name, sa.String, nullable=False)


def _now(name):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        "proposals",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("idempotency_key", sa.String, nullable=False, unique=True),
        sa.Column("action", JSONB, nullable=False),
        _text("action_hash"), _text("proposer"), _text("rationale"),
        sa.Column("evidence_ids", JSONB, nullable=False),
        sa.Column("invoice_id", sa.String),
        _text("state"),
        sa.Column("required_approvals", sa.Integer, nullable=False),
        sa.Column("checks", JSONB, nullable=False),
        sa.Column("entry_id", sa.Integer, sa.ForeignKey("journal_entries.id")),
        _now("created_at"),
        sa.CheckConstraint("state IN ('pending', 'executed', 'declined', 'rejected')"),
    )
    op.create_index(
        "one_execution_per_invoice", "proposals", ["invoice_id"], unique=True,
        postgresql_where=sa.text("state = 'executed'"),
    )
    op.create_table(
        "approvals",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("proposal_id", sa.Integer, sa.ForeignKey("proposals.id"), nullable=False),
        _text("approver"), _text("verdict"), _text("action_hash"), _text("comment"),
        _now("at"),
        sa.UniqueConstraint("proposal_id", "approver"),
        sa.CheckConstraint("verdict IN ('approve', 'decline')"),
    )
    op.execute(
        "CREATE TRIGGER approvals_no_change BEFORE UPDATE OR DELETE ON approvals "
        "FOR EACH ROW EXECUTE FUNCTION forbid_change()"
    )
    op.execute(
        "CREATE TRIGGER approvals_no_truncate BEFORE TRUNCATE ON approvals "
        "FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()"
    )
    op.execute("GRANT SELECT, INSERT ON proposals, approvals TO tessera_app")
    op.execute("GRANT UPDATE (state, required_approvals, checks, entry_id) ON proposals TO tessera_app")
    op.execute("GRANT USAGE ON SEQUENCE proposals_id_seq, approvals_id_seq TO tessera_app")
