"""Runs the agents in order. Flags are raised before anything can be booked automatically.

`python -m tessera_agents.pipeline [--max-usd 10]`
"""
import argparse
import asyncio
import json
import os
import sys
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from anthropic import AsyncAnthropic

from tessera_agents.api import LedgerClient
from tessera_agents.reconciliation import reconcile
from tessera_agents.runtime import Budget, StageReport
from tessera_agents.sanitizer import sanitize
from tessera_agents.sentinel import watch
from tessera_agents.tools import ToolBridge
from tessera_agents.treasury import sweep

DEFAULT_API = "http://127.0.0.1:8000"
RUNS = Path(__file__).resolve().parents[4] / "data" / "runs"
PAGE = 500


def _counts(api: LedgerClient) -> dict:
    """Read back from the ledger, never taken from what an agent said."""
    proposals = api.get(f"/proposals?limit={PAGE}")
    if len(proposals) >= PAGE:
        raise RuntimeError(f"{PAGE} or more proposals: the counts would be incomplete")
    by_kind: dict[str, Counter] = {}
    for p in proposals:
        by_kind.setdefault(p["action"]["kind"], Counter())[p["state"]] += 1
    unbooked = []
    for entity in api.get("/entities"):
        after = ""
        while after is not None:
            page = api.get(f"/bank-transactions?entity_id={entity['id']}&limit=100&after={after}")
            unbooked += [t["id"] for t in page["items"] if not t["reconciled"]]
            after = page["next_after"]
    return {
        "proposals": {kind: dict(states) for kind, states in by_kind.items()},
        "flags": dict(Counter(f["kind"] for f in api.get("/flags"))),
        "unbooked_lines": sorted(unbooked),
    }


async def run_pipeline(client, api_url: str, budget: Budget, out: Path) -> dict:
    api, log, stages = LedgerClient(api_url), out / "log.jsonl", []
    out.mkdir(parents=True, exist_ok=True)
    counts: dict = {}
    try:
        async with ToolBridge(api_url) as bridge:
            for name, stage in (
                ("sanitizer", lambda: sanitize(client, api, budget, log)),
                ("sentinel", lambda: watch(client, bridge, api, budget, log)),
                ("reconciliation", lambda: reconcile(client, bridge, api, budget, log)),
                ("treasury", lambda: sweep(client, bridge, api, budget, log)),
            ):
                try:
                    stages.append(await stage())
                except Exception as error:  # a bad key, an outage, a bug: say which stage, then stop
                    stages.append(StageReport(name, False, f"{type(error).__name__}: {error}"))
                if not stages[-1].ok and stages[-1].stops:
                    break  # later stages rely on earlier flags
        counts = _counts(api)
    except Exception as error:
        stages.append(StageReport("report", False, f"{type(error).__name__}: {error}"))
    report = {
        "ok": all(s.ok for s in stages),
        "stages": [asdict(s) | {"unchecked": list(s.unchecked)} for s in stages],
        "cost_usd": str(budget.spent.quantize(Decimal("0.0001"))),
    } | counts
    (out / "report.json").write_text(json.dumps(report, indent=2))
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-usd", type=Decimal, default=Decimal(10))
    parser.add_argument("--api", default=os.environ.get("TESSERA_API_URL", DEFAULT_API))
    args = parser.parse_args()
    out = RUNS / datetime.now().strftime("%Y%m%d-%H%M%S")
    report = asyncio.run(run_pipeline(AsyncAnthropic(), args.api, Budget(args.max_usd), out))
    for stage in report["stages"]:
        print(f"{'ok  ' if stage['ok'] else 'FAIL'} {stage['name']}: {stage['detail']}")
        if stage["unchecked"]:
            print(f"     unchecked: {' '.join(stage['unchecked'])}")
    for name in ("proposals", "flags"):
        print(f"{name}: {report.get(name)}")
    print(f"bank lines not booked: {len(report.get('unbooked_lines', []))}")
    print(f"cost about ${report['cost_usd']}; details in {out}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
