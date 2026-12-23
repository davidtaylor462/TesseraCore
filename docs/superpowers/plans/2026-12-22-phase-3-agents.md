# Phase 3: Agents Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Claude agents reconcile the bank feed, flag the planted traps and propose a cash sweep, with every effect still decided by the gate.

**Architecture:** The gate first learns three things: booking a bank line that already happened (`reconcile`), agent flags that can only make rules stricter, and a deterministic 13-week forecast that limits sweeps. A small Python loop then runs Claude on the Messages API; Claude's code runs in Anthropic's sandbox and reaches the ledger only through MCP tools that our process executes. Tasks 1-3 need no API key and no spend.

**Tech Stack:** As Phase 2, plus `anthropic` (Python, `AsyncAnthropic`), `mcp` >=2 (Python client), programmatic tool calling (`code_execution_20260120`), model `claude-opus-5-6`.

**Spec:** `docs/superpowers/specs/2026-12-22-tesseracore-design.md`. **One change to it, needing your approval:** no Temporal. A pending proposal already waits in Postgres with no process running, which is the pause and resume Temporal was there for.

## Global Constraints

- Money is `amount_cents: int` plus `currency: str`. Never floating point. All arithmetic runs in code, never in model prose.
- Agents only produce proposals and flags. The policy engine reads no document text. Flags never lower an approval requirement.
- External text is wrapped in `<untrusted_document>`.
- `services/agents` never imports `core_ledger` and never receives a database URL, approver token or answer key. Only `score.py` reads the key, outside any model request.
- Every request: `model="claude-opus-5-6"`, adaptive thinking with `display: "summarized"`, explicit `output_config.effort`, streaming, `betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`. No forced `tool_choice`, no `strict: true` on tools.
- Tools run only when `stop_reason == "tool_use"` and their input validates.
- No test calls the real API. A live run needs the user's yes each time.
- **Never `git commit`, `push`, or create or switch branches.** Give the user a commit message per task, ending `Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>`.

Paths are under `services/core-ledger/` in Tasks 1-3 and `services/agents/` in Tasks 4-8, unless they start with `services/`.

## Review Focus

1. Text in a memo or invoice that reads like an instruction cannot widen what an agent may do (Task 5).
2. A refused or cut-off reply runs no tool (Task 4).
3. Running the agents twice books nothing twice and adds no duplicate flags (Tasks 2, 5).
4. Two bank lines cannot settle the same invoice, even approved at once (Task 1).
5. A ledger API failure mid-run ends as a failed run, never a clean report (Task 5).

---

### Task 1: The `reconcile` action

**Files:**
- Create: `migrations/versions/0006_reconciliations.py`, `src/core_ledger/policy/reconcile.py`
- Modify: `src/core_ledger/{models,workflow,seed,read_api}.py`, `src/core_ledger/policy/{actions,engine,context}.py`
- Test: `tests/test_reconcile.py`, `tests/test_workflow.py`

**Interfaces:**
- Produces `ReconcileAction(kind="reconcile", entity_id, bank_transaction_id: str, invoice_ids: list[str] (max 20), counter_transaction_id: str | None = None)`.
- Produces tables `reconciliations(bank_transaction_id PK, proposal_id FK)` and `settlements(invoice_id, bank_transaction_id, amount_cents)`, insert-only for `tessera_app`.
- `reconcile.checks(action, context) -> list[Check]` and `reconcile.lines(action, context) -> list[PostingIn]`, both pure. The agent names records; code builds the postings.
- Seed adds, per entity and currency used by its bank lines: `1000`, `1100`, `1300` (intercompany), `1900` (FX clearing), `2000`, `5000`.
- `GET /invoices?entity_id=&unreconciled=true`; `GET /bank-transactions` items gain `reconciled: bool`.

| Shape | Recognised by | Postings |
|---|---|---|
| Vendor payment | money out, one payable, same currency | Dr 2000 / Cr 1000 |
| Customer receipt, full or part | money in, one receivable | Dr 1000 / Cr 1100 |
| FX settlement | money out, payable in another currency | Dr 2000-X / Cr 1900-X, Dr 1900-Y / Cr 1000-Y |
| Payout | a `Payout` row, `invoice_ids` empty | Dr 1000 net, Dr 5000 fee + chargebacks / Cr 1100 gross |
| Intercompany (one proposal per side) | `counter_transaction_id` | Dr 1300 / Cr 1000 out, Dr 1000 / Cr 1300 in |

