"""Runs without Revit or a worker: the gateway outputs are the revit-connector samples."""
from __future__ import annotations

import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import viktor as vkt
from viktor.testing import mock_GenericAnalysis

from app import Controller
from revit_gateway import OUTPUT_FILENAMES, REVIT_VERSIONS, build_request, pull_model

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def outputs() -> dict[str, BytesIO]:
    return {name: BytesIO((SAMPLES / name).read_bytes()) for name in OUTPUT_FILENAMES}


PARAMS = SimpleNamespace(categories=["Walls", "Floors"], document_name="", element_limit=2500, revit_version="2026")


class TemplateTests(unittest.TestCase):
    def test_request_matches_gateway_schema(self) -> None:
        request = build_request(["Floors", "Walls", "Walls"])
        self.assertEqual(request["filters"]["categories"], ["Floors", "Walls"])

    def test_supported_revit_versions(self) -> None:
        for version in REVIT_VERSIONS:
            self.assertEqual(build_request(["Walls"], revit_version=version)["revit_version"], version)
        with self.assertRaises(jsonschema.ValidationError):
            build_request(["Walls"], revit_version="2027")

    def test_unknown_category_is_rejected(self) -> None:
        with self.assertRaises(jsonschema.ValidationError):
            build_request(["Pipes"])

    @mock_GenericAnalysis(get_output_file=outputs())
    def test_pull_model_returns_parsed_outputs(self) -> None:
        result = pull_model(build_request(["Walls"]))
        self.assertEqual(set(result), set(OUTPUT_FILENAMES))
        self.assertEqual(result["takeoff.bhom.json"]["_t"], "BH.oM.Physical.Materials.GeneralMaterialTakeoff")

    @mock_GenericAnalysis(get_output_file=outputs())
    def test_takeoff_table(self) -> None:
        view = Controller.__dict__["takeoff_table"].__self__  # the view function without VIKTOR platform context
        result = view._view_function(Controller(), params=PARAMS)
        self.assertIsInstance(result, vkt.TableResult)

    @mock_GenericAnalysis(get_output_file=outputs())
    def test_download(self) -> None:
        self.assertIsInstance(Controller().download_takeoff(params=PARAMS), vkt.DownloadResult)


if __name__ == "__main__":
    unittest.main()
