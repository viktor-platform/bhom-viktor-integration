"""Write the app's EPD snapshot from the BHoM datasets installed on this machine.

    python scripts/build_catalog.py [--root C:\\ProgramData\\BHoM\\Datasets\\LifeCycleAssessment]

Run it again after installing or updating BHoM datasets.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from epd_agent.catalog import DEFAULT_ROOT, FULL_EPDS, SNAPSHOT, load_catalog, write_full_epds, write_snapshot  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--out", type=Path, default=SNAPSHOT)
    args = parser.parse_args()
    if not args.root.is_dir():
        raise SystemExit(f"BHoM LCA datasets not found at {args.root}")
    records = load_catalog(args.root)
    write_snapshot(records, args.out)
    write_full_epds(records, args.out.with_name(FULL_EPDS.name))
    sources = Counter(r.dataset_file.replace("\\", "/").split("/")[0] for r in records)
    print(f"{len(records)} EPDs -> {args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")
    for source, n in sources.most_common():
        print(f"  {n:5}  {source}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
