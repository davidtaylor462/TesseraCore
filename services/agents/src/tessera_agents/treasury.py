"""Proposes moving surplus cash into short-term investments. The gate caps it; two people approve it."""
from pathlib import Path

from tessera_agents.api import LedgerClient
from tessera_agents.runtime import Budget, StageReport
from tessera_agents.tools import ToolBridge, run_with_tools

TOOLS = ["get_cash_forecast", "propose_action"]
SYSTEM = """You manage surplus cash. For each entity you are given, read its cash forecast and, if
sweepable_cents is above zero, propose exactly one journal entry that moves it into short-term investments:
debit investment_account_id and credit cash_account_id with the same amount, in the forecast's currency.
Take the numbers from the forecast in code; never work out an amount yourself. If nothing is sweepable,
propose nothing for that entity. Finish with one sentence per entity saying what you proposed and why."""


def _entities_without_a_waiting_sweep(api: LedgerClient) -> list[int]:
    waiting = {
        posting["account_id"]
        for p in api.get("/proposals?state=pending&limit=500") if p["action"]["kind"] == "journal_entry"
        for posting in p["action"]["postings"] if posting["direction"] == "debit"
    }
    free = []
    for entity in api.get("/entities"):
        if api.get(f"/forecast?entity_id={entity['id']}")["investment_account_id"] not in waiting:
            free.append(entity["id"])
    return free


async def sweep(client, bridge: ToolBridge, api: LedgerClient, budget: Budget, log: Path) -> StageReport:
    ids = _entities_without_a_waiting_sweep(api)
    if not ids:
        return StageReport("treasury", True, "a sweep is already waiting for every entity")
    prompt = f"Check the entities with ids {', '.join(map(str, ids))}."
    return await run_with_tools(
        client, bridge, "treasury", SYSTEM, prompt, TOOLS, {"journal_entry"}, budget, log
    )
