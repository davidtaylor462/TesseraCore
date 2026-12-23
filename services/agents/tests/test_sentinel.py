import asyncio
from decimal import Decimal

from fake_claude import FakeClaude, reply, text
from stub_api import stub_api
from tessera_agents.api import LedgerClient
from tessera_agents.runtime import Budget
from tessera_agents.sentinel import watch
from tessera_agents.tools import ToolBridge

ENTITIES = [{"id": 1, "name": "US", "base_currency": "USD"}]


def api(method, path, body):
    return 200, ENTITIES if path == "/entities" else []


def test_sentinel_is_offered_no_document_tool(tmp_path):
    client = FakeClaude([reply(text("nothing found"))])

    async def go(url):
        async with ToolBridge(url) as bridge:
            return await watch(client, bridge, LedgerClient(url), Budget(Decimal(5)), tmp_path / "log.jsonl")

    with stub_api(api) as (url, _):
        report = asyncio.run(go(url))
    names = {t["name"] for t in client.requests[0]["tools"]}
    assert names == {
        "code_execution", "list_vendors", "list_invoices", "list_open_invoices", "list_purchase_orders",
        "list_flags", "raise_flag",
    }
    assert report.ok and client.requests[0]["output_config"]["effort"] == "medium"
