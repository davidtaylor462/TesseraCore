# TesseraCore

Treasury, reconciliation and a deterministic financial control plane. Local demo: no real money or bank connections.

Phase 1 is built: an immutable double-entry ledger, its API, and messy synthetic data.

Needs Docker, [uv](https://docs.astral.sh/uv/) and make.

```bash
make up      # start Postgres, migrate, seed, serve on http://127.0.0.1:8000 (docs at /docs)
make test    # run the tests
make reset   # delete the local database
curl -s localhost:8000/accounts/1/balance
```

Postgres listens on host port 5439. The app connects as `tessera_app`, which cannot edit ledger rows or disable the protections; only migrations use the owner role. The API has no login and no approval gate yet (Phase 2), so keep it on 127.0.0.1.

`data/answer_key.json` lists the planted problems. Never give agents access to it.

Design and plans: [docs/superpowers/](docs/superpowers/).
