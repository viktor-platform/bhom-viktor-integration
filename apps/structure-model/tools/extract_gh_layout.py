"""Extract the element layout table from the Grasshopper definition into app/data/layout.json.

The .gh file stores the layout as internalised Rhino curves in the "element table on the grid" parameter:
bars on branch {0;type} (LineCurve / PolylineCurve with 2 points), panels on {1;type} (closed PolylineCurve).
Coordinates are grid units: x = bay index, y = span index, z = level index (0 = -01 basement ... 6 = roof).

Usage:  python -I tools/extract_gh_layout.py "<path to .gh>" [app/data/layout.json]
Reads the binary GH_IO archive directly, so Grasshopper and Rhino are not needed.
"""
from __future__ import annotations

import json
import struct
import sys
import zlib
from pathlib import Path

TABLE_PREFIX = "element table on the grid"
SIZES = {1: 1, 2: 1, 3: 4, 4: 8, 5: 4, 6: 8, 7: 16, 8: 8, 9: 16, 30: 8, 31: 8, 32: 8, 33: 8, 34: 16, 35: 16,
         36: 4, 50: 16, 51: 24, 52: 32, 60: 16, 61: 32, 70: 48, 71: 48, 72: 72, 80: 12}


class Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.pos = data, 0

    def take(self, n: int) -> bytes:
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def i32(self) -> int:
        return struct.unpack("<i", self.take(4))[0]

    def text(self) -> str:  # .NET BinaryWriter string: 7-bit encoded length + UTF-8
        length = shift = 0
        while True:
            byte = self.data[self.pos]
            self.pos += 1
            length |= (byte & 0x7F) << shift
            shift += 7
            if byte < 0x80:
                break
        return self.take(length).decode("utf-8", "replace")


def read_value(r: Reader, kind: int):
    if kind == 10:
        return r.text()
    if kind in (20, 37):
        return r.take(r.i32())
    if kind == 21:
        return r.take(8 * r.i32())
    return r.take(SIZES[kind])


def read_chunk(r: Reader) -> dict:
    """GH_IO chunk: name, index, item count, chunk count, items (name, index, type, value), chunks."""
    name, index, n_items, n_chunks = r.text(), r.i32(), r.i32(), r.i32()
    items = {}
    for _ in range(n_items):
        item_name, item_index, kind = r.text(), r.i32(), r.i32()
        items[item_name if item_index < 0 else f"{item_name}[{item_index}]"] = read_value(r, kind)
    chunks = [read_chunk(r) for _ in range(n_chunks)]
    return {"name": name if index < 0 else f"{name}[{index}]", "items": items, "chunks": chunks}


def child(chunk: dict, name: str) -> dict:
    return next(c for c in chunk["chunks"] if c["name"] == name)


def decode_curve(on_data: bytes) -> list[list[float]]:
    """Points of a LineCurve or PolylineCurve stored as a compressed OpenNURBS buffer."""
    data = zlib.decompress(on_data, -15)
    is_line = b"Rhino.Geometry.LineCurve" in data
    if not is_line and b"Rhino.Geometry.PolylineCurve" not in data:
        raise ValueError("unsupported curve type in the element table")
    # The object payload follows the class-data chunk typecode 0x0002FFFC and its 8-byte length.
    start = data.index(b"\xfc\xff\x02\x00") + 12 + 1  # + typecode, length, 1-byte minor/major version
    if is_line:
        a = struct.unpack_from("<6d", data, start)
        return [list(a[:3]), list(a[3:])]
    count = struct.unpack_from("<i", data, start)[0]
    flat = struct.unpack_from(f"<{3 * count}d", data, start + 4)
    return [list(flat[i:i + 3]) for i in range(0, len(flat), 3)]


def extract(gh_path: Path) -> dict:
    raw = gh_path.read_bytes()
    try:
        raw = zlib.decompress(raw, -15)
    except zlib.error:
        pass
    root = read_chunk(Reader(raw))
    objects = child(child(root, "Definition"), "DefinitionObjects")["chunks"]
    table = next(o["chunks"][0] for o in objects
                 if str(o["chunks"][0]["items"].get("NickName", "")).startswith(TABLE_PREFIX))
    layout: dict[str, dict[str, list]] = {"bars": {}, "panels": {}}
    for branch in child(table, "PersistentData")["chunks"]:
        group, type_index = branch["items"]["Path"].strip("{}").split(";")
        key = "bars" if group == "0" else "panels"
        curves = []
        for item in branch["chunks"]:
            points = [[round(v, 6) for v in p] for p in decode_curve(item["items"]["ON_Data"])]
            if key == "panels" and points[0] == points[-1]:
                points = points[:-1]  # closed outline: drop the repeated start point
            curves.append(points)
        layout[key][type_index] = curves
    return {
        "source": gh_path.name,
        "units": "grid: x = bay index, y = span index, z = level index (0 = -01 basement)",
        "bars": layout["bars"],
        "panels": layout["panels"],
    }


def main() -> None:
    gh_path = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parents[1] / "app" / "data" / "layout.json"
    layout = extract(gh_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(layout, indent=1), encoding="utf-8")
    bars = sum(len(v) for v in layout["bars"].values())
    panels = sum(len(v) for v in layout["panels"].values())
    print(f"{out}: {bars} bars in {len(layout['bars'])} types, {panels} panels in {len(layout['panels'])} types")


if __name__ == "__main__":
    main()
