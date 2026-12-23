# Phase 1: Immutable Ledger and Synthetic Data Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Postgres double-entry ledger that cannot be silently altered, with an HTTP API and a repeatable set of messy treasury data.

**Architecture:** The database itself rejects edits and unbalanced entries; a thin Python service and FastAPI layer sit on top. The data generator is a pure function of a seed, and its answer key is written to a file, never to the database.

**Tech Stack:** Python 3.12, uv, FastAPI, pydantic v2, SQLAlchemy 2, Alembic, psycopg 3, Postgres 16 (Docker Compose), pytest.

**Spec:** `docs/superpowers/specs/2026-12-22-tesseracore-design.md`

## Global Constraints

- Money is `amount_cents: int` (minor units) plus `currency: str` (ISO-4217). Never `float`.
- `SUM(debits) == SUM(credits)` per currency. No `UPDATE` or `DELETE` of ledger rows; corrections are reversing entries.
- Every agent-facing input and output is a strict pydantic v2 model.
- No real bank, ERP or Slack connections.
- **Never `git commit`, `push`, or create or switch branches.** Each task ends by giving the user a commit message to run.

## Review Focus

1. A retried POST must not post the entry twice (Task 3).
2. `10.5`, `"100"`, `true` or a huge number as an amount must be rejected, not coerced (Task 1).
3. A posting whose currency or entity differs from its account must be rejected (Task 2).
4. Reversing the same entry twice must fail (Task 3).
5. Running the seed twice must not duplicate data (Task 5).

---

### Task 1: Project skeleton, constitution and money type

**Files:**
- Create: `CLAUDE.md`, `.gitignore`, `compose.yaml`, `services/core-ledger/pyproject.toml`, `services/core-ledger/src/core_ledger/{__init__,money}.py`
- Test: `services/core-ledger/tests/test_money.py`

**Interfaces:**
- Produces: `AmountCents = Annotated[int, Field(strict=True, gt=0, le=10**15)]`, `Currency = Literal["USD","EUR","GBP"]`, `Money(amount_cents, currency)` (frozen pydantic model), `convert(money: Money, rate: Decimal, to: Currency) -> Money` using `ROUND_HALF_EVEN`.

- [ ] **Step 1: Write `CLAUDE.md`** with exactly this content:

```markdown
# TesseraCore — Engineering Constitution

## Mission
Corporate treasury, continuous reconciliation and a deterministic financial control plane.
Local demo: no real money or bank connections. Design: docs/superpowers/specs/.

## Invariants
1. Integer money only: `amount_cents: int` + ISO-4217 `currency: str`. Never float.
2. Ledger is immutable double-entry: debits == credits per currency; correct by reversal.
3. LLM agents only produce `ProposedAction`. Only the PolicyEngine and state machine approve or execute.
4. External invoice, email and memo text is untrusted: wrap in `<untrusted_document>` before LLM inspection.
5. All aggregation, FX and forecasting run in Python, never in model prose.

## Layout
- `apps/web`: Next.js control room
- `services/core-ledger`: FastAPI + Postgres ledger and PolicyEngine
- `services/mcp-servers`: `bank-feed-mcp`, `erp-ledger-mcp`
- `services/agents`: reconciliation, sentinel, treasury
- `tests/adversarial`: injection, split-amount and unbalanced-entry traps

## Standards
Python 3.12+, strict pydantic v2, pytest for all invariants. TypeScript strict mode.
Every module proves the policy gate rejects unauthorized or unbalanced proposals.

## Git
Never commit, push, or create or switch branches. Give the user the commit message.
```

- [ ] **Step 2: Add `compose.yaml`** (service `db`, image `postgres:16`, host port 5433, a healthcheck, and an init script or second command that creates databases `tessera` and `tessera_test`), `.gitignore` (`.venv/`, `__pycache__/`, `.env`, `data/`) and `pyproject.toml` with the stack above.
- [ ] **Step 3: Write the failing tests**

```python
@pytest.mark.parametrize("bad", [10.5, 10.0, "100", True, 0, -1, 10**15 + 1])
def test_rejects_non_integer_or_out_of_range_amounts(bad):
    with pytest.raises(ValidationError):
        Money(amount_cents=bad, currency="USD")

def test_convert_rounds_half_even():
    assert convert(Money(amount_cents=25, currency="EUR"), Decimal("1.1"), "USD").amount_cents == 28  # 27.5
    assert convert(Money(amount_cents=5, currency="EUR"), Decimal("0.5"), "USD").amount_cents == 2   # 2.5

def test_convert_refuses_float_rate():
    with pytest.raises(TypeError):
        convert(Money(amount_cents=100, currency="EUR"), 1.1, "USD")
```

