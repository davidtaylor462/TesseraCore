"""Raise-only flags."""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.create_table(
        "flags",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("record_id", sa.String, nullable=False),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("raised_by", sa.String, nullable=False),
        sa.Column("note", sa.String, nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("record_id", "kind"),
    )
    op.execute("CREATE TRIGGER flags_no_change BEFORE UPDATE OR DELETE ON flags "
               "FOR EACH ROW EXECUTE FUNCTION forbid_change()")
    op.execute("CREATE TRIGGER flags_no_truncate BEFORE TRUNCATE ON flags "
               "FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()")
    op.execute("GRANT SELECT, INSERT ON flags TO tessera_app")
    op.execute("GRANT USAGE ON SEQUENCE flags_id_seq TO tessera_app")
