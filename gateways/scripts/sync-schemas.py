"""Keep the apps' runtime copies of the gateway JSON schemas identical to gateways/schemas.

gateways/schemas/<gateway>/ is the source of truth. A VIKTOR app only uploads its own folder, so each app
that validates against a schema at runtime keeps a copy. Run with --check in tests/CI and without it after
changing a schema.

    python gateways/scripts/sync-schemas.py --check
    python gateways/scripts/sync-schemas.py
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "gateways" / "schemas"

COPIES: dict[str, list[str]] = {
    "revit": ["apps/revit-connector/app/schemas", "templates/revit-app/schemas"],
    "lca": ["apps/lca/app/schemas", "agents/epd-matching/epd_agent/bhom/schemas"],
}


def main(check: bool) -> int:
    stale = []
    for gateway, targets in COPIES.items():
        for source in sorted((SCHEMAS / gateway).glob("*.schema.json")):
            for target_dir in targets:
                target = ROOT / target_dir / source.name
                if target.exists() and target.read_bytes() == source.read_bytes():
                    continue
                stale.append(target.relative_to(ROOT))
                if not check:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
    for path in stale:
        print(("stale: " if check else "updated: ") + str(path).replace("\\", "/"))
    if check and stale:
        print("Run: python gateways/scripts/sync-schemas.py")
        return 1
    print("Schema copies match gateways/schemas." if check else f"{len(stale)} copies updated.")
    return 0


if __name__ == "__main__":
    sys.exit(main("--check" in sys.argv[1:]))
