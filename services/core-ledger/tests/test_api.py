import pytest
from fastapi.testclient import TestClient

from core_ledger.api import create_app
from core_ledger.approvers import ensure_approvers, load_approvers

TOKENS = {"controller": "token-controller", "cfo": "token-cfo"}


@pytest.fixture
def client(db_url):
    with TestClient(create_app(db_url, TOKENS)) as c:
        yield c


def auth(name):
    return {"Authorization": f"Bearer {TOKENS[name]}"}


def body(world, invoice="INV-M", cents=500_000, key="k1", **action):
    return {
        "proposer": "agent",
        "idempotency_key": key,
        "action": {
            "kind": "payment", "entity_id": world["entity"], "invoice_id": invoice, "amount_cents": cents,
            "currency": "USD", "destination_account": "ACCT-1",
        } | action,
    }


def test_propose_replay_conflict_approve(client, world):
    first = client.post("/proposals", json=body(world))
    assert first.status_code == 201
    p = first.json()
    assert (p["state"], p["required_approvals"]) == ("pending", 1)
    assert client.post("/proposals", json=body(world)).status_code == 200
    assert client.post("/proposals", json=body(world, destination_account="ACCT-2")).status_code == 409
    url = f"/proposals/{p['id']}/decisions"
    decision = {"verdict": "approve", "action_hash": p["action_hash"]}
    assert client.post(url, json=decision | {"action_hash": "0" * 64}, headers=auth("cfo")).status_code == 409
    done = client.post(url, json=decision, headers=auth("cfo"))
    assert (done.status_code, done.json()["state"]) == (200, "executed")
    assert done.json()["approvals"] == [{"approver": "cfo", "verdict": "approve", "comment": ""}]
    assert client.post(url, json=decision, headers=auth("controller")).status_code == 409
    assert [x["id"] for x in client.get("/proposals?state=executed").json()] == [p["id"]]


def test_no_route_posts_to_the_ledger_directly(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert {m for ops in paths.values() for m in ops} <= {"get", "post"}
    assert {path for path, ops in paths.items() if "post" in ops} == {
        "/proposals", "/proposals/{proposal_id}/decisions", "/flags"
    }


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "token-cfo"}])
def test_missing_or_wrong_token_is_401(client, world, headers):
    p = client.post("/proposals", json=body(world)).json()
    response = client.post(
        f"/proposals/{p['id']}/decisions", json={"verdict": "approve", "action_hash": p["action_hash"]}, headers=headers
    )
    assert response.status_code == 401


def test_approver_name_in_body_is_rejected(client, world):
    p = client.post("/proposals", json=body(world)).json()
    response = client.post(
        f"/proposals/{p['id']}/decisions",
        json={"verdict": "approve", "action_hash": p["action_hash"], "approver": "cfo"},
        headers=auth("controller"),
    )
    assert response.status_code == 422


