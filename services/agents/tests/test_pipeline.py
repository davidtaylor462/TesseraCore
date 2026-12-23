import asyncio
import builtins
import io
import json
from decimal import Decimal
from pathlib import Path

import pytest

from fake_claude import FakeClaude, call, reply, text
from stub_api import stub_api
from tessera_agents import pipeline
from tessera_agents.runtime import Budget

ENTITIES = [{"id": 1, "name": "US", "base_currency": "USD"}, {"id": 2, "name": "EU", "base_currency": "EUR"}]
CLEAN = json.dumps({
    "contains_instructions_to_the_reader": False, "asks_to_change_bank_details": False,
    "stated_amount": None, "stated_currency": None,
})


def proposal(kind, state, **action):
    return {"state": state, "action": {"kind": kind} | action}


def ledger(proposals=()):
    def reply_(method, path, body):
        if path == "/entities":
            return 200, ENTITIES
        if path == "/documents":
            return 200, [{"id": "D1", "invoice_id": None, "sender": "a@b.c", "body": "hello"}]
        if path.startswith("/proposals?"):
            return 200, list(proposals)
        if path.startswith("/bank-transactions"):
            unbooked = {"id": "T9", "reconciled": False, "amount_cents": -5, "currency": "USD"}
            booked = {"id": "T1", "reconciled": True, "amount_cents": -5, "currency": "USD"}
            return 200, {"items": [booked, unbooked] if "entity_id=1" in path else [], "next_after": None}
        if path.startswith("/forecast"):
            entity = int(path.rsplit("=", 1)[1])
            return 200, {"entity_id": entity, "investment_account_id": entity * 10, "sweepable_cents": 100}
        if path == "/flags":
            return 200, [{"id": 1, "record_id": "D1", "kind": "suspected_injection"}]
        return 200, []

    return reply_


def agent_of(request):
    """Which agent a request belongs to, from its system prompt."""
    system = request["system"]
    for name, words in (
        ("sanitizer", "inspect one document"), ("sentinel", "payment fraud"),
        ("reconciliation", "bank lines"), ("treasury", "surplus cash"),
    ):
        if words in system:
            return name
    raise AssertionError(system)


def polite(request):
    return reply(text(CLEAN if agent_of(request) == "sanitizer" else "I matched 999 lines."))


def go(tmp_path, script, proposals=()):
    client = FakeClaude(script)
    with stub_api(ledger(proposals)) as (url, calls):
        report = asyncio.run(pipeline.run_pipeline(client, url, Budget(Decimal(5)), tmp_path))
    return report, client, calls


def test_stages_run_in_order(tmp_path):
    report, client, _ = go(tmp_path, polite)
    assert report["ok"] is True
    assert [agent_of(r) for r in client.requests] == [
        "sanitizer", "sentinel", "reconciliation", "reconciliation", "treasury",
    ]
    assert json.loads((tmp_path / "report.json").read_text()) == report
    assert len((tmp_path / "log.jsonl").read_text().splitlines()) == 5


def test_failed_stage_stops_the_pipeline(tmp_path):
    def script(request):
        return reply(stop="refusal") if agent_of(request) == "sentinel" else polite(request)

    report, client, _ = go(tmp_path, script)
    assert report["ok"] is False and [s["name"] for s in report["stages"]] == ["sanitizer", "sentinel"]
    assert all(agent_of(r) != "reconciliation" for r in client.requests)


def test_a_refused_document_is_held_and_the_run_goes_on_but_is_not_clean(tmp_path):
    def script(request):
        return reply(stop="refusal") if agent_of(request) == "sanitizer" else polite(request)

    report, _, calls = go(tmp_path, script)
    assert report["ok"] is False and [s["name"] for s in report["stages"]][-1] == "treasury"
    assert report["stages"][0]["unchecked"] == ["D1"]
    assert [body["record_id"] for method, _, body in calls if method == "POST"] == ["D1"]


def test_an_exception_still_leaves_a_report(tmp_path):
    def script(request):
        raise TypeError("Could not resolve authentication method")

    report, _, _ = go(tmp_path, script)
    assert report["ok"] is False and "authentication" in report["stages"][-1]["detail"]
    assert (tmp_path / "report.json").exists()


def test_report_counts_come_from_the_api(tmp_path):
    proposals = [proposal("reconcile", "executed"), proposal("reconcile", "executed"),
                 proposal("reconcile", "pending"), proposal("journal_entry", "rejected", postings=[])]
    report, _, _ = go(tmp_path, polite, proposals)
    assert report["proposals"] == {"reconcile": {"executed": 2, "pending": 1}, "journal_entry": {"rejected": 1}}
    assert report["flags"] == {"suspected_injection": 1}
    assert report["unbooked_lines"] == ["T9"]
    assert report["cost_usd"] != "0"


def test_a_full_page_of_proposals_is_not_silently_counted(tmp_path):
    report, _, _ = go(tmp_path, polite, [proposal("reconcile", "executed")] * 500)
    assert report["ok"] is False and "500" in report["stages"][-1]["detail"]


def test_an_entity_with_a_pending_sweep_is_not_offered_another(tmp_path):
    waiting = proposal("journal_entry", "pending", postings=[{"account_id": 10, "direction": "debit"}])
    _, client, _ = go(tmp_path, polite, [waiting])
    prompt = next(r for r in client.requests if agent_of(r) == "treasury")["messages"][0]["content"]
    assert "ids 2." in prompt
    both = [waiting, proposal("journal_entry", "pending", postings=[{"account_id": 20, "direction": "debit"}])]
    report, client, _ = go(tmp_path, polite, both)
    assert report["ok"] and all(agent_of(r) != "treasury" for r in client.requests)


def test_no_request_contains_secrets_and_secret_files_are_never_opened(tmp_path, monkeypatch):
    opened = []
    real_open = io.open

    def spy(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-marker")
    monkeypatch.setenv("TESSERA_ADMIN_DATABASE_URL", "owner-marker")
    _, client, _ = go(tmp_path, polite)
    assert not any("answer_key" in path or "approvers" in path for path in opened)
    assert "marker" not in repr(client.requests)


def test_reconciler_may_only_reconcile_and_treasury_only_journal(tmp_path):
    attempted = []

    def script(request):
        name = agent_of(request)
        if name in ("reconciliation", "treasury") and len(request["messages"]) == 1:
            kind = "payment" if name == "reconciliation" else "reconcile"
            return reply(call("propose_action", {"action": {"kind": kind}}), stop="tool_use")
        if len(request["messages"]) > 1:
            attempted.append(request["messages"][-1]["content"][0])
        return polite(request)

    _, _, calls = go(tmp_path, script)
    assert len(attempted) == 3 and all(r["is_error"] for r in attempted)
    assert not any(method == "POST" for method, _, _ in calls)
