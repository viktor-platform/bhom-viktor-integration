"""Charts of the stored results, as plain Plotly figure dicts (no VIKTOR or plotly imports, so it is testable).

The agent's show_chart tool saves a small spec to storage; the app's chart view reads the spec and the stored
results and draws it. Values come from the BHoM LCA when it has run for the current proposals' takeoff, otherwise
from the per-material estimates, so a chart works as soon as materials are matched.

Pies cannot show negative values, so biogenic credits (timber) are left out of the slices and stated under the
chart; bar charts show them as negative bars.
"""

from __future__ import annotations

from typing import Any

from . import lca
from .session import MatchingSession, ToolError

KINDS = ("pie", "bar")
METRICS = ("auto", "lca", "estimate")
DEFAULT_SPEC: dict[str, Any] = {"kind": "pie", "group_by": "material", "top_n": 8, "metric": "auto",
                                "contains": None, "title": None}
PALETTE = ["#2a6f97", "#e07a5f", "#81b29a", "#f2cc8f", "#3d405b", "#9c89b8", "#f4a259", "#5b8e7d", "#bc4b51",
           "#8cb369", "#4d908e", "#c06c84"]
OTHER_COLOR = "#b8b8b8"
CREDIT_COLOR = "#2e8b57"


def normalise_spec(spec: dict[str, Any] | None) -> dict[str, Any]:
    out = {**DEFAULT_SPEC, **{k: v for k, v in (spec or {}).items() if v is not None}}
    if out["kind"] not in KINDS:
        raise ToolError(f"kind must be one of: {', '.join(KINDS)}.")
    if out["group_by"] not in lca.GROUP_BY:
        raise ToolError(f"group_by must be one of: {', '.join(lca.GROUP_BY)}.")
    if out["metric"] not in METRICS:
        raise ToolError(f"metric must be one of: {', '.join(METRICS)}.")
    out["top_n"] = max(1, min(int(out["top_n"]), 20))
    return out


def chart_data(session: MatchingSession, saved_lca: dict[str, Any] | None, spec: dict[str, Any]) -> dict[str, Any]:
    """Grouped kgCO2e for the chart: the top_n groups by size, the rest as 'Other', and biogenic credits apart."""
    spec = normalise_spec(spec)
    use_lca = spec["metric"] == "lca" or (spec["metric"] == "auto" and saved_lca is not None)
    if use_lca and saved_lca is None:
        raise ToolError("No LCA result for the current takeoff yet: run_lca first, or use metric='estimate'.")
    rows = lca.lca_rows(saved_lca, session) if use_lca else lca.estimate_rows(session)
    if not rows:
        raise ToolError("Nothing to chart yet: match the materials first.")
    if spec["contains"]:
        needle = str(spec["contains"]).lower()
        rows = [r for r in rows if any(needle in str(r[k]).lower() for k in ("material", "epd", "source", "category"))]
        if not rows:
            raise ToolError(f"No results contain '{spec['contains']}'.")
    key = spec["group_by"]
    groups: dict[str, dict[str, Any]] = {}
    for r in rows:
        g = groups.setdefault(str(r[key] or "(none)"), {"label": str(r[key] or "(none)"), "kgco2e": 0.0,
                                                         "materials": []})
        g["kgco2e"] += r["kgco2e"]
        g["materials"].append(r["material"])
    ordered = sorted(groups.values(), key=lambda g: -abs(g["kgco2e"]))
    shown, rest = ordered[:spec["top_n"]], ordered[spec["top_n"]:]
    if rest:
        shown.append({"label": f"Other ({len(rest)})", "kgco2e": sum(g["kgco2e"] for g in rest),
                      "materials": [m for g in rest for m in g["materials"]], "other": True})
    for g in shown:
        g["kgco2e"] = round(g["kgco2e"], 1)
    return {
        "spec": spec,
        "values_from": "BHoM LCA" if use_lca else "per-material estimate",
        "up_to_date": (saved_lca or {}).get("proposals_fingerprint") == lca.proposals_fingerprint(session)
        if use_lca else None,
        "total_kgco2e": round(sum(r["kgco2e"] for r in rows), 1),
        "groups": shown,
    }