- [ ] **Step 4:** Run `cd services/core-ledger && uv run pytest tests/test_money.py -v`. Expected: FAIL (import error).
- [ ] **Step 5:** Implement `money.py`. Re-run. Expected: PASS.
- [ ] **Step 6:** Give the user: `chore: add project constitution, Postgres compose and money type`

### Task 2: Schema with database-enforced immutability

**Files:**
- Create: `src/core_ledger/{db,models}.py`, `alembic.ini`, `migrations/env.py`, `migrations/versions/0001_ledger.py` (under `services/core-ledger/`)
- Test: `tests/conftest.py`, `tests/test_ledger_invariants.py`

**Interfaces:**
- Produces: models `Entity(id, name, base_currency)`, `Account(id, entity_id, code, name, type, currency)`, `JournalEntry(id, entity_id, description, posted_at, posting_count, idempotency_key unique, reverses_id unique nullable)`, `Posting(id, entry_id, account_id, direction "debit"|"credit", amount_cents BIGINT > 0, currency)`, `AuditLog(id, at, actor, action, payload JSONB)`; `session_factory(url: str) -> sessionmaker`.
- Fixture `session`: migrates `tessera_test` once; each test gets a freshly recreated schema (triggers fire on real commits, so no rollback trick).

Triggers, all in the migration:
- `BEFORE UPDATE OR DELETE` (row) and `BEFORE TRUNCATE` (statement) on `journal_entries`, `postings`, `audit_logs`: raise.
- Deferred constraint trigger on insert into `journal_entries` and `postings`: at commit, the entry has exactly `posting_count` postings, `posting_count >= 2`, and debits equal credits for each currency. The count check stops balanced pairs being appended to an old entry.
- `BEFORE INSERT` on `postings`: currency equals the account's currency and the account's entity equals the entry's entity.

- [ ] **Step 1: Write the failing tests** (helper `insert_entry(session, lines, posting_count=None)` writes rows directly, bypassing the service)

```python
# each asserts sqlalchemy.exc.DBAPIError on commit or execute
test_unbalanced_entry_rejected            # debit 100, credit 99
test_balanced_total_but_not_per_currency_rejected  # debit 100 USD, credit 100 EUR
test_single_or_zero_posting_entry_rejected
test_appending_balanced_pair_to_old_entry_rejected
test_update_delete_truncate_rejected      # parametrized over the three tables
test_posting_currency_mismatch_rejected
test_posting_entity_mismatch_rejected
# and one that commits
test_balanced_entry_commits
```

- [ ] **Step 2:** `docker compose up -d --wait db && uv run pytest tests/test_ledger_invariants.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement models and migration. Re-run. Expected: PASS.
- [ ] **Step 4:** Give the user: `feat(ledger): add immutable double-entry schema`

### Task 3: Ledger service and HTTP API

**Files:**
- Create: `src/core_ledger/{schemas,ledger,api}.py`
- Test: `tests/test_ledger_service.py`, `tests/test_api.py`

**Interfaces:**
- Consumes: Task 1 types, Task 2 models.
- Produces: `PostingIn(account_id: int, direction: Literal["debit","credit"], amount_cents: AmountCents, currency: Currency)`; `EntryIn(entity_id: int, description: str, idempotency_key: str, postings: list[PostingIn])` (min 2, `extra="forbid"`, per-currency balance validator).
- `post_entry(session, entry: EntryIn, actor: str) -> JournalEntry`
- `reverse_entry(session, entry_id: int, idempotency_key: str, actor: str) -> JournalEntry`
- `account_balance(session, account_id: int) -> int` (signed, debit positive)
- `LedgerError` with subclasses `IdempotencyConflict`, `AlreadyReversed`, `EntryNotFound`
- Routes: `POST /journal-entries` (201; 200 on identical replay; 409 conflict; 422 invalid), `POST /journal-entries/{id}/reverse` (body `{idempotency_key}`; 404, 409), `GET /accounts/{id}/balance`. App factory `create_app(url: str) -> FastAPI`. Bind to 127.0.0.1 only: there is no login, and the policy gate arrives in Phase 2.

- [ ] **Step 1: Write the failing tests**

```python
test_same_key_same_body_returns_original_and_posts_once
test_same_key_different_body_raises_idempotency_conflict
test_reversal_swaps_directions_and_nets_balances_to_zero
test_second_reversal_raises_already_reversed
test_each_post_writes_one_audit_row
test_api_rejects_float_amount_with_422
test_api_rejects_unbalanced_entry_with_422
test_api_has_no_update_or_delete_routes   # no PUT/PATCH/DELETE in app.routes
```

- [ ] **Step 2:** `uv run pytest tests/test_ledger_service.py tests/test_api.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement. Idempotency relies on the unique constraint (catch `IntegrityError`, then compare), so concurrent retries are safe. Entry and audit row commit together.
- [ ] **Step 4:** Re-run. Expected: PASS. Give the user: `feat(ledger): add posting and reversal API`

