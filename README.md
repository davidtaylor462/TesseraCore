# TesseraCore

Treasury, reconciliation and a deterministic financial control plane. Local demo: no real money or bank connections.

All four phases are built: an immutable double-entry ledger, messy synthetic data, a deterministic policy gate, two MCP servers, four Claude agents and a web control room. The agents have only been tested against a scripted stand-in; no live run has been made yet.

Needs Docker, [uv](https://docs.astral.sh/uv/), Node 20.19+ or 22.12+, and make.

```bash
make demo    # everything below plus a filled queue, control room on http://127.0.0.1:3000
make up      # start Postgres, migrate, seed, serve on http://127.0.0.1:8000 (docs at /docs)
make test    # run the tests
make reset   # delete the local database
curl -s localhost:8000/accounts/1/balance
```

Postgres listens on host port 5439. The app connects as `tessera_app`, which cannot edit ledger rows or disable the protections; only migrations use the owner role. The API has no login (only approving needs a token), so keep it on 127.0.0.1.

## Control room

`make demo` shows cash per company and what is waiting for approval. To approve, sign in with your own token from `data/approvers.json` (`controller` or `cfo`); an item needing two people is finished by signing out and signing in as the other.

The queue in the demo is filled by a plain script (`make queue`), marked `demo-script`. It is not Claude and raises no flags. It books bank lines as it goes, so run `make reset` before a real `make agents` run if you want the agents to start from untouched data.

The web app renders on the server and is the only thing the browser talks to. It answers only as `127.0.0.1:3000` or `localhost:3000`. Your token is kept in an HttpOnly cookie until you sign out or close the browser.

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

## Booking the bank feed, flags and sweeps

A `reconcile` proposal names a bank line and what it settles; code builds the entry. The money has already moved, so an exact match is booked at once whatever its size; a difference waits for one person, as does an intercompany line when another line could claim the same other side (each line is the other side of one booking at most). A document the model will not read is flagged in code, so its bills are held. Anyone may raise a flag (`POST /flags`), which only makes the rules stricter and cannot be removed. A journal into short-term investments is capped by a 13-week forecast (`GET /forecast?entity_id=1`) that keeps at least 1,000,000.00, and needs two approvers.

## Agents

```bash
ant auth login     # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
make agents        # with `make up` running; spends API credit, stops at $10
make score         # which planted problems were flagged
```

Sanitizer (one request per document, no tools), then sentinel, reconciliation and treasury. They use `claude-opus-5-6` with server-side fallback. Claude's code runs in Anthropic's sandbox and reaches the ledger only through tools this machine runs, so record data leaves the machine and may be kept for up to 30 days. Each run writes its transcript and report to `data/runs/`.

## MCP servers

`.mcp.json` registers `bank-feed-mcp` (bank lines, payouts) and `erp-ledger-mcp` (accounts, invoices, documents, proposals, flags, forecast) for Claude Code started in this folder, once `make mcp` has installed them and `make up` is running. They can propose but not approve.

## Keep away from agents

- `data/approvers.json`: anyone who can read it can approve.
- `data/answer_key.json` and the generator code: they reveal the planted problems.
- The database owner password in `compose.yaml`: it can switch every protection off.

Design and plans: [docs/superpowers/](docs/superpowers/).