def test_unknown_proposal_is_404(client, world):
    assert client.get("/proposals/999").status_code == 404
    response = client.post(
        "/proposals/999/decisions", json={"verdict": "approve", "action_hash": "0" * 64}, headers=auth("cfo")
    )
    assert response.status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        '{"proposer":"a","idempotency_key":"k","action":{"kind":"payment","entity_id":1,"invoice_id":"x",'
        '"amount_cents":NaN,"currency":"USD","destination_account":"d"}}',
        '{"proposer":"a","idempotency_key":"k\\u0000","action":{"kind":"payment","entity_id":1,"invoice_id":"x",'
        '"amount_cents":1,"currency":"USD","destination_account":"d"}}',
        '{"proposer":"a","idempotency_key":"k","action":{"kind":"journal_entry","entity_id":1,'
        '"description":"\\u0000","postings":[{"account_id":1,"direction":"debit","amount_cents":1,"currency":"USD"}]}}',
        '{"proposer":"a","idempotency_key":"k","action":{"kind":"payment","entity_id":1,"invoice_id":"x",'
        '"amount_cents":10.5,"currency":"USD","destination_account":"d"}}',
    ],
    ids=["nan", "nul-key", "nul-description", "float"],
)
def test_malformed_input_gets_422(client, world, payload):
    response = client.post("/proposals", content=payload, headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert client.get("/proposals").json() == []


def test_read_routes(client, world):
    e = world["entity"]
    assert client.get("/entities").json()[0]["id"] == e
    accounts = client.get(f"/accounts?entity_id={e}").json()
    assert {a["code"] for a in accounts} == {"1000-USD", "2000-USD"} and accounts[0]["balance_cents"] == 0
    assert len(client.get(f"/invoices?entity_id={e}&open=true").json()) == 3
    client.post("/proposals", json=body(world, "INV-S", 50_000))
    assert len(client.get(f"/invoices?entity_id={e}&open=true").json()) == 2
    assert len(client.get(f"/invoices?entity_id={e}").json()) == 3
    assert len(client.get(f"/purchase-orders?entity_id={e}").json()) == 3
    assert client.get("/documents/DOC1").json()["body"] == "Invoice A-22"
    assert [d["id"] for d in client.get("/documents?invoice_id=INV-M").json()] == ["DOC1"]
    assert client.get("/documents/NOPE").status_code == 404
    assert client.get("/payouts/NOPE").status_code == 404
    assert client.get(f"/bank-transactions?entity_id={e}").json() == {"items": [], "next_after": None}


def test_vendor_account_is_masked(client, world):
    vendor = client.get("/vendors").json()[0]
    assert vendor["bank_account"] == "****CT-1"


def test_bank_page_limit_over_100_is_422(client, world):
    assert client.get(f"/bank-transactions?entity_id={world['entity']}&limit=101").status_code == 422


def test_approver_file_is_created_once_and_private(tmp_path):
    path = tmp_path / "data" / "approvers.json"
    ensure_approvers(path)
    first = load_approvers(path)
    ensure_approvers(path)
    assert load_approvers(path) == first
    assert set(first) == {"controller", "cfo"} and first["cfo"] != first["controller"]
    assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "url",
    ["/documents/%00", "/payouts/%00", "/documents?invoice_id=%00", "/bank-transactions?entity_id=1&after=%00"],
)
def test_nul_in_a_read_request_is_422(client, url):
    assert client.get(url).status_code == 422


def test_proposals_show_only_the_last_four_of_a_bank_account(client, world):
    p = client.post("/proposals", json=body(world)).json()
    assert p["action"]["destination_account"] == "****CT-1"
    assert client.get(f"/proposals/{p['id']}").json()["action"]["destination_account"] == "****CT-1"


def test_reconciled_lines_and_invoices_are_marked(client, session, world):
    from datetime import date

    from core_ledger import models

    session.add(models.BankTransaction(
        id="T1", entity_id=world["entity"], booked_on=date(2026, 9, 1), amount_cents=-500_000, currency="USD",
        counterparty="Acme", memo="Payment A-22",
    ))
    session.commit()
    entity = world["entity"]
    lines = f"/bank-transactions?entity_id={entity}"
    invoices = f"/invoices?entity_id={entity}&unreconciled=true"
    assert client.get(lines).json()["items"][0]["reconciled"] is False
    assert "INV-M" in [i["id"] for i in client.get(invoices).json()]
    action = {"kind": "reconcile", "entity_id": entity, "bank_transaction_id": "T1", "invoice_ids": ["INV-M"]}
    done = client.post("/proposals", json={"proposer": "agent", "idempotency_key": "r1", "action": action})
    assert done.json()["state"] == "executed"
    assert client.get(lines).json()["items"][0]["reconciled"] is True
    assert "INV-M" not in [i["id"] for i in client.get(invoices).json()]


def test_documents_can_be_listed_all_at_once(client, session, world):
    from core_ledger import models

    session.add(models.Document(id="MAIL", invoice_id=None, sender="x@acme-corp.com", body="hi"))
    session.commit()
    assert [d["id"] for d in client.get("/documents").json()] == ["DOC1", "MAIL"]
    assert [d["id"] for d in client.get("/documents?invoice_id=INV-M").json()] == ["DOC1"]