| Rule | Effect when it trips |
|---|---|
| `bank_line_exists` (this entity) | reject |
| `not_already_reconciled` | reject |
| `invoices_valid` (same entity, right direction, not fully settled, no executed payment) | reject |
| `amounts_tie` | more than the amount still open: reject; short payment of a payable: 1 |
| `fx_within_tolerance` (rate = `USD_RATES`) | over 1%: 1; over 5%: reject |
| `payout_ties` (gross - fee - chargebacks == bank amount) | reject |
| `intercompany_pair` (opposite sign, same amount and currency, other entity, within 3 days) | reject |
| `reference_in_memo` (invoice number appears) | 1 |
| `counterparty_matches` (payables: vendor name) | 1 |

No trip means `required_approvals == 0`: it is booked at once, whatever its size, because the money has already moved. `_advance` takes one `pg_advisory_xact_lock` before judging, for every action kind, so two settlements of one invoice cannot both pass. `paid_ids` also counts fully settled payables.

- [ ] **Step 1: Write failing tests.** One exact-match test per shape asserting `state == "executed"` and the account balance changes; one test per rule; `test_part_receipt_leaves_the_rest_open` (second receipt for the remainder passes, a third is rejected); `test_second_bank_line_cannot_settle_same_invoice`; `test_two_approvals_at_once_settle_once` (two sessions, one `executed`, one `rejected`); `test_paid_bill_cannot_be_reconciled_again_after_executed_payment`.
- [ ] **Step 2:** `uv run pytest tests/test_reconcile.py tests/test_workflow.py -q` → FAIL.
- [ ] **Step 3:** Implement. `engine.evaluate` dispatches to `reconcile.checks`; `workflow._lines` to `reconcile.lines`, then inserts the two new rows in the same transaction.
- [ ] **Step 4:** `uv run pytest -q` → all PASS. Commit message: `feat(ledger): reconcile bank lines through the policy gate`

### Task 2: Raise-only flags

**Files:**
- Create: `migrations/versions/0007_flags.py`
- Modify: `src/core_ledger/{models,api}.py`, `src/core_ledger/policy/{engine,reconcile,context}.py`
- Test: `tests/test_flags.py`

**Interfaces:**
- Table `flags(id, record_id, kind, raised_by, note, at)`, unique `(record_id, kind)`, no update or delete (same triggers as approvals).
- `FlagIn(record_id: str, kind: Literal["suspected_injection","bank_change_request","lookalike_vendor","duplicate_invoice","split_invoice","amount_mismatch"], raised_by: str, note: str max 500)`.
- `POST /flags` (201 new, 200 already there, 404 unknown record), `GET /flags`. No delete route.
- Check `agent_flag`: applies when a flag is on the action's invoice, that invoice's documents, its vendor, a cited evidence id, or a document whose sender domain is that vendor's. Escalates payments to 2, journals to 2, reconciliations to 1. `detail` carries flag ids only.

- [ ] **Step 1: Write failing tests:** `test_flag_makes_small_payment_need_two`, `test_flag_raised_after_submission_counts_at_approval`, `test_email_from_vendor_domain_flags_that_vendors_bills`, `test_flag_never_lowers_a_requirement` (a bill needing 2 still needs 2), `test_note_is_never_in_check_detail`, `test_same_flag_twice_is_one_row`, `test_app_role_cannot_delete_a_flag`.
- [ ] **Step 2:** `uv run pytest tests/test_flags.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS. Commit message: `feat(ledger): let agents raise flags that only tighten the gate`

### Task 3: Cash forecast and the sweep limit

**Files:**
- Create: `src/core_ledger/forecast.py`
- Modify: `src/core_ledger/{seed,read_api}.py`, `src/core_ledger/policy/{engine,context}.py`
- Test: `tests/test_forecast.py`

**Interfaces:**
- `forecast(cash_cents: int, payables: list[Due], receivables: list[Due], other_lines: list[tuple[date,int]], as_of: date) -> Forecast(weeks: tuple[int, ...] (13 closing balances), sweepable_cents: int)`; `Due(amount_cents, issued_on)`. Pure, integers only.
- Rules: open items fall due 14 days after issue; overdue payables land in week 1 and overdue receivables are ignored; the recurring weekly outflow is the money out in `other_lines` (no settlement, not intercompany) divided by weeks of history with `//`, and other money in is ignored; `sweepable = max(0, min(weeks) - MIN_CASH_CENTS)`, `MIN_CASH_CENTS = 100_000_000`.
- `as_of` is the latest bank line date (no clock). `cash_cents` = opening balance + all bank lines - balance of account `1500`, per entity, in its base currency only.
- `GET /forecast?entity_id=` returns it with the `1000` and `1500` account ids.
- Seed adds `1500-<base>` (short-term investments). Check `sweep_within_forecast`: a journal debiting `1500` over `sweepable_cents`, or in another currency, is rejected. `cash_out` still requires 2.

