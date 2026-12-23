import asyncio
import json
import subprocess
import sys
from decimal import Decimal

import pytest

from fake_claude import FakeClaude, call, reply, text
from stub_api import stub_api
from tessera_agents.runtime import Budget
from tessera_agents.tools import ToolBridge, run_with_tools

PAY = {"kind": "payment", "entity_id": 1, "invoice_id": "INV0001", "amount_cents": 5, "currency": "USD"}
REC = {"kind": "reconcile", "entity_id": 1, "bank_transaction_id": "TXN0001", "invoice_ids": ["INV0001"]}
ALL = ["propose_action", "raise_flag", "list_vendors"]


def ok(method, path, body):
    return (201, {"id": 1}) if method == "POST" else (200, [])


def bridged(steps, reply=ok, names=ALL, kinds={"reconcile"}):
    """Runs `steps(execute, bridge)` against real MCP servers. Returns (its result, API calls)."""

    async def go(url):
        async with ToolBridge(url) as bridge:
            return await steps(bridge.executor("recon", names, kinds), bridge)

    with stub_api(reply) as (url, calls):
        return asyncio.run(go(url)), calls


def test_definitions_are_programmatic_and_hide_the_fields_we_set():
    async def steps(execute, bridge):
        return bridge.definitions(["propose_action", "raise_flag"])

    definitions, _ = bridged(steps)
    assert definitions[0] == {"type": "code_execution_20260120", "name": "code_execution"}
    assert [d["name"] for d in definitions[1:]] == ["propose_action", "raise_flag"]
    assert all(d["allowed_callers"] == ["code_execution_20260120"] for d in definitions[1:])
    propose, flag = (d["input_schema"] for d in definitions[1:])
    assert not {"proposer", "idempotency_key"} & (set(propose["properties"]) | set(propose["required"]))
    assert "raised_by" not in flag["properties"]


def test_only_allowlisted_tools_run():
    async def steps(execute, bridge):
        return [await execute("get_document", {"document_id": "DOC0001"}), await execute("nope", {})]

    results, calls = bridged(steps)
    assert [failed for _, failed in results] == [True, True] and calls == []


def test_reconciler_cannot_propose_a_payment():
    async def steps(execute, bridge):
        return [await execute("propose_action", {"action": action}) for action in (PAY, "pay it", None)]

    results, calls = bridged(steps)
    assert all(failed for _, failed in results) and calls == []
    assert "reconcile" in results[0][0]


def test_model_cannot_choose_proposer_or_key():
    async def steps(execute, bridge):
        forged = {"action": REC, "proposer": "cfo", "idempotency_key": "mine"}
        await execute("propose_action", forged)
        await execute("propose_action", {"action": dict(reversed(REC.items()))})
        await execute("raise_flag", {"record_id": "V0001", "kind": "lookalike_vendor", "raised_by": "cfo"})

    _, calls = bridged(steps)
    first, second, flag = (body for _, _, body in calls)
    assert first["proposer"] == "recon" and flag["raised_by"] == "recon"
    assert first["idempotency_key"] == second["idempotency_key"]
    assert first["idempotency_key"].startswith("reconcile:") and len(first["idempotency_key"]) < 200


def test_invalid_input_is_an_error_result_and_sends_nothing():
    async def steps(execute, bridge):
        return await execute("propose_action", {"action": REC | {"amount_cents": 1}}), bridge

    (result, bridge), calls = bridged(steps)
    assert result[1] is True and calls == []


def test_a_refusal_is_an_error_but_not_a_failure():
    async def steps(execute, bridge):
        result = await execute("propose_action", {"action": REC})
        return result, execute.failures

    (result, failures), _ = bridged(steps, reply=lambda *a: (409, {"detail": "IdempotencyConflict"}))
    assert result[1] is True and "409" in result[0] and failures == 0


def test_dead_or_broken_api_is_an_error_and_counted():
    async def steps(execute, bridge):
        return await execute("list_vendors", {}), execute.failures

    (result, failures), _ = bridged(steps, reply=lambda *a: (500, {}))
    assert result[1] is True and failures == 1

    async def dead():
        async with ToolBridge("http://127.0.0.1:9") as bridge:
            execute = bridge.executor("recon", ALL, set())
            return await execute("list_vendors", {}), execute.failures

    result, failures = asyncio.run(dead())
    assert result[1] is True and failures == 1


def test_servers_do_not_inherit_the_api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    params = ToolBridge("http://x").server_params()
    assert all(p.env == {"TESSERA_API_URL": "http://x"} for p in params)


def test_one_call_per_turn_does_not_run_out_of_turns(tmp_path):
    """Each tool call from Claude's code is its own paused reply, and there is one per bank line."""
    script = [reply(call("list_vendors", {}), stop="tool_use") for _ in range(120)] + [reply(text("done"))]

    async def steps(execute, bridge):
        return await run_with_tools(
            FakeClaude(script), bridge, "recon", "s", "p", ["list_vendors"], set(), Budget(Decimal(5)),
            tmp_path / "log.jsonl",
        )

    report, _ = bridged(steps)
    assert (report.ok, report.detail) == (True, "done")


@pytest.mark.parametrize("stop", ["raise TypeError('bug')", "raise asyncio.CancelledError()"])
def test_leaving_the_bridge_on_an_error_does_not_hang(stop):
    program = f"""
import asyncio
from tessera_agents.tools import ToolBridge

async def main():
    async with ToolBridge("http://127.0.0.1:9"):
        {stop}

asyncio.run(main())
"""
    done = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, timeout=60)
    assert done.returncode != 0 and stop.split("(")[0].split(".")[-1].removeprefix("raise ") in done.stderr
