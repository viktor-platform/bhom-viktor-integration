from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from app.contracts import SUPPORTED_REVIT_VERSIONS, ContractError, build_pull_request

ROOT = Path(__file__).resolve().parents[1]


def load_json(path: str) -> object:
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def test_pull_request_matches_local_schema() -> None:
    request = build_pull_request(
        document_name="Sample Office 2026.rvt",
        categories=["Walls", "Floors"],
        include_parameters=True,
        element_limit=2500,
    ).payload
    schema = load_json("app/schemas/revit-pull-request.schema.json")

    Draft202012Validator(schema, format_checker=FormatChecker()).validate(request)
    assert request["operation"] == "pull_model_snapshot"
    assert request["revit_version"] == "2026"
    assert request["options"]["include_material_takeoff"] is True
    assert request["options"]["include_geometry"] is False


def test_every_supported_revit_version_matches_schema() -> None:
    schema = load_json("app/schemas/revit-pull-request.schema.json")
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    job_ids = set()
    for version in SUPPORTED_REVIT_VERSIONS:
        request = build_pull_request(
            document_name="",
            categories=["Walls"],
            include_parameters=True,
            element_limit=100,
            revit_version=version,
        ).payload
        validator.validate(request)
        assert request["revit_version"] == version
        job_ids.add(request["job_id"])
    assert len(job_ids) == len(SUPPORTED_REVIT_VERSIONS)
    assert schema["properties"]["revit_version"]["enum"] == list(SUPPORTED_REVIT_VERSIONS)


def test_unsupported_revit_version_is_rejected() -> None:
    with pytest.raises(ContractError, match="Unsupported Revit version"):
        build_pull_request(
            document_name="",
            categories=["Walls"],
            include_parameters=True,
            element_limit=100,
            revit_version="2027",
        )


def test_metadata_fixture_matches_local_schema() -> None:
    metadata = load_json("samples/revit-metadata.json")
    schema = load_json("app/schemas/revit-metadata.schema.json")

    Draft202012Validator(schema, format_checker=FormatChecker()).validate(metadata)