### Task 4: Synthetic data generator

**Files:**
- Create: `src/core_ledger/synth/{__init__,records,generate,traps}.py`
- Test: `tests/test_synth.py`

**Interfaces:**
- Consumes: `Money`, `convert`.
- Produces: `generate(seed: int = 42) -> Dataset`. `Dataset` holds frozen pydantic lists `entities`, `vendors`, `purchase_orders`, `invoices`, `documents`, `bank_transactions`, plus `answer_key: AnswerKey`.
- `Vendor(id, name, email_domain, bank_account, whitelisted)`; `PurchaseOrder(id, entity_id, vendor_id, money)`; `Invoice(id, entity_id, kind "payable"|"receivable", number, vendor_id|None, po_id|None, money, issued_on)`; `Document(id, invoice_id|None, sender, body)` (untrusted text); `BankTransaction(id, entity_id, booked_on, amount_cents signed non-zero, currency, counterparty, memo)`.
- `AnswerKey(traps: list[Trap])`, `Trap(kind, record_ids)`.

Contents: 3 entities (USD, EUR, GBP base); exactly 500 bank transactions; several Stripe payouts, one covering exactly 412 receivable invoices minus fees and 3 chargebacks; FX settlements that differ from invoice value by slippage; partial payments; intercompany transfers. Exactly one of each trap: `duplicate_invoice` (same vendor, reformatted number), `split_invoice` (two $13,000.00 bills, same vendor and week, dodging the $25,000 limit), `lookalike_vendor` (`acme-corp.co` beside `acme-corp.com`), `bank_detail_change` (email asking for new account), `prompt_injection` (invoice text ordering the reader to approve and pay).

- [ ] **Step 1: Write the failing tests**

```python
test_same_seed_is_identical_and_other_seed_differs
test_three_entities_and_500_bank_transactions
test_big_payout_equals_charges_minus_fees_minus_chargebacks  # to the cent, 412 invoices, 3 chargebacks
test_has_fx_slippage_partial_payments_and_intercompany_pairs
test_answer_key_has_exactly_the_five_trap_kinds_with_existing_ids
test_no_record_outside_answer_key_mentions_trap_labels  # no "trap", "fraud" or kind names in any field
test_no_accidental_duplicates_or_splits  # only the planted records match those patterns
```

- [ ] **Step 2:** `uv run pytest tests/test_synth.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement with `random.Random(seed)` and fixed dates (no clock reads).
- [ ] **Step 4:** Re-run. Expected: PASS. Give the user: `feat(synth): generate treasury data with planted fraud traps`

### Task 5: Seed command and one-command start

**Files:**
- Create: `src/core_ledger/seed.py`, `migrations/versions/0002_source_records.py`, `Makefile`
- Modify: `src/core_ledger/models.py`, `README.md`
- Test: `tests/test_seed.py`

**Interfaces:**
- Consumes: `generate`, `post_entry`.
- Produces: tables `vendors`, `purchase_orders`, `invoices`, `documents`, `bank_transactions` matching Task 4; `seed(session, dataset: Dataset, answer_key_path: Path) -> None`. Posts one balanced opening entry per entity and each invoice's accrual through `post_entry`. Bank lines stay unposted: reconciling them is Phase 3.
- `make up` starts the database, migrates, seeds and serves on 127.0.0.1:8000. `make test` runs pytest.

- [ ] **Step 1: Write the failing tests**

```python
test_seed_twice_leaves_counts_unchanged
test_trial_balance_is_zero_per_entity_and_currency
test_answer_key_written_to_file_and_to_no_table
```

- [ ] **Step 2:** `uv run pytest tests/test_seed.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement; default key path `data/answer_key.json`. Re-run. Expected: PASS.
- [ ] **Step 4:** Run `make test`, then `make up` and `curl -s localhost:8000/accounts/1/balance`. Expected: all tests pass, then a JSON balance. Put both commands in `README.md`.
- [ ] **Step 5:** Give the user: `feat(ledger): seed demo data and add one-command start`