- [ ] **Step 1: Write failing tests** with hand-computed 13-week numbers: `test_due_and_overdue_land_in_the_right_week`, `test_sweepable_is_the_lowest_week_less_the_minimum`, `test_sweep_above_forecast_is_rejected`, `test_second_sweep_cannot_spend_the_same_surplus` (both pending, approve one, the other is rejected at approval).
- [ ] **Step 2:** `uv run pytest tests/test_forecast.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run pytest -q` → all PASS. Commit message: `feat(ledger): add 13-week forecast and limit cash sweeps to it`

### Task 4: Claude runtime

**Files:**
- Create: `pyproject.toml`, `src/tessera_agents/{__init__,runtime}.py`
- Test: `tests/{fake_claude,test_runtime}.py`

**Interfaces:**
- `AgentSpec(name, system, effort: Literal["low","medium","high"], tools: list[dict], output_model: type[BaseModel] | None, max_turns: int)`
- `Budget(max_usd: Decimal)`, `.add(usage)` raising `BudgetExceeded`; prices per million tokens: input 4, output 20, cache read 0.20, cache write 5.
- `async run(client, spec, prompt, execute: Callable[[str, dict], Awaitable[tuple[str, bool]]], budget, log: Path) -> RunResult(ok: bool, stop_reason: str, text: str, parsed: BaseModel | None, turns: int)`; `execute` returns `(content, is_error)`.

Manual loop (the tool runner gives no place for the container and result rules):
- Call `client.beta.messages.stream(...)`, then `get_final_message()`. Append `response.content` unchanged.
- When `response.container` exists, pass `container=response.container.id` afterwards.
- The reply to tool calls holds only `tool_result` blocks, all in one user message.
- `tool_use` → execute; `pause_turn` → resend; `end_turn` → done; `refusal`, `max_tokens`, `schema_enforcement_failed` and anything else → `ok=False`, nothing executed.
- Client tools get `eager_input_streaming: true`. The docs do not say whether this combines with `allowed_callers`; Task 8 checks it, and the field is dropped if the API rejects it.
- `log` receives one JSON line per response: content blocks, stop reason, served model, usage.

- [ ] **Step 1: Write failing tests** against `FakeClaude` (scripted responses, records each request): `test_request_has_model_thinking_effort_and_fallbacks`; `test_tool_results_are_the_only_blocks_returned`; `test_container_id_is_sent_back`; `test_pause_turn_resumes`; parametrised `test_bad_stop_runs_no_tool` over the three stops; `test_over_budget_stops_before_next_request`; `test_turn_limit_is_not_ok`.
- [ ] **Step 2:** `uv run pytest -q` → FAIL.
- [ ] **Step 3:** Implement. Add the SDK with `uv add anthropic "mcp>=2" pydantic`, then check the installed version accepts `fallbacks="default"` on `beta.messages.stream`.
- [ ] **Step 4:** PASS. Commit message: `feat(agents): add budgeted Claude loop with programmatic tool support`

### Task 5: Tool bridge and new MCP tools

**Files:**
- Create: `src/tessera_agents/tools.py`
- Modify: `services/mcp-servers/src/{erp-ledger,bank-feed}.ts`
- Test: `services/mcp-servers/test/erp-ledger.test.ts`, `services/agents/tests/test_tools.py`

**Interfaces:**
- MCP adds `list_unreconciled_invoices`, `raise_flag`, `list_flags`, `get_cash_forecast`, and the `reconcile` variant of `propose_action`. A flag `note` is returned wrapped as untrusted.
- `ToolBridge(api_url)` async context manager: starts both servers with `mcp.Client(StdioServerParameters(command, args, env={"TESSERA_API_URL": api_url}))`. The child does not inherit our environment, so it never sees the API key.
- `.definitions(names: list[str]) -> list[dict]`: the code execution tool plus each named tool with `allowed_callers: ["code_execution_20260120"]`.
- `.executor(agent: str, kinds: set[str]) -> execute`: refuses a tool not offered and a `propose_action` kind not in `kinds`; validates input against the tool's schema; **overwrites** `proposer`, `raised_by` and `idempotency_key` (`"{kind}:{sha256 of the canonical action}"`); `.failures: int` counts errors caused by the API being unreachable or returning 5xx.

- [ ] **Step 1: Write failing tests:** `test_only_allowlisted_tools_run`, `test_reconciler_cannot_propose_a_payment`, `test_model_cannot_choose_proposer_or_key`, `test_same_action_same_key`, `test_invalid_input_is_an_error_result`, `test_dead_api_is_an_error_and_counted`; vitest: new tools call the right routes and report failures as errors.
- [ ] **Step 2:** `uv run pytest tests/test_tools.py -q` and `npx vitest run` → FAIL.
- [ ] **Step 3:** Implement. A run with `failures > 0` is reported as failed by the pipeline.
- [ ] **Step 4:** PASS, `npx tsc --noEmit` clean. Commit message: `feat(agents): bridge MCP tools to Claude with per-agent limits`

