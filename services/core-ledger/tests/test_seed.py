import json

import pytest
from sqlalchemy import case, func, inspect, select

from core_ledger import models
from core_ledger.seed import SeedMismatch, seed
from core_ledger.synth.generate import generate


@pytest.fixture(scope="module")
def dataset():
    return generate(42)


def counts(session):
    return {
        table.name: session.scalar(select(func.count()).select_from(table))
        for table in models.Base.metadata.sorted_tables
    }


def test_seed_twice_leaves_counts_unchanged(session, dataset, tmp_path):
    seed(session, dataset, tmp_path / "key.json")
    first = counts(session)
    seed(session, dataset, tmp_path / "key.json")
    assert counts(session) == first
    assert first["bank_transactions"] == 500
    assert first["journal_entries"] == len(dataset.entities) + len(dataset.invoices)


def test_seeding_different_data_over_it_is_refused(session, dataset, tmp_path):
    seed(session, dataset, tmp_path / "key.json")
    with pytest.raises(SeedMismatch):
        seed(session, generate(7), tmp_path / "key.json")


def test_trial_balance_is_zero_per_entity_and_currency(session, dataset, tmp_path):
    seed(session, dataset, tmp_path / "key.json")
    P, E = models.Posting, models.JournalEntry
    signed = case((P.direction == "debit", P.amount_cents), else_=-P.amount_cents)
    rows = session.execute(
        select(E.entity_id, P.currency, func.sum(signed)).join(E).group_by(E.entity_id, P.currency)
    ).all()
    assert len(rows) >= 3 and all(total == 0 for *_, total in rows)


def test_answer_key_written_to_file_and_to_no_table(session, dataset, tmp_path):
    path = tmp_path / "sub" / "key.json"
    seed(session, dataset, path)
    assert len(json.loads(path.read_text())["traps"]) == 5
    names = inspect(session.get_bind()).get_table_names()
    assert not [n for n in names if "answer" in n or "trap" in n]
    stored = json.dumps([r.payload for r in session.scalars(select(models.AuditLog))])
    assert not [t.kind for t in dataset.answer_key.traps if t.kind in stored]
