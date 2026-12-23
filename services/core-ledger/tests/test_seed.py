import json

import pytest
from sqlalchemy import case, func, inspect, select, update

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


def test_reseed_keeps_a_changed_vendor_account(session, owner_session, dataset, tmp_path):
    seed(session, dataset, tmp_path / "key.json")
    owner_session.execute(update(models.Vendor).where(models.Vendor.id == "V0001").values(bank_account="ACCT-1"))
    owner_session.commit()
    seed(session, dataset, tmp_path / "key.json")
    session.expire_all()
    assert session.get(models.Vendor, "V0001").bank_account == "ACCT-1"


def test_payouts_seeded_and_add_up(session, dataset, tmp_path):
    seed(session, dataset, tmp_path / "key.json")
    payouts = session.scalars(select(models.Payout)).all()
    assert len(payouts) == 4
    for payout in payouts:
        charged = sum(session.get(models.Invoice, i).amount_cents for i in payout.invoice_ids)
        bank = session.get(models.BankTransaction, payout.bank_transaction_id)
        assert bank.amount_cents == charged - payout.fee_cents - sum(payout.chargeback_cents)


def test_cash_and_payable_accounts_exist_for_each_payable_currency(session, dataset, tmp_path):
    seed(session, dataset, tmp_path / "key.json")
    I, A = models.Invoice, models.Account
    needed = session.execute(select(I.entity_id, I.currency).where(I.kind == "payable").distinct()).all()
    have = set(session.execute(select(A.entity_id, A.code)).all())
    assert len(needed) > 3
    assert all((e, f"{code}-{c}") in have for e, c in needed for code in ("1000", "2000"))
