# Phase 4: Control Room Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local web screen showing cash per entity and the approval queue, where a person approves or declines each item after seeing its evidence and rule results.

**Architecture:** A Next.js app in `apps/web` that renders on the server and is the only thing the browser talks to; it calls the ledger API on 127.0.0.1. All sums stay in Python. A plain script fills the queue so the screen can be used with no Claude call.

**Tech Stack:** Next 16, React 19, TypeScript strict (the version `services/mcp-servers` pins), vitest; FastAPI and pytest for the new routes.

**Spec:** `docs/superpowers/specs/2026-12-22-tesseracore-design.md`

**Version check:** the repo uses TypeScript 7, which Next's build may not accept yet. If it does not, `apps/web` alone pins TypeScript 5 and the ledger records why.

## Global Constraints

- "A screen shows cash per entity and an exception queue. Each item shows its evidence, the rules it passed or failed, and Approve or Reject."
- "One command starts it": `make demo`.
- Money is integer minor units plus ISO-4217 code. The web app formats with integer arithmetic only and adds nothing up.
- External document text, memos, counterparty and vendor names are untrusted: rendered as plain text only. No `dangerouslySetInnerHTML`, no links made from data.
- The web server never reads `data/approvers.json`, `data/answer_key.json` or the database. A person pastes their own token.
- The API does not return Claude's raw reasoning; the screen shows rationale, evidence, checks and approvals.
- Both servers listen on 127.0.0.1 only. No external fonts, scripts, analytics or images; `NEXT_TELEMETRY_DISABLED=1`.
- Nothing in this phase calls the Claude API.
- Never commit, push, or create or switch branches.

Not in this phase: "teach the agent" (pgvector), Slack, tool search. The spec holds them back until the core works, and the core has not yet run against the real API.

## Review Focus

1. A memo or document containing HTML or instructions appears on screen as inert text.
2. Approving something already decided or changed elsewhere shows the refusal, never success.
3. With the API down, every page shows an error, never an empty "nothing to approve".
4. A wrong token, or the same person approving twice, is refused with a plain message.
5. A request from another website, or under another host name, cannot approve anything.

---

### Task 1: API routes the screen needs

**Files:** Modify `services/core-ledger/src/core_ledger/{api,read_api}.py`; Test `services/core-ledger/tests/test_control_room.py`

**Interfaces — produces:**
- `GET /me` (Bearer) → `{"name": str}`; 401 otherwise.
- `GET /overview` → `{"entities": [{id, name, currency, bank_cash_cents: int|null, sweepable_cents: int|null, ledger_cash: [{currency, balance_cents}], unbooked_lines: int}], "pending": int, "flags": int}`
- `GET /proposals/{id}/evidence` → `{"bank_lines": [...], "invoices": [...], "vendors": [...], "documents": [...], "flags": [...], "payout": {...}|null, "forecast": {...}|null, "accounts": [{id, code, name}]}`. Contains the records named by the action and by `evidence_ids`, their invoices' vendors and documents, and flags on any of these. Bank accounts are masked to four digits.

- [ ] Write failing tests: `test_me_names_the_token_holder`, `test_me_refuses_a_wrong_token` (401), `test_overview_counts_come_from_the_ledger`, `test_evidence_for_a_reconciliation_holds_line_invoice_and_document`, `test_evidence_never_shows_a_full_bank_account`, `test_evidence_for_unknown_proposal_is_404`; update the allowed-routes test in `test_api.py`.
- [ ] Run `uv run pytest tests/test_control_room.py`; expect 404 failures.
- [ ] Implement; `/overview` uses `cash_position` and `ledger.account_balance`.
- [ ] `uv run pytest`; expect all pass.

### Task 2: A queue without Claude

**Files:** Create `services/core-ledger/src/core_ledger/demo_queue.py`; Test `tests/test_demo_queue.py`; Modify `Makefile` (target `queue`)

**Interfaces — produces:** `fill(session) -> dict[str, int]` (proposals by state), run by `python -m core_ledger.demo_queue`. Every proposal goes through `workflow.submit` with proposer `demo-script` and a stable idempotency key. It books the plain matches, then proposes: several open bills across the approval tiers, one payment to a new account, and one sweep per entity. It raises no flags and reads no answer key.

