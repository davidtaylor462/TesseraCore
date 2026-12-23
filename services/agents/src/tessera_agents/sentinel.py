"""Looks across records for patterns a single proposal would not show. It never sees document text."""
from pathlib import Path

from tessera_agents.api import LedgerClient
from tessera_agents.runtime import Budget, StageReport
from tessera_agents.tools import ToolBridge, run_with_tools

TOOLS = [
    "list_vendors", "list_invoices", "list_open_invoices", "list_purchase_orders", "list_flags", "raise_flag",
]
SYSTEM = """You look for payment fraud in a company's payable invoices. Write code that loads the records
through your tools and analyses them; do all comparing and adding in code.
Look for:
- duplicate_invoice: the same bill twice from one vendor (numbers may differ only in spacing, dashes or
  leading zeros), especially with the same amount.
- split_invoice: bills from one vendor to one entity, close together in time, that stay under an approval
  limit of 25,000 US dollars each but exceed it together.
- lookalike_vendor: a vendor whose name or email domain imitates another vendor's.
Raise a flag on each record involved: the invoice id for duplicates and splits, the vendor id and its invoice
ids for a lookalike. A flag makes payment stricter and cannot be taken back, so raise one only when the
records show it. Finish with a short list of what you flagged and why."""


async def watch(client, bridge: ToolBridge, api: LedgerClient, budget: Budget, log: Path) -> StageReport:
    entities = ", ".join(f"{e['id']} ({e['base_currency']})" for e in api.get("/entities"))
    return await run_with_tools(
        client, bridge, "sentinel", SYSTEM, f"Check the entities with ids {entities}.", TOOLS, set(), budget, log
    )
