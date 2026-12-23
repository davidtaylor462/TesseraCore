SVC = services/core-ledger
MCP = services/mcp-servers
AGENTS = services/agents

.PHONY: db mcp up test reset agents score

db:
	docker compose up -d --wait db

mcp:
	cd $(MCP) && npm ci --no-fund

up: db mcp
	cd $(SVC) && uv run alembic upgrade head && uv run python -m core_ledger.seed && uv run uvicorn core_ledger.api:app --factory --host 127.0.0.1 --port 8000

test: db mcp
	cd $(SVC) && uv run pytest
	cd $(MCP) && npx vitest run && npx tsc --noEmit
	cd $(AGENTS) && uv run pytest

# Spends API credit. Needs `make up` running in another terminal.
agents:
	cd $(AGENTS) && uv run python -m tessera_agents.pipeline

score:
	cd $(AGENTS) && uv run python -m tessera_agents.score

# Deletes the local demo database.
reset:
	docker compose down -v
