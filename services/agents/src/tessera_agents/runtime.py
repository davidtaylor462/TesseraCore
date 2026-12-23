"""One Claude conversation, run by hand: budget, audit log, container and stop-reason rules.

Claude's code runs in Anthropic's sandbox. When it calls a tool, the API pauses and we run the tool
here, so the sandbox can reach nothing except the tools we offer.
"""
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

MODEL = "claude-opus-5-6"
MAX_TOKENS = 32_000
# USD per million tokens. A request served by a fallback model may be priced differently.
PRICES = {
    "input_tokens": Decimal("4"),
    "output_tokens": Decimal("20"),
    "cache_read_input_tokens": Decimal("0.20"),
    "cache_creation_input_tokens": Decimal("5"),
}

Execute = Callable[[str, dict], Awaitable[tuple[str, bool]]]


class BudgetExceeded(Exception):
    pass


class Budget:
    """Shared by every agent in a run."""

    def __init__(self, max_usd: Decimal):
        self.max_usd, self.spent = max_usd, Decimal(0)

    def check(self) -> None:
        if self.spent >= self.max_usd:
            raise BudgetExceeded(f"spent ${self.spent:.4f} of ${self.max_usd}")

    def add(self, usage) -> None:
        self.spent += sum((getattr(usage, f, None) or 0) * price for f, price in PRICES.items()) / 1_000_000
        self.check()


@dataclass(frozen=True)
class AgentSpec:
    name: str
    system: str
    effort: Literal["low", "medium", "high"]
    tools: list[dict]
    output_model: type[BaseModel] | None = None
    max_turns: int = 20


@dataclass(frozen=True)
class RunResult:
    ok: bool
    stop_reason: str
    text: str
    parsed: BaseModel | None
    turns: int


@dataclass(frozen=True)
class StageReport:
    name: str
    ok: bool
    detail: str
    unchecked: tuple[str, ...] = ()  # records nobody managed to look at
    stops: bool = True  # when not ok: whether later stages must not run


def _request(spec: AgentSpec, messages: list, container: str | None) -> dict:
    output_config = {"effort": spec.effort}
    if spec.output_model:
        output_config["format"] = {"type": "json_schema", "schema": spec.output_model.model_json_schema()}
    request = {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": spec.system,
        "messages": messages,
        "thinking": {"type": "adaptive", "display": "summarized"},
        "output_config": output_config,
        "cache_control": {"type": "ephemeral"},
        "betas": ["server-side-fallback-2026-07-01"],
        "fallbacks": "default",
    }
    if spec.tools:
        # Server tools are declared by `type`; ours are the ones with a schema.
        request["tools"] = [t | {"eager_input_streaming": True} if "input_schema" in t else t for t in spec.tools]
    if container:
        request["container"] = container
    return request


def _log(path: Path, agent: str, response) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as log:
        log.write(json.dumps({
            "agent": agent,
            "model": response.model,
            "stop_reason": response.stop_reason,
            "content": [b.model_dump(mode="json") for b in response.content],
            "usage": response.usage.model_dump(mode="json"),
        }) + "\n")


async def run(client, spec: AgentSpec, prompt: str, execute: Execute, budget: Budget, log: Path) -> RunResult:
    """API errors are not caught: a bad key or an outage should stop the whole run."""
    messages: list = [{"role": "user", "content": prompt}]
    container, turns = None, 0

    def end(stop_reason: str, text: str = "", parsed: BaseModel | None = None) -> RunResult:
        return RunResult(stop_reason == "end_turn", stop_reason, text, parsed, turns)

    while turns < spec.max_turns:
        try:
            budget.check()
            async with client.beta.messages.stream(**_request(spec, messages, container)) as stream:
                response = await stream.get_final_message()
            turns += 1
            _log(log, spec.name, response)
            budget.add(response.usage)
        except BudgetExceeded:
            return end("budget")
        except ValueError:  # the SDK could not parse a tool input
            return end("invalid_tool_json")

        if response.container:
            container = response.container.id
        messages.append({"role": "assistant", "content": response.content})
        text = next((b.text for b in reversed(response.content) if b.type == "text"), "")

        if response.stop_reason == "pause_turn":
            continue
        if response.stop_reason == "end_turn":
            if not spec.output_model:
                return end("end_turn", text)
            try:
                return end("end_turn", text, spec.output_model.model_validate_json(text))
            except ValidationError:
                return end("invalid_output", text)
        if response.stop_reason != "tool_use":
            return end(str(response.stop_reason), text)  # refusal, cut off and the like: run nothing
        if turns == spec.max_turns:
            break

        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            content, failed = await execute(block.name, block.input)
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": failed})
        # Nothing but results: the API rejects anything else while code is waiting for them.
        messages.append({"role": "user", "content": results})
    return end("max_turns")
