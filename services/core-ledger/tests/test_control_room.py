"""The reads the control room screen is built on."""
from datetime import date

from sqlalchemy import select

from core_ledger import models
from test_api import auth, body, client  # noqa: F401  (fixture)


def bank_line(session, world, id="T1", cents=-500_000, memo="Payment A-22"):
    session.add(models.BankTransaction(
        id=id, entity_id=world["entity"], booked_on=date(2026, 9, 10), amount_cents=cents, currency="USD",
        counterparty="Acme", memo=memo,
    ))
    session.commit()


def reconcile_body(world, line="T1"):
    action = {"kind": "reconcile", "entity_id": world["entity"], "bank_transaction_id": line, "invoice_ids": ["INV-M"]}
    return {"proposer": "agent", "idempotency_key": line, "action": action}


def test_me_names_the_token_holder(client):
    assert client.get("/me", headers=auth("cfo")).json() == {"name": "cfo"}


def test_me_refuses_a_wrong_token(client):
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_overview_counts_come_from_the_ledger(client, session, world):
    bank_line(session, world)
    bank_line(session, world, "T2", 700, "Interest")
    client.post("/proposals", json=body(world, "INV-L", 3_000_000))  # T1 already paid INV-M
    client.post("/flags", json={"record_id": "T2", "kind": "amount_mismatch", "raised_by": "x"})
    seen = client.get("/overview").json()
    assert (seen["pending"], seen["flags"]) == (1, 1)
    [entity] = seen["entities"]
    assert (entity["name"], entity["currency"], entity["unbooked_lines"]) == ("US Co", "USD", 2)
    assert entity["bank_cash_cents"] == -499_300
    assert entity["ledger_cash"] == [{"currency": "USD", "balance_cents": 0}]


def test_evidence_for_a_reconciliation_holds_line_invoice_and_document(client, session, world):
    bank_line(session, world, memo="no reference")
    client.post("/flags", json={"record_id": "DOC1", "kind": "suspected_injection", "raised_by": "x"})
    p = client.post("/proposals", json=reconcile_body(world)).json()
    seen = client.get(f"/proposals/{p['id']}/evidence").json()
    assert [line["memo"] for line in seen["bank_lines"]] == ["no reference"]
    assert [(i["id"], i["number"]) for i in seen["invoices"]] == [("INV-M", "A-22")]
    assert [v["name"] for v in seen["vendors"]] == ["Acme"]
    assert [d["body"] for d in seen["documents"]] == ["Invoice A-22"]
    assert [f["record_id"] for f in seen["flags"]] == ["DOC1"]


def test_evidence_for_a_journal_names_its_accounts(client, session, world):
    cash, payable = session.scalars(select(models.Account.id).order_by(models.Account.id)).all()
    action = {"kind": "journal_entry", "entity_id": world["entity"], "description": "x", "postings": [
        {"account_id": a, "direction": d, "amount_cents": 5, "currency": "USD"}
        for a, d in ((cash, "debit"), (payable, "credit"))
    ]}
    p = client.post("/proposals", json={"proposer": "a", "idempotency_key": "j", "action": action}).json()
    seen = client.get(f"/proposals/{p['id']}/evidence").json()
    assert [a["code"] for a in seen["accounts"]] == ["1000-USD", "2000-USD"]


def test_evidence_never_shows_a_full_bank_account(client, world):
    p = client.post("/proposals", json=body(world, destination_account="ACCT-999888")).json()
    text = client.get(f"/proposals/{p['id']}/evidence").text
    assert "ACCT-1" not in text and "ACCT-999888" not in text and "****" in text


def test_evidence_for_unknown_proposal_is_404(client):
    assert client.get("/proposals/999/evidence").status_code == 404


def evidence_of(client, p):
    return client.get(f"/proposals/{p['id']}/evidence").json()


def test_a_pending_item_is_judged_again_when_it_is_read(client, world):
    p = client.post("/proposals", json=body(world)).json()
    client.post("/flags", json={"record_id": "DOC1", "kind": "bank_change_request", "raised_by": "x"})
    now = evidence_of(client, p)["now"]
    assert (p["required_approvals"], now["required_approvals"]) == (1, 2)
    assert {c["rule"]: c["result"] for c in now["checks"]}["agent_flag"] == "escalate"
    assert client.get(f"/proposals/{p['id']}").json()["required_approvals"] == 1  # reading changes nothing


def test_evidence_says_what_approving_will_post(client, session, world):
    bank_line(session, world, cents=-400_000, memo="no reference")
    p = client.post("/proposals", json=reconcile_body(world)).json()
    now = evidence_of(client, p)["now"]
    assert [(x["account"], x["direction"], x["amount_cents"], x["currency"]) for x in now["postings"]] == [
        ("2000-USD", "debit", 400_000, "USD"), ("1000-USD", "credit", 400_000, "USD"),
    ]
    assert now["settles"] == [
        {"invoice_id": "INV-M", "amount_cents": 400_000, "left_open_cents": 100_000, "currency": "USD"}
    ]
    assert evidence_of(client, p)["bank_lines"][0]["entity"] == "US Co"


def test_a_payment_shows_its_posting_and_a_decided_item_is_not_judged(client, world):
    p = client.post("/proposals", json=body(world)).json()
    now = evidence_of(client, p)["now"]
    assert [x["account"] for x in now["postings"]] == ["2000-USD", "1000-USD"]
    assert now["settles"][0]["left_open_cents"] == 0
    client.post(f"/proposals/{p['id']}/decisions", json={"verdict": "approve", "action_hash": p["action_hash"]},
                headers=auth("cfo"))
    assert evidence_of(client, p)["now"] is None
