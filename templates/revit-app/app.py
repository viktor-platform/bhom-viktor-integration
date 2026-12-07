"""Minimal VIKTOR app on top of the BHoM Revit gateway: pull the open Revit model and show its material takeoff.

Start here and replace the table with your own logic. The gateway contract is in revit_gateway.py.
"""
from __future__ import annotations

import json

import viktor as vkt

from revit_gateway import CATEGORIES, REVIT_VERSIONS, build_request, pull_model, takeoff_rows


class Parametrization(vkt.Parametrization):
    intro = vkt.Text(
        "Pulls the model open in Revit on your computer through BHoM. Needs the VIKTOR Generic Worker with the "
        "`bhom_revit` gateway installed (see gateways/README.md)."
    )
    revit_version = vkt.OptionField("Revit version", options=list(REVIT_VERSIONS), default="2026")
    categories = vkt.MultiSelectField("Revit categories", options=list(CATEGORIES), default=["Walls", "Floors"])
    document_name = vkt.TextField("Expected Revit document (optional)", default="")
    element_limit = vkt.IntegerField("Maximum elements", default=2500, min=1, max=10000)


class Controller(vkt.Controller):
    parametrization = Parametrization

    @staticmethod
    def _pull(params) -> dict:
        request = build_request(list(params.categories or []), document_name=params.document_name or "",
                                element_limit=params.element_limit, revit_version=params.revit_version)
        return pull_model(request)

    @vkt.TableView("Material takeoff", duration_guess=60)
    def takeoff_table(self, params, **kwargs):
        if not params.categories:
            raise vkt.UserError("Select at least one Revit category.")
        rows = takeoff_rows(self._pull(params)["takeoff.bhom.json"])
        return vkt.TableResult(
            [[r["material"], r["volume_m3"], r["mass_kg"], r["area_m2"], r["length_m"], r["count"]] for r in rows],
            column_headers=["Material", "Volume (m³)", "Mass (kg)", "Area (m²)", "Length (m)", "Count"],
        )

    def download_takeoff(self, params, **kwargs):
        takeoff = self._pull(params)["takeoff.bhom.json"]
        return vkt.DownloadResult(json.dumps(takeoff, indent=2), "takeoff.bhom.json")
