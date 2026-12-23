"""Ledger HTTP API. No login yet and no policy gate (Phase 2): serve on 127.0.0.1 only."""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Path, Response

from core_ledger import ledger
from core_ledger.db import DEFAULT_URL, session_factory
from core_ledger.models import Account, JournalEntry
from core_ledger.schemas import EntryIn, ReverseIn

ACTOR = "api"
STATUS = {
    ledger.EntryNotFound: 404,
    ledger.IdempotencyConflict: 409,
    ledger.AlreadyReversed: 409,
    ledger.InvalidEntry: 422,
}


def _out(entry: JournalEntry) -> dict:
    return {"id": entry.id, "entity_id": entry.entity_id, "reverses_id": entry.reverses_id}


def create_app(url: str) -> FastAPI:
    make = session_factory(url)

    @asynccontextmanager
    async def lifespan(_app):
        yield
        make.kw["bind"].dispose()

    app = FastAPI(title="TesseraCore ledger", lifespan=lifespan)

    def get_session():
        with make() as session:
            yield session

    def write(response: Response, record, *args) -> dict:
        try:
            entry, created = record(*args, ACTOR)
        except ledger.LedgerError as error:
            raise HTTPException(STATUS[type(error)], f"{type(error).__name__}: {error}") from error
        response.status_code = 201 if created else 200
        return _out(entry)

    @app.post("/journal-entries")
    def post_entry(entry: EntryIn, response: Response, session=Depends(get_session)):
        return write(response, ledger.record_entry, session, entry)

    @app.post("/journal-entries/{entry_id}/reverse")
    def reverse(body: ReverseIn, response: Response, entry_id: int = Path(gt=0, lt=2**31), session=Depends(get_session)):
        return write(response, ledger.record_reversal, session, entry_id, body.idempotency_key)

    @app.get("/accounts/{account_id}/balance")
    def balance(account_id: int = Path(gt=0, lt=2**31), session=Depends(get_session)):
        account = session.get(Account, account_id)
        if account is None:
            raise HTTPException(404, "account not found")
        return {
            "account_id": account_id,
            "balance_cents": ledger.account_balance(session, account_id),
            "currency": account.currency,
        }

    return app


def app() -> FastAPI:
    """uvicorn factory: `uvicorn core_ledger.api:app --factory`."""
    return create_app(DEFAULT_URL)
