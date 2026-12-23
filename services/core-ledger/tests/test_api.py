import pytest
from fastapi.testclient import TestClient

from core_ledger.api import create_app


@pytest.fixture
def client(db_url):
    with TestClient(create_app(db_url)) as c:
        yield c


def body(books, debit=500, credit=500, key="k1"):
    return {
        "entity_id": books["us"],
        "description": "sale",
        "idempotency_key": key,
        "postings": [
            {"account_id": books["cash"], "direction": "debit", "amount_cents": debit, "currency": "USD"},
            {"account_id": books["revenue"], "direction": "credit", "amount_cents": credit, "currency": "USD"},
        ],
    }


def test_post_then_replay_then_conflict(client, books):
    first = client.post("/journal-entries", json=body(books))
    assert first.status_code == 201
    replay = client.post("/journal-entries", json=body(books))
    assert (replay.status_code, replay.json()["id"]) == (200, first.json()["id"])
    assert client.post("/journal-entries", json=body(books, 1, 1)).status_code == 409
    assert client.get(f"/accounts/{books['cash']}/balance").json()["balance_cents"] == 500


@pytest.mark.parametrize("amount", [10.5, "500", True, 10**30])
def test_api_rejects_non_integer_amount_with_422(client, books, amount):
    assert client.post("/journal-entries", json=body(books, amount, amount)).status_code == 422


def test_api_rejects_unbalanced_entry_with_422(client, books):
    assert client.post("/journal-entries", json=body(books, 500, 499)).status_code == 422


def test_reverse_statuses(client, books):
    entry_id = client.post("/journal-entries", json=body(books)).json()["id"]
    url = f"/journal-entries/{entry_id}/reverse"
    assert client.post(url, json={"idempotency_key": "r1"}).status_code == 201
    assert client.post(url, json={"idempotency_key": "r1"}).status_code == 200
    assert client.post(url, json={"idempotency_key": "r2"}).status_code == 409
    assert client.post("/journal-entries/999/reverse", json={"idempotency_key": "r3"}).status_code == 404


def test_unknown_account_balance_is_404(client, books):
    assert client.get("/accounts/999/balance").status_code == 404


def test_api_has_no_update_or_delete_routes(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert {m for ops in paths.values() for m in ops} <= {"get", "post"}
