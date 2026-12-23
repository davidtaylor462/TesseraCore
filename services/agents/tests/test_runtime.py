import asyncio
import inspect
import json
from decimal import Decimal

import pytest
from anthropic import AsyncAnthropic
from pydantic import BaseModel, ConfigDict

from fake_claude import FakeClaude, call, reply, text
from tessera_agents.runtime import AgentSpec, Budget, run

TOOL = {"name": "look", "description": "d", "input_schema": {"type": "object"},
        "allowed_callers": ["code_execution_20260120"]}
SPEC = AgentSpec(name="t", system="s", effort="medium", tools=[TOOL], max_turns=5)


class Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool


def go(tmp_path, script, spec=SPEC, budget=None, result="done"):
    client, calls = FakeClaude(script), []

    async def execute(name, input):
        calls.append((name, input))
        return result, False

    out = asyncio.run(run(client, spec, "go", execute, budget or Budget(Decimal(5)), tmp_path / "log.jsonl"))
    return out, client, calls


def test_request_has_model_thinking_effort_and_fallbacks(tmp_path):
    _, client, _ = go(tmp_path, [reply(text("hi"))])
    request = client.requests[0]
    assert request["model"] == "claude-opus-5-6"
    assert request["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert request["output_config"] == {"effort": "medium"}
    assert request["betas"] == ["server-side-fallback-2026-07-01"] and request["fallbacks"] == "default"
    assert "tool_choice" not in request
    assert request["tools"][0]["eager_input_streaming"] is True and "strict" not in request["tools"][0]


def test_request_matches_the_installed_sdk(tmp_path):
    spec = AgentSpec(name="t", system="s", effort="low", tools=[TOOL], output_model=Verdict)
    _, client, _ = go(tmp_path, [reply(text('{"ok": true}'), container="c1")], spec)
    method = AsyncAnthropic(api_key="not-a-key").beta.messages.stream
    inspect.signature(method).bind(**client.requests[0] | {"container": "c1"})


def test_tool_results_are_the_only_blocks_returned(tmp_path):
    script = [reply(text("looking"), call("look", {"a": 1}, "t1"), call("look", {"a": 2}, "t2"), stop="tool_use"),
              reply(text("end"))]
    out, client, calls = go(tmp_path, script)
    assert (out.ok, out.text, out.turns) == (True, "end", 2) and calls == [("look", {"a": 1}), ("look", {"a": 2})]
    last = client.requests[1]["messages"][-1]
    assert last["role"] == "user" and [b["type"] for b in last["content"]] == ["tool_result", "tool_result"]
    assert [b["tool_use_id"] for b in last["content"]] == ["t1", "t2"]
    assert client.requests[1]["messages"][1]["content"] == script[0].content


def test_container_id_is_sent_back(tmp_path):
    script = [reply(call("look", {}), stop="tool_use", container="c-9"), reply(text("end"))]
    _, client, _ = go(tmp_path, script)
    assert "container" not in client.requests[0] and client.requests[1]["container"] == "c-9"


def test_pause_turn_resumes(tmp_path):
    out, client, _ = go(tmp_path, [reply(text("..."), stop="pause_turn"), reply(text("end"))])
    assert out.ok and [m["role"] for m in client.requests[1]["messages"]] == ["user", "assistant"]


@pytest.mark.parametrize("stop", ["refusal", "max_tokens", "schema_enforcement_failed", "server_timeout"])
def test_bad_stop_runs_no_tool(tmp_path, stop):
    out, client, calls = go(tmp_path, [reply(call("look", {}), stop=stop)])
    assert (out.ok, out.stop_reason, calls, len(client.requests)) == (False, stop, [], 1)


def test_over_budget_stops_before_next_request(tmp_path):
    budget = Budget(Decimal("0.001"))  # 100 in and 50 out is $0.0014
    out, client, calls = go(tmp_path, [reply(call("look", {}), stop="tool_use")], budget=budget)
    assert (out.ok, out.stop_reason, calls) == (False, "budget", [])
    out, client, _ = go(tmp_path, [], budget=budget)
    assert (out.stop_reason, client.requests) == ("budget", [])


def test_budget_prices_cache_reads_and_writes():
    class Usage:
        input_tokens, output_tokens = 1_000_000, 1_000_000
        cache_read_input_tokens, cache_creation_input_tokens = 1_000_000, 1_000_000

    budget = Budget(Decimal(100))
    budget.add(Usage())
    assert budget.spent == Decimal("29.20")


def test_turn_limit_is_not_ok(tmp_path):
    again = lambda request: reply(call("look", {}), stop="tool_use")
    out, client, calls = go(tmp_path, again)
    assert (out.ok, out.stop_reason, len(client.requests), len(calls)) == (False, "max_turns", 5, 4)


def test_structured_output_is_parsed_or_fails(tmp_path):
    spec = AgentSpec(name="t", system="s", effort="low", tools=[], output_model=Verdict)
    out, client, _ = go(tmp_path, [reply(text('{"ok": true}'))], spec)
    assert out.parsed == Verdict(ok=True) and "tools" not in client.requests[0]
    schema = client.requests[0]["output_config"]["format"]["schema"]
    assert schema["additionalProperties"] is False and schema["required"] == ["ok"]
    out, _, _ = go(tmp_path, [reply(text("sure!"))], spec)
    assert (out.ok, out.stop_reason, out.parsed) == (False, "invalid_output", None)


def test_log_has_one_line_per_response(tmp_path):
    go(tmp_path, [reply(call("look", {}), stop="tool_use"), reply(text("end"))])
    lines = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert [(x["agent"], x["stop_reason"]) for x in lines] == [("t", "tool_use"), ("t", "end_turn")]
