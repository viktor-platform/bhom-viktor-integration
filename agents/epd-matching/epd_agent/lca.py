"""LCA inputs from the agent's proposals, and reading/querying the LCA gateway's result (no VIKTOR imports)."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import Any

from .catalog import full_epd
from .session import MatchingSession, ToolError

MATERIAL_TYPE = "BH.oM.Physical.Materials.Material"
GROUP_BY = ("material", "epd", "source", "confidence", "category")


def proposals_fingerprint(session: MatchingSession) -> str:
    """Changes whenever a proposal changes, so a saved LCA result can be marked out of date."""
    payload = json.dumps({m: p["catalog_id"] for m, p in sorted(session.proposals.items())})
    return hashlib.sha256(f"{session.takeoff_id}:{payload}".encode()).hexdigest()[:16]


def build_template_materials(session: MatchingSession) -> list[dict[str, Any]]:
    """One BHoM template material per proposed Revit material: the Revit name, a density and the full EPD.
    The LCA gateway matches takeoff materials to templates by name."""
    templates = []
    for material, proposal in session.proposals.items():
        epd = full_epd(proposal["catalog_id"])
        if epd is None:
            raise ToolError(f"The EPD for '{material}' is not in the bundled catalogue; search and propose again.")
        density = (proposal.get("density_kg_m3") or session.materials[material].get("density_kg_m3"))
        if not density or density <= 0:
            raise ToolError(f"'{material}' has no density in Revit or its EPD: ask the engineer for one, "
                            "then call update_proposal with density_kg_m3.")
        templates.append({"_t": MATERIAL_TYPE, "Name": material, "Density": float(density), "Properties": [epd]})
    if not templates:
        raise ToolError("No proposals yet: propose EPDs before running the LCA.")
    return templates


def _rows(result: dict[str, Any], session: MatchingSession) -> list[dict[str, Any]]:
    """Per-material LCA totals joined with the proposal behind them."""
    totals: dict[str, float] = defaultdict(float)
    epd_names: dict[str, str] = {}
    items: dict[str, int] = defaultdict(int)
    for record in result.get("records", []):
        if record.get("metric") != "ClimateChangeTotal":
            continue
        name = str(record.get("material", ""))
        totals[name] += float(record.get("value") or 0)
        epd_names[name] = str(record.get("environmental_product_declaration", ""))
        items[name] += 1
    grand = sum(totals.values()) or 1.0
    rows = []
    for name, value in totals.items():
        proposal = session.proposals.get(name, {})
        rows.append({
            "material": name,
            "epd": epd_names[name],
            "source": proposal.get("dataset", "").split("/")[0].removesuffix(".json"),
            "confidence": proposal.get("confidence", ""),
            "category": session.category(name) if name in session.materials else "Other",
            "kgco2e": round(value, 1),
            "share_pct": round(100 * value / grand, 1),
            "takeoff_items": items[name],
            "volume_m3": session.materials.get(name, {}).get("volume_m3"),
            "biogenic": value < 0,
        })
    rows.sort(key=lambda r: -abs(r["kgco2e"]))
    return rows


def estimate_rows(session: MatchingSession) -> list[dict[str, Any]]:
    """The same rows from the proposals' own estimates (volume x A1-A3 x density), before any LCA run."""
    grand = sum(p["kg_co2e"] for p in session.proposals.values()) or 1.0
    rows = [{
        "material": name,
        "epd": p["epd_name"],
        "source": p["dataset"].split("/")[0].removesuffix(".json"),
        "confidence": p["confidence"],
        "category": session.category(name),
        "kgco2e": p["kg_co2e"],
        "share_pct": round(100 * p["kg_co2e"] / grand, 1),
        "volume_m3": session.materials[name]["volume_m3"],
        "biogenic": p["kg_co2e"] < 0,
    } for name, p in session.proposals.items()]
    rows.sort(key=lambda r: -abs(r["kgco2e"]))
    return rows


def lca_rows(saved: dict[str, Any], session: MatchingSession) -> list[dict[str, Any]]:
    return _rows(saved["result"], session)


def material_totals(result: dict[str, Any]) -> dict[str, float]:
    totals: dict[str, float] = defaultdict(float)
    for record in result.get("records", []):
        if record.get("metric") == "ClimateChangeTotal":
            totals[str(record.get("material", ""))] += float(record.get("value") or 0)
    return dict(totals)


def read_results(saved: dict[str, Any], session: MatchingSession) -> dict[str, Any]:
    result = saved["result"]
    summary = result.get("summary", {})
    return {
        "status": result.get("status"),
        "project": result.get("project"),
        "total_kgco2e": round(float(summary.get("total_kgco2e") or 0), 1),
        "total_tco2e": round(float(summary.get("total_tco2e") or 0), 2),
        "carbon_intensity_kgco2e_m2": (round(float(summary["carbon_intensity_kgco2e_m2"]), 1)
                                       if summary.get("carbon_intensity_kgco2e_m2") is not None else None),
        "materials": _rows(result, session),
        "unmatched_materials": result.get("unmatched_materials", []),
        "warnings": result.get("warnings", []),
        "up_to_date": saved.get("proposals_fingerprint") == proposals_fingerprint(session),
        "confidence": session.confidence_summary(),
        "to_review": [{"material": name, "confidence": p["confidence"], "reason": p["reason"]}
                      for name, p in session.proposals.items() if p["confidence"] != "high"],
        "note": "kgCO2e for A1-A3 (product stage) only. Negative values include biogenic carbon.",
    }


def query_results(saved: dict[str, Any], session: MatchingSession, group_by: str = "material",
                  contains: str | None = None, top_n: int = 10, biogenic_only: bool = False) -> dict[str, Any]:
    if group_by not in GROUP_BY:
        raise ToolError(f"group_by must be one of: {', '.join(GROUP_BY)}.")
    rows = _rows(saved["result"], session)
    if contains:
        needle = contains.lower()
        rows = [r for r in rows if needle in r["material"].lower() or needle in r["epd"].lower()
                or needle in r["source"].lower()]
    if biogenic_only:
        rows = [r for r in rows if r["biogenic"]]
    groups: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = r[group_by] or "(none)"
        g = groups.setdefault(key, {group_by: key, "kgco2e": 0.0, "materials": []})
        g["kgco2e"] += r["kgco2e"]
        g["materials"].append(r["material"])
    total = sum(r["kgco2e"] for r in _rows(saved["result"], session)) or 1.0
    out = sorted(groups.values(), key=lambda g: -abs(g["kgco2e"]))[: max(1, min(int(top_n), 50))]
    for g in out:
        g["kgco2e"] = round(g["kgco2e"], 1)
        g["share_pct"] = round(100 * g["kgco2e"] / total, 1)
    return {"group_by": group_by, "filter": contains, "groups": out,
            "matched_total_kgco2e": round(sum(r["kgco2e"] for r in rows), 1),
            "up_to_date": saved.get("proposals_fingerprint") == proposals_fingerprint(session)}
