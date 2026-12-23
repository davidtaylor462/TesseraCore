"""Source records: vendors, purchase orders, invoices, documents, bank lines."""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def _id():
    return sa.Column("id", sa.String, primary_key=True)


def _entity():
    return sa.Column("entity_id", sa.Integer, sa.ForeignKey("entities.id"), nullable=False)


def _money():
    return [sa.Column("amount_cents", sa.BigInteger, nullable=False), sa.Column("currency", sa.String(3), nullable=False)]


def _text(name):
    return sa.Column(name, sa.String, nullable=False)


def upgrade() -> None:
    op.create_table(
        "vendors", _id(), _text("name"), _text("email_domain"), _text("bank_account"),
        sa.Column("whitelisted", sa.Boolean, nullable=False),
    )
    op.create_table(
        "purchase_orders", _id(), _entity(),
        sa.Column("vendor_id", sa.String, sa.ForeignKey("vendors.id"), nullable=False), *_money(),
    )
    op.create_table(
        "invoices", _id(), _entity(), _text("kind"), _text("number"),
        sa.Column("vendor_id", sa.String, sa.ForeignKey("vendors.id")),
        sa.Column("po_id", sa.String, sa.ForeignKey("purchase_orders.id")),
        *_money(), sa.Column("issued_on", sa.Date, nullable=False),
    )
    op.create_table(
        "documents", _id(), sa.Column("invoice_id", sa.String, sa.ForeignKey("invoices.id")),
        _text("sender"), _text("body"),
    )
    op.create_table(
        "bank_transactions", _id(), _entity(), sa.Column("booked_on", sa.Date, nullable=False),
        *_money(), _text("counterparty"), _text("memo"),
    )
