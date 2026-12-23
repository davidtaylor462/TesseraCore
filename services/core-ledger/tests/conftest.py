import os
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
