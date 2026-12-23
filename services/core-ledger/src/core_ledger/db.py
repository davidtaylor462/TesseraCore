import os

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

# Deliberately not DATABASE_URL: one left over from another project must never be seeded into.
# The app connects as tessera_app, which cannot change ledger rows or switch triggers off.
# Only migrations use the owner URL; never hand it to an agent or sandbox.
DEFAULT_URL = os.environ.get(
    "TESSERA_DATABASE_URL", "postgresql+psycopg://tessera_app:tessera_app@127.0.0.1:5439/tessera"
)
ADMIN_URL = os.environ.get(
    "TESSERA_ADMIN_DATABASE_URL", "postgresql+psycopg://tessera:tessera@127.0.0.1:5439/tessera"
)


def session_factory(url: str) -> sessionmaker[Session]:
    return sessionmaker(create_engine(url))