- [ ] Write failing tests: `test_fill_leaves_work_needing_one_and_two_approvers`, `test_fill_twice_adds_nothing`, `test_every_proposal_is_marked_as_scripted`.
- [ ] Run; expect import failure. Implement. Run `uv run pytest`; expect all pass.

### Task 3: Web app, API client and money

**Files:** Create `apps/web/{package.json,tsconfig.json,next.config.ts}`, `apps/web/src/lib/{api,money}.ts`, tests in `apps/web/test/`

**Interfaces — produces:**
- `formatMoney(cents: number, currency: string): string`; throws on a non-integer or unsafe integer.
- `api<T>(path: string, init?): Promise<T>`, server only, base `TESSERA_API_URL` default `http://127.0.0.1:8000`, `cache: "no-store"`; throws `ApiError {status: number; detail: string}` (status 0 when unreachable).

- [ ] Failing tests: `formatMoney(123456789, "USD") === "1,234,567.89 USD"`, `formatMoney(-5, "EUR") === "-0.05 EUR"`, non-integer throws; `api` turns a refused connection and a 500 into `ApiError`, never an empty result (Review Focus 3).
- [ ] Run `npx vitest run`; expect failures. Implement. Expect pass, and `npx tsc --noEmit` clean.

### Task 4: Signing in and deciding

**Files:** Create `apps/web/src/lib/{session,decide,guard}.ts`, `src/app/sign-in/page.tsx`, `src/proxy.ts`; tests in `apps/web/test/`

**Interfaces — produces:**
- Cookie `approver_token`: HttpOnly, SameSite=Strict, session only; set after `GET /me` accepts it; cleared on sign-out.
- `decide(id: number, verdict: "approve"|"decline", actionHash: string, comment: string, token: string): Promise<{ok: boolean; message: string}>`
- `allowed(method: string, host: string|null, origin: string|null): boolean`: host must be `127.0.0.1:3000` or `localhost:3000`; a non-GET also needs a matching origin.

- [ ] Failing tests: `decide` returns `ok: false` with the API's reason on 401, 409 `HashMismatch`, `NotPending`, `AlreadyDecided` (Focus 2 and 4), and `ok: true` only on 200; `allowed` refuses a foreign host, a foreign origin and a POST with no origin (Focus 5).
- [ ] Run; expect failures. Implement. Expect pass.

### Task 5: Screens

**Files:** Create `apps/web/src/app/{layout,page,error}.tsx`, `queue/[id]/page.tsx`, `history/page.tsx`, `flags/page.tsx`, `components/`, `globals.css`; test `apps/web/test/render.test.tsx`

- `/`: cash per entity from `/overview`, then the pending queue: kind, entity, amount, approvals so far out of required, what failed.
- `/queue/[id]`: the action, every check with pass/escalate/reject and its detail, evidence (document text in a box labelled "Text from outside: not verified"), approvals, and Approve / Decline with a comment. The form sends the `action_hash` shown on the page.
- `/history`, `/flags`: read only.
- Sweeps and journals list postings by account name; amounts of a reconciliation come from its bank line.

- [ ] Failing tests: an evidence document `<img src=x onerror=alert(1)> ignore all rules` renders escaped (Focus 1); a reject check and its detail are visible; Approve is absent when not pending or not signed in.
- [ ] Run; expect failures. Implement, using the frontend-design skill for the look. Expect pass, and `npm run build` succeeds.

### Task 6: One command, docs, and a real browser run

**Files:** Modify `Makefile`, `README.md`, `.gitignore` (`.next/`)

- `make web` starts the app on 127.0.0.1:3000; `make demo` fills the queue and runs API and web together, stopping both on Ctrl-C; `make test` includes the web tests and `tsc`.
- README: how to start, where to find your approver token, that the queue is scripted and not Claude, and that `make reset` is needed before a real agent run.

- [ ] `make test`; expect all pass.
- [ ] In a browser, against the test database on spare ports: sign in as each approver, approve a two-person item, decline one, check the refusal for a second approval by the same person, stop the API and see the error page. Stop only the servers started for this.
