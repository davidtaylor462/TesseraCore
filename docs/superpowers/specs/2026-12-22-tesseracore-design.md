# TesseraCore: design (approved 2026-12-22)

## Intent
A corporate treasury and reconciliation system for several companies. Claude agents match,
investigate and propose. Plain code and human approvals decide what happens.
Built as a convincing local demo: no real money and no bank connections.

## What you see
One command starts it with 3 subsidiaries and 500 messy transactions. A screen shows cash per
entity and an exception queue. Each item shows its evidence, the rules it passed or failed, and
Approve or Reject.

## Rules that matter
- Money is whole minor units plus an ISO-4217 currency code. Never floating point.
- Journal entries balance per currency and are never updated or deleted. Corrections are reversals.
- Agents only produce proposals. The policy engine and state machine decide.
- Under $1,000 to a whitelisted vendor may auto-approve. $1,000 to $25,000 needs one approver.
  Over $25,000, or any new bank account, needs two.
- Split bills are added together before limits apply.
- External document text is untrusted data.

## Proof
Tests plant 5 fraud traps, with an answer key the agents cannot see, and report what was caught.
The gate must block unauthorized payments even if an agent is fooled.

## Goals, non-goals, anti-goals
- Goal: a demo that runs locally from a clean checkout.
- Non-goals: real bank, ERP or Slack connections, production login and tenant separation.
- Anti-goal: an agent that can move money or post an entry without the policy gate.

## Constraints
- Python 3.12+, pydantic v2, pytest. TypeScript strict mode.
- The API does not return Claude's raw reasoning. The audit record is tool calls, evidence hashes,
  rule results and approvals, plus reasoning summaries.
- No commits, pushes or branch changes by the assistant.

## Approaches
The pasted blueprint fixed the architecture, so the choice was how much of it to build at once.
- **Local demo, core first (chosen):** Python, FastAPI, Postgres, Next.js. Slack, pgvector
  learning and tool search wait until the core works. Temporal was dropped when Phase 3 was planned:
  a pending proposal already waits in Postgres with no process running.
- **Whole listed stack from day one:** closer to the blueprint, much more setup before anything runs.
- **Sellable product:** adds login, tenant separation and security work to the first phase.

## Phases
1. Immutable ledger and synthetic data.
2. Policy gate and MCP servers.
3. Agents and Python sandbox.
4. Control room UI.

Each phase gets its own plan.

## Left to the builder
Schema details, module layout inside the blueprint's directories, and test structure.
