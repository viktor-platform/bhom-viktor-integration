"""BHoM gateways on the VIKTOR Generic Worker (Windows machine with Revit 2022-2026 + BHoM 9).

Executable keys, as configured in VIKTOR Desktop:
- ``bhom_revit``: BHoMRevitGateway.exe, pulls a snapshot and material takeoff from the open Revit model.
- ``bhom_lca``: BHoMLcaGateway.exe, runs the BHoM LCA on a takeoff and template materials.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import viktor as vkt
from viktor.external.generic import GenericAnalysis

from .bhom import lca_contracts, revit_contracts

REVIT_KEY = "bhom_revit"
LCA_KEY = "bhom_lca"
REVIT_CATEGORIES = sorted(revit_contracts.ALLOWED_CATEGORIES)
LCA_OUTPUTS = ("analysis-result.json", "bhom-results.json", "analysis-events.json", "runtime-manifest.json")


class WorkerError(RuntimeError):
    pass


def _text(file: Any) -> str:
    getter = getattr(file, "getvalue", None)
    content = getter() if callable(getter) else file
    return content.decode("utf-8-sig") if isinstance(content, bytes) else str(content)


def _execute(key: str, inputs: dict[str, str], outputs: list[str], timeout: int) -> dict[str, str]:
    analysis = GenericAnalysis(
        files=[(name, vkt.File.from_data(text.encode("utf-8"))) for name, text in inputs.items()],
        executable_key=key,
        output_filenames=outputs,
    )
    try:
        analysis.execute(timeout=timeout)
    except Exception as error:  # the SDK raises several types for worker failures and timeouts
        raise WorkerError(f"The '{key}' worker failed: {error}") from error
    return {name: _text(analysis.get_output_file(name)) for name in outputs}


def pull_revit_takeoff(categories: list[str] | None, element_limit: int, timeout: int = 600,
                       revit_version: str = revit_contracts.DEFAULT_REVIT_VERSION) -> dict[str, Any]:
    """Pull the open Revit model through BHoM: returns the takeoff JSON text and a small metadata summary."""
    request = revit_contracts.build_pull_request(
        document_name="",
        categories=categories or REVIT_CATEGORIES,
        include_parameters=True,
        element_limit=element_limit,
        revit_version=revit_version,
    )
    out = _execute(REVIT_KEY, {"revit-pull-request.json": request.to_json()},
                   ["takeoff.bhom.json", "revit-metadata.json"], timeout)
    takeoff = json.loads(out["takeoff.bhom.json"])
    metadata = json.loads(out["revit-metadata.json"])
    if takeoff.get("_t") != lca_contracts.TAKEOFF_TYPE or not takeoff.get("MaterialTakeoffItems"):
        raise WorkerError("The Revit gateway returned no material takeoff. Check that BHoM is active in Revit.")
    elements = metadata.get("elements", [])
    source = metadata.get("source") if isinstance(metadata.get("source"), dict) else {}
    return {
        "takeoff_json": out["takeoff.bhom.json"],
        "summary": {
            "document": source.get("document_name") or source.get("title") or takeoff.get("Name") or "Revit model",
            "elements": len(elements),
            "by_category": dict(Counter(e.get("category", "?") for e in elements).most_common()),
            "categories_requested": request.payload["filters"]["categories"],
            "element_limit": element_limit,
        },
    }


def run_lca(takeoff_json: str, templates: list[dict[str, Any]], project_name: str,
            gross_floor_area_m2: float | None, timeout: int = 900) -> dict[str, Any]:
    """Run the BHoM LCA gateway; returns the request and the validated normalized result."""
    takeoff = lca_contracts.portable_bhom_takeoff(json.loads(takeoff_json))
    takeoff_text = json.dumps(takeoff, separators=(",", ":"), ensure_ascii=False)
    templates_text = json.dumps(templates, separators=(",", ":"), ensure_ascii=False)
    request = lca_contracts.build_request(
        takeoff_json=takeoff_text,
        template_materials_json=templates_text,
        project_id="",
        project_name=project_name,
        gross_floor_area_m2=gross_floor_area_m2,
        modules=["A1toA3"],
        prioritise_template_materials=True,
    )
    out = _execute(LCA_KEY, {
        "analysis-request.json": request.to_json(),
        "takeoff.bhom.json": takeoff_text,
        "template-materials.bhom.json": templates_text,
    }, list(LCA_OUTPUTS), timeout)
    result = lca_contracts.validate_normalized_result(json.loads(out["analysis-result.json"]))
    return {"request": request.to_dict(), "result": result}
