"""Atomic clash tools for the agent: one FunctionTool per operation in revit_scripts/clash_ops.py."""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agent import report
from agent.revit_client import RevitRunError, run_op


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SelectionSet(Args):
    categories: list[str] | None = Field(None, description="Exact category names from list_categories.")
    families: list[str] | None = Field(None, description="Only these family names.")
    types: list[str] | None = Field(None, description="Only these type names.")
    ids: list[int] | None = Field(None, description="Only these element ids.")
    exclude: list[str] | None = Field(None, description="Drop exact 'family | type' pairs, copied from list_types "
                                      "without the count (placeholders). Nothing else is excluded.")


class NoArgs(Args):
    pass


class ListTypesArgs(Args):
    categories: list[str] = Field(description="Exact category names from list_categories.")
    name_contains: list[str] | None = Field(
        None, description="Only family/type names containing one of these substrings (case-insensitive).")
    limit: int = Field(150, ge=1, le=1000)


class GetElementsArgs(Args):
    selection: SelectionSet
    limit: int = Field(200, ge=1, le=2000)


class GetBboxesArgs(Args):
    ids: list[int] = Field(min_length=1, max_length=500)


class ClashBboxArgs(Args):
    set_a: SelectionSet
    set_b: SelectionSet
    tolerance_mm: float = Field(10.0, ge=0, description="Ignore overlaps up to this depth.")
    clearance_mm: float = Field(0.0, ge=0, description="Also report pairs closer than this gap.")
    skip_connected: bool = Field(True, description="Ignore MEP-connected pairs and insulation on its host.")
    limit: int = Field(100, ge=1, le=500)
    offset: int = Field(0, ge=0)


class ClashSolidArgs(Args):
    top_candidates: int | None = Field(None, ge=1, le=200, description=(
        "Preferred: confirm the N deepest hard candidates of the last clash_bbox run that are not checked yet "
        "(the app picks them; no need to copy ids). Call again to continue with the next ones."))
    pairs: list[list[int]] | None = Field(None, min_length=1, max_length=50,
                                          description="Specific pairs [a_id, b_id], for example one clash or two "
                                                      "suspected duplicates.")
    min_volume_cm3: float = Field(1.0, ge=0)

    @model_validator(mode="after")
    def _one_source(self) -> "ClashSolidArgs":
        if (self.top_candidates is None) == (self.pairs is None):
            raise ValueError("Give either top_candidates or pairs.")
        return self


class ClashContextArgs(Args):
    pairs: list[list[int]] = Field(min_length=1, max_length=10,
                                   description="Clash pairs [a_id, b_id] to inspect (most important first).")
    context_radius_m: float = Field(3.0, gt=0, le=10, description="Radius around the clash point for nearby elements.")
    max_context: int = Field(60, ge=0, le=200,
                             description="Nearby elements to include in the 3D view (insulation is added last).")


class CreateClashViewArgs(Args):
    pairs: list[list[int]] = Field(min_length=1, max_length=20, description="Clash pairs [a_id, b_id] to make views for.")
    context_radius_m: float = Field(3.0, gt=0, le=10,
                                    description="Section box half-size and nearby radius; use the same value as clash_context.")
    max_context: int = Field(60, ge=0, le=200, description="Nearby elements shown faded; same as clash_context.")
    keep_nearby: bool = Field(True, description="Show the same nearby elements as clash_context, faded.")
    open_first: bool = Field(True, description="Open the first created view in Revit.")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    display: str
    description: str
    args: type[Args]


SPECS = (
    ToolSpec("model_info", "Read Revit Model", "Model title, active view, levels and linked models.", NoArgs),
    ToolSpec("list_categories", "List Categories", "Physical model categories with element counts.", NoArgs),
    ToolSpec("list_types", "List Families and Types",
             "Compact 'family | type | count' lines per category; filter with name_contains.", ListTypesArgs),
    ToolSpec("get_elements", "Get Elements",
             "Elements of a selection set with category, family, type and bounding box (m).", GetElementsArgs),
    ToolSpec("get_bboxes", "Get Bounding Boxes", "Bounding boxes (m) of element ids.", GetBboxesArgs),
    ToolSpec("clash_bbox", "Find Clash Candidates",
             "Bounding-box clash candidates between set A and set B with tolerance/clearance. Saves all candidates "
             "(up to 500; offset only when has_more) and returns counts, exclusions, a by_type_pair overview and the "
             "deepest / closest rows. Candidates only: confirm with clash_solid top_candidates.", ClashBboxArgs),
    ToolSpec("clash_solid", "Confirm Clashes",
             "Exact solid intersection: intersects / clear / indeterminate with overlap volume (cm3). Use "
             "top_candidates to confirm the deepest unchecked candidates of the last clash_bbox run (up to 200 per "
             "call), or pairs for specific pairs (up to 50).", ClashSolidArgs),
    ToolSpec("clash_context", "Get Clash Context",
             "Context of up to 10 clash pairs: level, system, size, mark and comments of both elements, the clash "
             "point (m), overlap volume and the nearest elements. Also saves their 3D meshes for the 'Clash 3D' "
             "view, where the user can inspect each clash.", ClashContextArgs),
    ToolSpec("create_clash_view", "Create Clash Views in Revit",
             "CHANGES THE MODEL: creates one 3D view per clash pair in Revit ('VKT Clash <a> x <b>', replaced if it "
             "exists) with the same surroundings as clash_context: section box of context_radius_m around the clash "
             "point, A orange, B blue, the same nearby elements faded, everything else hidden. One undo step.", CreateClashViewArgs),
)

