SVC = services/core-ledger

.PHONY: db up test reset

db:
	docker compose up -d --wait db

up: db
	cd $(SVC) && uv run alembic upgrade head && uv run python -m core_ledger.seed && uv run uvicorn core_ledger.api:app --factory --host 127.0.0.1 --port 8000

test: db
	cd $(SVC) && uv run pytest

# Deletes the local demo database.
reset:
	docker compose down -v
