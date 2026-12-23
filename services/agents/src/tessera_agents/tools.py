"""Offers MCP tools to Claude, with limits the model cannot change."""
import copy
import hashlib
import json
import re
from contextlib import AsyncExitStack
from pathlib import Path

from jsonschema import Draft202012Validator
from mcp import Client, StdioServerParameters

from tessera_agents.runtime import AgentSpec, Budget, StageReport, run

MCP_DIR = Path(__file__).resolve().parents[3] / "mcp-servers"
CALLER = "code_execution_20260120"
CODE_EXECUTION = {"type": CALLER, "name": "code_execution"}
# Every tool call from Claude's code is its own turn, and there is one per bank line. The budget is the real limit.
MAX_TURNS = 500
# Set by us on every call, so the model is neither asked for them nor believed.
OURS = ("proposer", "raised_by", "idempotency_key")


class ToolBridge:
    """Runs the two MCP servers as child processes for the length of a `async with` block."""

    def __init__(self, api_url: str):
        self.api_url = api_url
        self._open = AsyncExitStack()
        self._tools: dict[str, tuple[Client, object]] = {}

    def server_params(self) -> list[StdioServerParameters]:
        # Only the API address: the child does not inherit our environment, so it never sees the API key.
        return [
            StdioServerParameters(
                command=str(MCP_DIR / "node_modules/.bin/tsx"), args=[str(MCP_DIR / f"src/{name}.ts")],
                env={"TESSERA_API_URL": self.api_url},
            )
            for name in ("bank-feed", "erp-ledger")
        ]

    async def __aenter__(self) -> "ToolBridge":
        # The stack unwinds the clients correctly when the body fails; closing them by hand hangs.
        await self._open.__aenter__()
        try:
            for params in self.server_params():
                client = await self._open.enter_async_context(Client(params))
                for tool in (await client.list_tools()).tools:
                    self._tools[tool.name] = (client, tool)
        except BaseException as error:
            await self.__aexit__(type(error), error, error.__traceback__)
            raise
        return self

    async def __aexit__(self, *exc) -> bool | None:
        self._tools = {}
        return await self._open.__aexit__(*exc)

    def _schema(self, name: str) -> dict:
        return self._tools[name][1].input_schema

    def definitions(self, names: list[str]) -> list[dict]:
        """For the API: code execution plus each named tool, callable only from the code."""
        definitions = [CODE_EXECUTION]
        for name in names:
            schema = copy.deepcopy(self._schema(name))
            for field in OURS:
                schema.get("properties", {}).pop(field, None)
            if "required" in schema:
                schema["required"] = [f for f in schema["required"] if f not in OURS]
            definitions.append({
                "name": name, "description": self._tools[name][1].description or "",
                "input_schema": schema, "allowed_callers": [CALLER],
            })
        return definitions

    def executor(self, agent: str, names: list[str], kinds: set[str]) -> "Executor":
        return Executor(self, agent, set(names), kinds)


class Executor:
    """Runs one agent's tool calls. `failures` counts calls the ledger never answered properly."""

    def __init__(self, bridge: ToolBridge, agent: str, names: set[str], kinds: set[str]):
        self.bridge, self.agent, self.names, self.kinds = bridge, agent, names, kinds
        self.failures = 0

    async def __call__(self, name: str, input: dict) -> tuple[str, bool]:
        if name not in self.names:
            return f"error: you have no tool named {name!r}", True
        client, tool = self.bridge._tools[name]
        properties = tool.input_schema.get("properties", {})
        sent = dict(input)
        if name == "propose_action":
            action = sent.get("action")
            if not isinstance(action, dict) or action.get("kind") not in self.kinds:
                return f"error: you may only propose these kinds: {', '.join(sorted(self.kinds))}", True
            canonical = json.dumps(action, sort_keys=True, separators=(",", ":"))
            sent["idempotency_key"] = f"{action['kind']}:{hashlib.sha256(canonical.encode()).hexdigest()}"
        for field in ("proposer", "raised_by"):
            if field in properties:
                sent[field] = self.agent
        if problem := next(Draft202012Validator(tool.input_schema).iter_errors(sent), None):
            return f"error: invalid input: {problem.message[:500]}", True
        try:
            result = await client.call_tool(name, sent)
        except Exception as error:  # the server process died or the protocol broke
            self.failures += 1
            return f"error: {type(error).__name__}", True
        text = "".join(getattr(c, "text", "") for c in result.content)
        # A 4xx is the ledger saying no. Anything else means we do not know what happened.
        if result.is_error and not re.search(r"ledger API returned 4\d\d", text):
            self.failures += 1
        return text, bool(result.is_error)


async def run_with_tools(
    client, bridge: ToolBridge, name: str, system: str, prompt: str, tools: list[str], kinds: set[str],
    budget: Budget, log: Path,
) -> StageReport:
    """One agent, one task. It succeeds only if Claude finished and the ledger answered every call."""
    execute = bridge.executor(name, tools, kinds)
    spec = AgentSpec(name=name, system=system, effort="medium", tools=bridge.definitions(tools), max_turns=MAX_TURNS)
    result = await run(client, spec, prompt, execute, budget, log)
    detail = result.text if result.ok else f"stopped: {result.stop_reason}"
    if execute.failures:
        detail = f"{execute.failures} ledger calls failed. {detail}"
    return StageReport(name, result.ok and not execute.failures, detail)
