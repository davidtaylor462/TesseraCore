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
