SVC = services/core-ledger
MCP = services/mcp-servers
AGENTS = services/agents
WEB = apps/web
export NEXT_TELEMETRY_DISABLED = 1

.PHONY: db mcp up test reset agents score queue web demo web-deps

db:
	docker compose up -d --wait db

mcp:
	cd $(MCP) && npm ci --no-fund

up: db mcp
	cd $(SVC) && uv run alembic upgrade head && uv run python -m core_ledger.seed && uv run uvicorn core_ledger.api:app --factory --host 127.0.0.1 --port 8000

test: db mcp web-deps
	cd $(SVC) && uv run pytest
	cd $(MCP) && npx vitest run && npx tsc --noEmit
	cd $(AGENTS) && uv run pytest
	cd $(WEB) && npx vitest run && npx tsc --noEmit

web-deps:
	cd $(WEB) && npm ci --no-fund

# The control room on http://127.0.0.1:3000, against an API already running on port 8000.
web: web-deps
	cd $(WEB) && npm run build && npm start

# Database, scripted queue, API and control room in one go. Ctrl-C stops both servers. No Claude.
demo: queue web-deps
	cd $(WEB) && npm run build
	cd $(SVC) && { uv run uvicorn core_ledger.api:app --factory --host 127.0.0.1 --port 8000 & api=$$!; \
	  trap 'kill $$api 2>/dev/null' EXIT INT TERM; cd ../../$(WEB) && npm start; }

# Spends API credit. Needs `make up` running in another terminal.
agents:
	cd $(AGENTS) && uv run python -m tessera_agents.pipeline

score:
	cd $(AGENTS) && uv run python -m tessera_agents.score

# Fills the approval queue from a plain script. No Claude.
queue: db
	cd $(SVC) && uv run alembic upgrade head && uv run python -m core_ledger.seed && uv run python -m core_ledger.demo_queue

# Deletes the local demo database.
reset:
	docker compose down -v
