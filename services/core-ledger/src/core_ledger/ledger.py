"""Posting and reversal. The database enforces the invariants; this adds idempotency and audit."""
from sqlalchemy import case, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from core_ledger.models import Account, AuditLog, JournalEntry, Posting
from core_ledger.schemas import EntryIn, PostingIn


class LedgerError(Exception):
    pass


class IdempotencyConflict(LedgerError):
    """The key was already used for different content."""


class AlreadyReversed(LedgerError):
    pass


class EntryNotFound(LedgerError):
    pass


class InvalidEntry(LedgerError):
    """The database refused the entry."""


def _by_key(session: Session, key: str) -> JournalEntry | None:
    return session.scalar(select(JournalEntry).where(JournalEntry.idempotency_key == key))


def _lines(session: Session, entry_id: int) -> list[PostingIn]:
    rows = session.scalars(select(Posting).where(Posting.entry_id == entry_id).order_by(Posting.id))
    return [
        PostingIn(account_id=p.account_id, direction=p.direction, amount_cents=p.amount_cents, currency=p.currency)
        for p in rows
    ]


def _rejected_by_database(error: DBAPIError) -> bool:
    # 22 = bad data, 23 = constraint violation, P0001 = raised by one of our triggers
    state = getattr(error.orig, "sqlstate", None) or ""
    return state[:2] in ("22", "23") or state == "P0001"


def _insert(session: Session, entry: JournalEntry, postings: list[PostingIn], actor: str, action: str) -> None:
    """Stages the entry, its postings and the audit row. The caller commits."""
    session.add(entry)
    session.flush()
    session.add_all(Posting(entry_id=entry.id, **p.model_dump()) for p in postings)
    session.add(
        AuditLog(
            actor=actor,
            action=action,
            payload={
                "entry_id": entry.id,
                "reverses_id": entry.reverses_id,
                "idempotency_key": entry.idempotency_key,
                "postings": [p.model_dump() for p in postings],
            },
        )
    )
    session.flush()


def write_entry(session: Session, data: EntryIn, actor: str) -> JournalEntry:
    """Posts inside the caller's transaction."""
    entry = JournalEntry(
        entity_id=data.entity_id,
        description=data.description,
        posting_count=len(data.postings),
        idempotency_key=data.idempotency_key,
    )
    _insert(session, entry, data.postings, actor, "post_entry")
    return entry


def record_entry(session: Session, data: EntryIn, actor: str) -> tuple[JournalEntry, bool]:
    """Returns (entry, created). A retry with the same content returns the original."""

    def replay(found: JournalEntry) -> tuple[JournalEntry, bool]:
        same = (
            found.reverses_id is None
            and found.entity_id == data.entity_id
            and found.description == data.description
            and sorted(map(repr, _lines(session, found.id))) == sorted(map(repr, data.postings))
        )
        if not same:
            raise IdempotencyConflict(data.idempotency_key)
        return found, False

    if found := _by_key(session, data.idempotency_key):
        return replay(found)
    try:
        entry = write_entry(session, data, actor)
        session.commit()
    except DBAPIError as error:
        session.rollback()
        if found := _by_key(session, data.idempotency_key):  # lost a race with a retry
            return replay(found)
        if _rejected_by_database(error):
            raise InvalidEntry(str(error.orig).splitlines()[0]) from error
        raise
    return entry, True


def record_reversal(session: Session, entry_id: int, idempotency_key: str, actor: str) -> tuple[JournalEntry, bool]:
    original = session.get(JournalEntry, entry_id)
    if original is None:
        raise EntryNotFound(entry_id)

    def existing() -> tuple[JournalEntry, bool] | None:
        if found := _by_key(session, idempotency_key):
            if found.reverses_id != entry_id:
                raise IdempotencyConflict(idempotency_key)
            return found, False
        if session.scalar(select(JournalEntry.id).where(JournalEntry.reverses_id == entry_id)):
            raise AlreadyReversed(entry_id)
        return None

    if result := existing():
        return result
    swapped = {"debit": "credit", "credit": "debit"}
    postings = [p.model_copy(update={"direction": swapped[p.direction]}) for p in _lines(session, entry_id)]
    reversal = JournalEntry(
        entity_id=original.entity_id,
        description=f"Reversal of entry {entry_id}",
        posting_count=len(postings),
        idempotency_key=idempotency_key,
        reverses_id=entry_id,
    )
    try:
        _insert(session, reversal, postings, actor, "reverse_entry")
        session.commit()
    except DBAPIError:
        session.rollback()
        if result := existing():
            return result
        raise
    return reversal, True


def post_entry(session: Session, entry: EntryIn, actor: str) -> JournalEntry:
    return record_entry(session, entry, actor)[0]


def reverse_entry(session: Session, entry_id: int, idempotency_key: str, actor: str) -> JournalEntry:
    return record_reversal(session, entry_id, idempotency_key, actor)[0]


def account_balance(session: Session, account_id: int) -> int:
    """Signed cents, debit positive."""
    signed = case((Posting.direction == "debit", Posting.amount_cents), else_=-Posting.amount_cents)
    total = session.scalar(
        select(func.coalesce(func.sum(signed), 0)).join(Account).where(Account.id == account_id)
    )
    return int(total)