def figure(data: dict[str, Any]) -> dict[str, Any]:
    spec = data["spec"]
    groups = data["groups"]
    title = spec["title"] or f"A1-A3 embodied carbon by {spec['group_by']}"
    subtitle = f"{data['values_from']} · total {data['total_kgco2e'] / 1000:,.1f} tCO2e"
    if data.get("up_to_date") is False:
        subtitle += " · LCA out of date"
    colors = [OTHER_COLOR if g.get("other") else PALETTE[i % len(PALETTE)] for i, g in enumerate(groups)]
    hover = ["<br>".join(g["materials"][:8]) + ("<br>…" if len(g["materials"]) > 8 else "") for g in groups]
    if spec["kind"] == "pie":
        positive = [(g, c, h) for g, c, h in zip(groups, colors, hover) if g["kgco2e"] > 0]
        credits = [g for g in groups if g["kgco2e"] < 0]
        trace = {
            "type": "pie", "hole": 0.35, "sort": False,
            "labels": [g["label"] for g, _, _ in positive],
            "values": [g["kgco2e"] / 1000 for g, _, _ in positive],
            "marker": {"colors": [c for _, c, _ in positive]},
            "customdata": [h for _, _, h in positive],
            "texttemplate": "%{label}<br>%{percent}", "textposition": "inside",
            "hovertemplate": "<b>%{label}</b><br>%{value:,.1f} tCO2e (%{percent})<br>%{customdata}<extra></extra>",
        }
        if credits:
            credit = sum(g["kgco2e"] for g in credits) / 1000
            subtitle += f"<br>Biogenic credit not shown as slices: {credit:,.1f} tCO2e (" + \
                ", ".join(g["label"] for g in credits) + ")"
        layout = {"showlegend": True, "legend": {"orientation": "v"}}
    else:
        ordered = sorted(zip(groups, hover), key=lambda gh: gh[0]["kgco2e"])
        trace = {
            "type": "bar", "orientation": "h",
            "y": [g["label"] for g, _ in ordered],
            "x": [g["kgco2e"] / 1000 for g, _ in ordered],
            "marker": {"color": [CREDIT_COLOR if g["kgco2e"] < 0 else (OTHER_COLOR if g.get("other") else PALETTE[0])
                                 for g, _ in ordered]},
            "customdata": [h for _, h in ordered],
            "texttemplate": "%{x:,.1f}", "textposition": "outside",
            "hovertemplate": "<b>%{y}</b><br>%{x:,.1f} tCO2e<br>%{customdata}<extra></extra>",
        }
        labels = [g["label"] for g, _ in ordered]
        values = trace["x"]
        span = (max(values + [0]) - min(values + [0])) or 1.0
        x_range = [min(values + [0]) - 0.15 * span, max(values + [0]) + 0.12 * span]  # room for the value labels
        trace["cliponaxis"] = False
        layout = {"showlegend": False, "height": max(380, 32 * len(labels) + 160),
                  "xaxis": {"title": {"text": "tCO2e (A1-A3)"}, "zeroline": True, "range": x_range},
                  "yaxis": {"automargin": True, "tickmode": "array", "tickvals": labels, "ticktext": labels}}
    layout.update({"title": {"text": f"{title}<br><sup>{subtitle}</sup>"}, "margin": {"t": 90, "l": 20, "r": 20, "b": 40}})
    return {"data": [trace], "layout": layout}


def summary(data: dict[str, Any]) -> dict[str, Any]:
    """What the agent gets back: the numbers the chart shows."""
    pie = data["spec"]["kind"] == "pie"
    own = [g for g in data["groups"] if not g.get("other") and not (pie and g["kgco2e"] < 0)]
    other = next((g for g in data["groups"] if g.get("other")), None)
    return {"chart": {k: data["spec"][k] for k in ("kind", "group_by", "top_n", "contains")},
            "counts": {"groups_with_own_bar_or_slice": len(own),
                       "materials_in_other": len(other["materials"]) if other else 0},
            **({"credits_not_drawn_as_slices": [g["label"] for g in data["groups"] if g["kgco2e"] < 0]}
               if data["spec"]["kind"] == "pie" else {}),
            "values_from": data["values_from"], "up_to_date": data["up_to_date"],
            "total_kgco2e": data["total_kgco2e"],
            "groups": [{"label": g["label"], "kgco2e": g["kgco2e"],
                        **({"contains": g["materials"]} if g.get("other") else {})} for g in data["groups"]],
            "note": "The chart is saved; it shows in the app's Chart view (press Refresh if it is open). Describe "
                    "only the groups listed here; materials inside 'Other' are not shown as their own bars."}
