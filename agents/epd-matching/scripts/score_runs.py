"""Score live agent runs from the dev-session log against the demo gold set.

Every chat request logs one ``AGENT_RUN {json}`` line (see epd_agent/agent.py). This prints, per run:
pass count, LCA total, time, tool calls, cut streams and tool errors, then the materials that failed.

    python scripts/score_runs.py <viktor-cli start log> [--last N]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

GOLD = Path(__file__).resolve().parent.parent / "tests" / "gold_demo.json"


def runs(log: Path) -> list[dict]:
    out = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if "AGENT_RUN " in line:
            out.append(json.loads(line.split("AGENT_RUN ", 1)[1]))
    return out


def score(run: dict, gold: dict) -> list[tuple[str, str, str]]:
    rows = []
    for material, rule in gold["materials"].items():
        p = run["proposals"].get(material)
        name = (p or {}).get("epd", "")
        if not p:
            verdict = "MISS"
        elif not re.search(rule["accept"], name) or (rule.get("reject") and re.search(rule["reject"], name)):
            verdict = "FAIL"
        else:
            verdict = "ok"
        rows.append((verdict, material, name))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("log", type=Path)
    parser.add_argument("--last", type=int, default=10)
    args = parser.parse_args()
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    for i, run in enumerate(runs(args.log)[-args.last:], start=1):
        rows = score(run, gold)
        passed = sum(v == "ok" for v, _, _ in rows)
        total = run.get("lca_total_kgco2e")
        print(f"== run {i}: {passed}/{len(rows)} pass · LCA {f'{total:,.0f}' if total else '-'} kgCO2e"
              f"{'' if run.get('lca_up_to_date') else ' (stale/none)'} · {run['seconds']:.0f}s · rounds {run['rounds']}"
              f" · cut {run['cut_streams']} · tools {run['tools']}"
              + (f" · matcher {run['matcher']}" if run.get("matcher") else ""))
        for error in run.get("tool_errors", []):
            print(f"   tool error: {error}")
        for verdict, material, name in rows:
            if verdict != "ok":
                print(f"   {verdict} {material}: {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
