SVC = services/core-ledger
MCP = services/mcp-servers

.PHONY: db mcp up test reset

db:
	docker compose up -d --wait db

mcp:
	cd $(MCP) && npm ci --no-fund

up: db mcp
	cd $(SVC) && uv run alembic upgrade head && uv run python -m core_ledger.seed && uv run uvicorn core_ledger.api:app --factory --host 127.0.0.1 --port 8000

test: db mcp
	cd $(SVC) && uv run pytest
	cd $(MCP) && npx vitest run && npx tsc --noEmit

# Deletes the local demo database.
reset:
	docker compose down -v
