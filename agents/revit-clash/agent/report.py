"""Clash report kept between tool calls: candidates from clash_bbox merged with clash_solid statuses.

Stored in VIKTOR Storage (entity scope) so the results table can show it; falls back to memory outside VIKTOR.
"""
from __future__ import annotations

import json
import threading
from typing import Any

STORAGE_KEY = "revit_clash_report"
GEOMETRY_KEY = "revit_clash_geometry"
_lock = threading.Lock()
_memory: dict[str, Any] = {}


def _empty() -> dict[str, Any]:
    return {"model": "", "check": {}, "candidates": {}, "elements": {}}


def load() -> dict[str, Any]:
    try:
        import viktor as vkt

        return json.loads(vkt.Storage().get(STORAGE_KEY, scope="entity").getvalue())
    except Exception:  # no VIKTOR context, or nothing stored yet
        return _memory.get("report") or _empty()


def _save(data: dict[str, Any]) -> None:
    _memory["report"] = data
    try:
        import viktor as vkt

        vkt.Storage().set(STORAGE_KEY, data=vkt.File.from_data(json.dumps(data)), scope="entity")
    except Exception:
        pass


def clear() -> None:
    _memory.pop("report", None)
    _memory.pop("geometry", None)
    for key in (STORAGE_KEY, GEOMETRY_KEY):
        try:
            import viktor as vkt

            vkt.Storage().delete(key, scope="entity")
        except Exception:
            pass


def load_geometry() -> dict[str, Any]:
    """{"model": str, "clashes": [clash with meshes, newest request first]}."""
    try:
        import viktor as vkt

        return json.loads(vkt.Storage().get(GEOMETRY_KEY, scope="entity").getvalue())
    except Exception:
        return _memory.get("geometry") or {"model": "", "clashes": []}


def _save_geometry(data: dict[str, Any]) -> None:
    _memory["geometry"] = data
    try:
        import viktor as vkt

        vkt.Storage().set(GEOMETRY_KEY, data=vkt.File.from_data(json.dumps(data)), scope="entity")
    except Exception:
        pass


def compact_context(result: dict[str, Any]) -> dict[str, Any]:
    """What the agent sees from clash_context: details and nearby elements, no meshes."""
    out = []
    for clash in result.get("clashes", []):
        if "error" in clash:
            out.append(clash)
            continue
        main = [{k: v for k, v in e.items() if k not in ("mesh", "role")} | {"role": e["role"]}
                for e in clash["elements"] if e["role"] in ("a", "b")]
        near = [f"{e['id']} {e['category']} | {e['type']} ({e['distance_m']} m)"
                for e in clash["elements"] if e["role"] == "context"][:10]
        by_category: dict[str, int] = {}
        for e in clash["elements"]:
            if e["role"] == "context":
                by_category[e["category"]] = by_category.get(e["category"], 0) + 1
        out.append({"a": clash["a"], "b": clash["b"], "clash_point_m": clash["origin_m"],
                    "overlap_volume_cm3": clash["volume_cm3"], "elements": main,
                    "nearby_count": clash["nearby_count"], "nearby_in_3d_by_category": by_category,
                    "nearest": near})
    return {"clashes": out, "saved_to_3d_view": len(out)}


def _key(a: int, b: int) -> str:
    return f"{min(a, b)}-{max(a, b)}"


def record(tool: str, args: dict[str, Any], result: dict[str, Any]) -> None:
    with _lock:
        data = load()
        if tool == "model_info":
            data["model"] = result.get("title", "")
        elif tool == "clash_bbox":
            check = {k: args.get(k) for k in ("set_a", "set_b", "tolerance_mm", "clearance_mm")}
            if args.get("offset", 0) == 0 or check != data.get("check"):  # a new check starts a new report
                data = dict(_empty(), model=data.get("model", ""), check=check)
            data["candidate_count"] = result.get("clash_count", 0)
            data["by_type_pair"] = result.get("by_type_pair", [])
            for e in result.get("elements", []):
                data["elements"][str(e["id"])] = e
            for c in result.get("clashes", []):
                row = data["candidates"].setdefault(_key(c["a"], c["b"]), {"a": c["a"], "b": c["b"]})
                row.update(depth_mm=c["depth_mm"], kind=c["kind"], gap_mm=c.get("gap_mm"))
        elif tool == "clash_context":
            geometry = load_geometry()
            fresh = {_key(c["a"], c["b"]) for c in result.get("clashes", []) if "error" not in c}
            kept = [c for c in geometry.get("clashes", []) if _key(c["a"], c["b"]) not in fresh]
            new = [c for c in result.get("clashes", []) if "error" not in c]
            _save_geometry({"model": data.get("model", ""), "clashes": (new + kept)[:20]})
            return
        elif tool == "clash_solid":
            for r in result.get("results", []):
                row = data["candidates"].setdefault(_key(r["a"], r["b"]), {"a": r["a"], "b": r["b"]})
                row.update(status=r["status"], volume_cm3=r.get("volume_cm3"))
        else:
            return
        _save(data)


def unchecked_hard(limit: int) -> tuple[list[list[int]], int]:
    """The deepest hard candidates of the current check that clash_solid has not checked yet, and how many remain."""
    data = load()
    todo = [c for c in data.get("candidates", {}).values() if c.get("kind") == "hard" and not c.get("status")]
    todo.sort(key=lambda c: -(c.get("depth_mm") or 0))
    return [[c["a"], c["b"]] for c in todo[:limit]], max(len(todo) - limit, 0)


def rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Table rows: confirmed first (by volume), then unchecked candidates (by depth), then clear."""
    order = {"intersects": 0, "indeterminate": 1, None: 2, "clear": 3}
    elements = data.get("elements", {})

    def label(element_id: int) -> str:
        e = elements.get(str(element_id))
        return f"{e['category']} | {e['family']} | {e['type']}" if e else ""

    out = []
    for c in data.get("candidates", {}).values():
        out.append({
            "status": c.get("status") or "candidate",
            "volume_cm3": c.get("volume_cm3"),
            "depth_mm": c.get("depth_mm"),
            "a": c["a"], "a_label": label(c["a"]),
            "b": c["b"], "b_label": label(c["b"]),
            "_order": order.get(c.get("status"), 2),
        })
    out.sort(key=lambda r: (r["_order"], -(r["volume_cm3"] or 0), -(r["depth_mm"] or 0)))
    return out
