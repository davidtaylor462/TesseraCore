# TesseraCore

Treasury, reconciliation and a deterministic financial control plane. Local demo: no real money or bank connections.

Phases 1 and 2 are built: an immutable double-entry ledger, messy synthetic data, a deterministic policy gate and two MCP servers.

Needs Docker, [uv](https://docs.astral.sh/uv/), Node 20.19+ or 22.12+, and make.

```bash
make up      # start Postgres, migrate, seed, serve on http://127.0.0.1:8000 (docs at /docs)
make test    # run the tests
make reset   # delete the local database
curl -s localhost:8000/accounts/1/balance
```

Postgres listens on host port 5439. The app connects as `tessera_app`, which cannot edit ledger rows or disable the protections; only migrations use the owner role. The API has no login (only approving needs a token), so keep it on 127.0.0.1.

## Propose, then approve

Nothing posts to the ledger except through a proposal. Under $1,000 to a whitelisted vendor can go straight through; up to $25,000 needs one person; more, or a new bank account, needs two. A manual journal cannot settle a payable, and one that takes money out of cash needs two.

```bash
# What is waiting to be paid?
curl -s 'localhost:8000/invoices?entity_id=1&open=true'

# Propose paying one (use its id, amount and currency)
curl -s localhost:8000/proposals -H 'Content-Type: application/json' -d '{
  "proposer": "me", "idempotency_key": "try-1",
  "action": {"kind": "payment", "entity_id": 1, "invoice_id": "INV0001", "amount_cents": 100, "currency": "USD"}}'

# Approve, with a token from data/approvers.json and the action_hash from the reply
curl -s localhost:8000/proposals/1/decisions -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"verdict": "approve", "action_hash": "..."}'
```

## MCP servers

`.mcp.json` registers `bank-feed-mcp` (bank lines, payouts) and `erp-ledger-mcp` (accounts, invoices, documents, proposals) for Claude Code started in this folder, once `make mcp` has installed them and `make up` is running. They can propose but not approve.

## Keep away from agents

- `data/approvers.json`: anyone who can read it can approve.
- `data/answer_key.json` and the generator code: they reveal the planted problems.
- The database owner password in `compose.yaml`: it can switch every protection off.

Design and plans: [docs/superpowers/](docs/superpowers/).