TOOL_DISPLAY_NAMES = {spec.name: spec.display for spec in SPECS}


def _response(status: str, **payload: Any) -> str:
    return json.dumps({"status": status, **payload}, ensure_ascii=False, default=str)


def _invoker(spec: ToolSpec) -> Any:
    async def invoke(_context: Any, raw: str) -> str:
        try:
            args = spec.args.model_validate_json(raw or "{}")
        except ValidationError as error:
            return _response("validation_error", tool=spec.name, details=error.errors(include_url=False))
        payload = args.model_dump(exclude_none=True)
        if spec.name == "clash_solid" and "top_candidates" in payload:
            return await _solid_from_report(payload["top_candidates"], payload["min_volume_cm3"])
        if spec.name == "clash_bbox":  # the report keeps every row; the agent only sees a compact summary
            payload["limit"] = 500
        try:
            result = await asyncio.to_thread(run_op, spec.name, **payload)
        except RevitRunError as error:
            text = str(error)
            argument_error = any(k in text for k in ("Missing or malformed", "exclude entries", "selection set needs"))
            hint = ("Fix the arguments and call the tool again." if argument_error else
                    "Check that Revit is open with the model active and the pyRevit Agent Host is on.")
            return _response("execution_error", tool=spec.name, details=text, hint=hint)
        except Exception as error:  # worker/transport failures must reach the agent as text
            return _response("execution_error", tool=spec.name, error_type=type(error).__name__, details=str(error))
        report.record(spec.name, payload, result)
        if spec.name == "clash_context":  # meshes go to Storage for the 3D view, not to the LLM
            result = report.compact_context(result)
        elif spec.name == "clash_bbox":  # full rows go to the report; a long tool output breaks the LLM stream
            result = _compact_bbox(result)
        return _response("ok", result=result)

    return invoke


def _compact_bbox(result: dict[str, Any]) -> dict[str, Any]:
    """What the agent sees from clash_bbox: counts, exclusions, overview and the most important rows, labelled."""
    labels = {e["id"]: f"{e['category']} | {e['family']} | {e['type']}" for e in result.get("elements", [])}
    clashes = result.get("clashes", [])
    hard = [c for c in clashes if c.get("kind") == "hard"]
    near = sorted((c for c in clashes if c.get("kind") == "clearance"), key=lambda c: c.get("gap_mm") or 0)

    def row(c: dict[str, Any]) -> dict[str, Any]:
        out = {"a": c["a"], "a_label": labels.get(c["a"], ""), "b": c["b"], "b_label": labels.get(c["b"], "")}
        out["depth_mm" if c.get("kind") == "hard" else "gap_mm"] = (
            c["depth_mm"] if c.get("kind") == "hard" else c.get("gap_mm"))
        return out

    keys = ("set_a_count", "set_b_count", "clash_count", "excluded", "offset", "returned", "has_more",
            "tolerance_mm", "clearance_mm", "by_type_pair")
    return {k: result[k] for k in keys if k in result} | {
        "hard_count": len(hard), "clearance_count": len(near),
        "deepest_hard": [row(c) for c in hard[:15]],
        "closest_clearance": [row(c) for c in near[:10]],
        "note": "All rows are saved in the 'Clash results' table; confirm hard ones with clash_solid top_candidates.",
    }


async def _solid_from_report(count: int, min_volume_cm3: float) -> str:
    """clash_solid on the deepest unchecked hard candidates, in batches of 50, with a compact answer."""
    pairs, remaining = report.unchecked_hard(count)
    if not pairs:
        return _response("ok", result={"checked": 0, "unchecked_hard_remaining": 0,
                                       "note": "No unchecked hard candidates: run clash_bbox first."})
    results: list[dict[str, Any]] = []
    for start in range(0, len(pairs), 50):
        batch = pairs[start:start + 50]
        try:
            result = await asyncio.to_thread(run_op, "clash_solid", pairs=batch, min_volume_cm3=min_volume_cm3)
        except Exception as error:
            return _response("execution_error", tool="clash_solid", details=str(error),
                             checked_before_error=len(results),
                             hint="Check that Revit is open with the model active and the pyRevit Agent Host is on.")
        report.record("clash_solid", {"pairs": batch}, result)
        results.extend(result.get("results", []))
    summary: dict[str, int] = {}
    for r in results:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    candidates = report.load().get("candidates", {})
    confirmed = []
    for r in results:
        if r["status"] == "clear":
            continue
        stored = candidates.get(f"{min(r['a'], r['b'])}-{max(r['a'], r['b'])}", {})
        confirmed.append(dict(r, depth_mm=stored.get("depth_mm")))
    confirmed.sort(key=lambda r: -(r.get("volume_cm3") or 0))
    return _response("ok", result={
        "checked": len(results), "summary": summary, "unchecked_hard_remaining": remaining,
        "confirmed_by_volume": confirmed[:30],
        "note": "Full list in the 'Clash results' table." if len(confirmed) > 30 else None,
    })


def get_tools() -> list[Any]:
    from agents import FunctionTool

    return [
        FunctionTool(
            name=spec.name,
            description=spec.description,
            params_json_schema=spec.args.model_json_schema(),
            on_invoke_tool=_invoker(spec),
            strict_json_schema=False,
        )
        for spec in SPECS
    ]
