"""Thin client for BHoMRevitGateway.exe through the VIKTOR Generic Worker.

Contract (see gateways/README.md):
- executable key ``bhom_revit`` in the worker's config.yaml
- input file ``revit-pull-request.json`` (schemas/revit-pull-request.schema.json)
- output files below; ``revit-metadata.json`` follows schemas/revit-metadata.schema.json and the
  ``*.bhom.json`` files are BHoM objects
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import jsonschema
import viktor as vkt
from viktor.external.generic import GenericAnalysis

EXECUTABLE_KEY = "bhom_revit"
REQUEST_FILENAME = "revit-pull-request.json"
OUTPUT_FILENAMES = (
    "revit-metadata.json",
    "revit-elements.bhom.json",
    "takeoff.bhom.json",
    "revit-events.json",
    "runtime-manifest.json",
)
SCHEMAS = Path(__file__).resolve().parent / "schemas"
REVIT_VERSIONS = ("2022", "2023", "2024", "2025", "2026")  # the years BHoM 9 supports
CATEGORIES = ("Walls", "Floors", "Structural Columns", "Structural Framing", "Roofs")


def _schema(name: str) -> dict[str, Any]:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def build_request(categories: list[str], *, document_name: str = "", element_limit: int = 2500,
                  revit_version: str = "2026") -> dict[str, Any]:
    """A pull request for the open Revit model, validated against the gateway schema."""
    request = {
        "schema_version": "1.0",
        "job_id": str(uuid.uuid4()),
        "operation": "pull_model_snapshot",
        "revit_version": revit_version,
        "expected_document_name": document_name.strip() or None,
        "filters": {"categories": sorted(set(categories))},
        "options": {
            "include_parameters": True,
            "include_material_takeoff": True,
            "include_geometry": False,
            "element_limit": element_limit,
        },
    }
    jsonschema.validate(request, _schema("revit-pull-request.schema.json"))
    return request


def _text(file: Any) -> str:
    content = file.getvalue() if hasattr(file, "getvalue") else file.read()
    return content.decode("utf-8") if isinstance(content, bytes) else str(content)


def pull_model(request: dict[str, Any], *, timeout_seconds: int = 300) -> dict[str, Any]:
    """Run the gateway and return its outputs as parsed JSON, keyed by file name."""
    analysis = GenericAnalysis(
        files=[(REQUEST_FILENAME, vkt.File.from_data(json.dumps(request).encode("utf-8")))],
        executable_key=EXECUTABLE_KEY,
        output_filenames=list(OUTPUT_FILENAMES),
    )
    analysis.execute(timeout=timeout_seconds)
    outputs = {name: json.loads(_text(analysis.get_output_file(name))) for name in OUTPUT_FILENAMES}
    jsonschema.validate(outputs["revit-metadata.json"], _schema("revit-metadata.schema.json"))
    return outputs


def takeoff_rows(takeoff: dict[str, Any]) -> list[dict[str, Any]]:
    """Material takeoff (BHoM GeneralMaterialTakeoff) as plain rows."""
    return [
        {
            "material": item.get("Material", {}).get("Name", ""),
            "volume_m3": item.get("Volume", 0.0),
            "mass_kg": item.get("Mass", 0.0),
            "area_m2": item.get("Area", 0.0),
            "length_m": item.get("Length", 0.0),
            "count": item.get("NumberItem", 0),
        }
        for item in takeoff.get("MaterialTakeoffItems", [])
    ]
