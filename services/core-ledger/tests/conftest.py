import os
from datetime import date
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text

from core_ledger.db import session_factory

TEST_URL = os.environ.get(
    "TESSERA_TEST_DATABASE_URL", "postgresql+psycopg://tessera:tessera@127.0.0.1:5439/tessera_test"
)
APP_URL = make_url(TEST_URL).set(username="tessera_app", password="tessera_app").render_as_string(
    hide_password=False
)
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def owner_url():
    """A freshly migrated schema per test: triggers fire on real commits."""
    make = session_factory(TEST_URL)
    with make() as s:
        s.execute(text("DROP SCHEMA public CASCADE"))
        s.execute(text("CREATE SCHEMA public"))
        s.commit()
    make.kw["bind"].dispose()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", TEST_URL)
    command.upgrade(config, "head")
    return TEST_URL


@pytest.fixture
def db_url(owner_url):
    """What the app itself connects with."""
    return APP_URL


@pytest.fixture
def make_session(db_url):
    make = session_factory(db_url)
    yield make
    make.kw["bind"].dispose()


@pytest.fixture
def session(make_session):
    with make_session() as s:
        yield s


@pytest.fixture
def owner_session(owner_url):
    """For test setup that the app role is not allowed to do."""
    make = session_factory(owner_url)
    with make() as s:
        yield s
    make.kw["bind"].dispose()


@pytest.fixture
def books(session):
    """Two entities with accounts, committed. Returns their ids by name."""
    from core_ledger.models import Account, Entity

    us = Entity(name="US Co", base_currency="USD")
    eu = Entity(name="EU Co", base_currency="EUR")
    session.add_all([us, eu])
    session.flush()
    accounts = {
        "cash": Account(entity_id=us.id, code="1000", name="Cash", type="asset", currency="USD"),
        "revenue": Account(entity_id=us.id, code="4000", name="Revenue", type="revenue", currency="USD"),
        "cash_eur": Account(entity_id=us.id, code="1001", name="Cash EUR", type="asset", currency="EUR"),
        "other": Account(entity_id=eu.id, code="1000", name="Cash", type="asset", currency="USD"),
    }
    session.add_all(accounts.values())
    session.flush()
    ids = {name: a.id for name, a in accounts.items()} | {"us": us.id, "eu": eu.id}
    session.commit()
    return ids


SMALL, MID, LARGE = 50_000, 500_000, 3_000_000


@pytest.fixture
def world(session):
    """One entity, one vendor, three payable invoices: one per approval tier."""
    from core_ledger import models

    entity = models.Entity(name="US Co", base_currency="USD")
    session.add(entity)
    session.flush()
    for code, kind in (("1000-USD", "asset"), ("2000-USD", "liability")):
        session.add(models.Account(entity_id=entity.id, code=code, name=code, type=kind, currency="USD"))
    session.add(models.Vendor(id="V1", name="Acme", email_domain="acme-corp.com", bank_account="ACCT-1", whitelisted=True))
    session.flush()
    for id, cents, month in (("INV-S", SMALL, 1), ("INV-M", MID, 4), ("INV-L", LARGE, 7)):
        session.add(models.PurchaseOrder(id=f"PO{id}", entity_id=entity.id, vendor_id="V1", amount_cents=cents, currency="USD"))
        session.flush()
        session.add(models.Invoice(
            id=id, entity_id=entity.id, kind="payable", number={"INV-S": "A-11", "INV-M": "A-22", "INV-L": "A-33"}[id],
            vendor_id="V1", po_id=f"PO{id}", amount_cents=cents, currency="USD", issued_on=date(2026, month, 1),
        ))
    session.flush()
    session.add(models.Document(id="DOC1", invoice_id="INV-M", sender="billing@acme-corp.com", body="Invoice A-22"))
    session.commit()
    return {"entity": entity.id}