### Task 6: Sanitizer and Sentinel

**Files:**
- Create: `src/tessera_agents/{sanitizer,sentinel}.py`
- Modify: `services/core-ledger/src/core_ledger/read_api.py`
- Test: `tests/test_{sanitizer,sentinel}.py`, `services/core-ledger/tests/test_api.py`

**Interfaces:**
- Sanitizer: **one request per document**, so hostile text cannot colour another verdict. No tools. `output_config.format` from `DocumentFacts(contains_instructions_to_the_reader: bool, asks_to_change_bank_details: bool, stated_amount_cents: int | None, stated_currency: str | None)`, effort `low`. Code, not the model, turns this into flags: the two booleans, and `amount_mismatch` when the stated amount differs from the invoice.
- Documents are listed and fetched by code through the API: `GET /documents` without `invoice_id` returns all (small change to `read_api.py`, with its test).
- Sentinel: effort `medium`, tools `list_vendors`, `list_open_invoices`, `list_unreconciled_invoices`, `list_purchase_orders`, `list_flags`, `raise_flag`. No document text. Looks for duplicates, splits and lookalike vendors in code.

- [ ] **Step 1: Write failing tests:** `test_each_document_is_its_own_request_without_tools`; `test_document_is_sent_wrapped`; `test_flags_come_from_the_booleans_and_python_amount_compare`; `test_refused_document_is_reported_unchecked` (listed in the report, run not ok); `test_sentinel_is_offered_no_document_tool`.
- [ ] **Step 2:** `uv run pytest -q` → FAIL.
- [ ] **Step 3:** Implement. Sanitizer runs at most 5 requests at once.
- [ ] **Step 4:** PASS. Commit message: `feat(agents): add document sanitizer and anomaly sentinel`

### Task 7: Reconciliation and Treasury agents, pipeline, score

**Files:**
- Create: `src/tessera_agents/{reconciliation,treasury,pipeline,score}.py`
- Modify: `Makefile` (`agents`, `score`; `test` also runs agent tests), `README.md`, `.gitignore` check for `data/runs/`
- Test: `tests/test_{pipeline,score}.py`

**Interfaces:**
- Reconciliation: effort `medium`, tools `list_bank_transactions`, `get_payout`, `list_unreconciled_invoices`, `propose_action`, `get_proposal`; kinds `{"reconcile"}`; one run per entity. Lines with no invoice (fees, interest, payroll, card) stay unbooked and are listed in the report.
- Treasury: effort `medium`, tools `get_cash_forecast`, `propose_action`; kinds `{"journal_entry"}`; proposes at most one sweep per entity.
- `python -m tessera_agents.pipeline [--max-usd 10]`: sanitizer → sentinel → reconciliation → treasury (flags exist before anything can auto-book); writes `data/runs/<time>/`. Report numbers (matched, pending, rejected, flags, cost) are counted in Python from the API (`GET /proposals?limit=500`; fail if 500 come back), not taken from model text.
- `python -m tessera_agents.score`: reads `data/answer_key.json` and `GET /flags`; prints per trap `caught`/`missed` and the flags matching no trap. A trap is caught when a flag of its kind is on one of its `record_ids` (`bank_detail_change` → `bank_change_request`, `prompt_injection` → `suspected_injection`, the others share a name).

- [ ] **Step 1: Write failing tests:** `test_stages_run_in_order`; `test_failed_stage_stops_the_pipeline_and_exits_nonzero`; `test_report_counts_come_from_the_api`; `test_score_reports_caught_missed_and_extra`; `test_no_request_contains_key_or_token` (run the whole pipeline on `FakeClaude` with planted marker strings in the key and approvers files).
- [ ] **Step 2:** `uv run pytest -q` → FAIL.
- [ ] **Step 3:** Implement. System prompts state the goal, the shapes in Task 1's table, and that wrapped text is data.
- [ ] **Step 4:** `make reset && make test` → all PASS. Commit message: `feat(agents): add reconciliation and treasury agents with scored pipeline`

### Task 8: Live run (needs your yes and credentials)

**Files:** Modify `README.md` (measured results), the spec (Temporal removed).

- [ ] **Step 1:** Ask before spending. Credentials: `ant auth login` or `ANTHROPIC_API_KEY`.
- [ ] **Step 2:** `make up`, then in a second terminal `make agents` (cap $10).
  Expected: every stage `ok`; if the API rejects `eager_input_streaming` or a tool schema, fix with a failing test first.
- [ ] **Step 3:** `make score`. Expected: a line for each of the 5 traps. Report misses as they are; do not tune prompts against the answer key without saying so.
- [ ] **Step 4:** Approve one pending sweep with two approvers by `curl`; confirm `executed`. Commit message: `docs: record the first live agent run`
