"""Local harness: call the agent's clash tools exactly as the LLM does (same argument validation, same JSON
response), running pyRevit directly on this machine (CLASH_REVIT_BACKEND=local, same run_agent.py as the worker).

    python harness.py model_info
    python harness.py list_types "{\"categories\": [\"Ducts\"], \"name_contains\": [\"riser\"]}"
    python harness.py clash_bbox @args.json        # JSON args from a file (no shell quoting)
    python harness.py demo                         # chain: info -> categories -> bbox -> solid
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("CLASH_REVIT_BACKEND", "local")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent.tools import SPECS, _invoker  # noqa: E402

TOOLS = {spec.name: _invoker(spec) for spec in SPECS}


def call(tool: str, **args: Any) -> dict[str, Any]:
    """Run one tool; returns the parsed JSON response the agent would receive."""
    return json.loads(asyncio.run(TOOLS[tool](None, json.dumps(args))))


def demo() -> None:
    t0 = time.monotonic()
    info = call("model_info")["result"]
    print(f"Model: {info['title']} | view: {info['active_view']['name']}")
    set_a = {"categories": ["Ducts", "Duct Fittings"], "exclude": ["Rectangular Duct | BHE_DE_LP2_Coord_Riser"]}
    set_b = {"categories": ["Pipes", "Pipe Fittings", "Cable Trays", "Conduits"]}
    boxes = call("clash_bbox", set_a=set_a, set_b=set_b, tolerance_mm=10, limit=50)["result"]
    print(f"Candidates: {boxes['clash_count']} (A={boxes['set_a_count']}, B={boxes['set_b_count']})")
    solid = call("clash_solid", top_candidates=50)["result"]
    print("Solid check:", solid["summary"], f"| {time.monotonic() - t0:.1f} s")


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        print("Tools:", ", ".join(TOOLS))
        return 0
    if argv[0] == "demo":
        demo()
        return 0
    if argv[0] not in TOOLS:
        print("Unknown tool:", argv[0], "| tools:", ", ".join(TOOLS))
        return 2
    raw = argv[1] if len(argv) > 1 else "{}"
    if raw.startswith("@"):
        raw = Path(raw[1:]).read_text(encoding="utf-8-sig")
    print(json.dumps(json.loads(asyncio.run(TOOLS[argv[0]](None, raw))), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
