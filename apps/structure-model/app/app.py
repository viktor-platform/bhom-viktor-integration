"""VIKTOR structure model: the 20261202_GH BHoM_Model Grasshopper definition as a VIKTOR app.

Inputs -> app/model.py (grid, levels, types, volumes) -> 3D view, quantity tables, and "Generate in Revit"
through pyRevit (Revit API) or BHoM (Revit adapter push via BHoMRevitGateway).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import viktor as vkt

from .model import (BAR_KINDS, analytical_model, DEFAULT_BAR_TYPES, DEFAULT_PANEL_TYPES, HE_PROFILES, MATERIALS, PANEL_KINDS,
                    CONCRETE_GRADES, ModelError, Settings, build_model, revit_job)
from .revit_client import RevitRunError, build_in_revit, push_with_bhom

VIEW_TEMPLATE = Path(__file__).resolve().parent / "views" / "structure_3d.html"
REVIT_RESULT_KEY = "structure_model_revit_run"
BACKENDS = ["pyRevit", "BHoM"]


class Parametrization(vkt.Parametrization):
    geometry = vkt.Section("Geometry")
    geometry.intro = vkt.Text(
        "# Structure model\n"
        "Stepped 5-storey test building (30 x 14.4 m, basement, two cores) as columns, beams, walls and floors, "
        "with a volume take-off per type and material. Same types as the Revit model `20261201_Structure_Model`; "
        "the element layout comes from the Grasshopper definition `20261202_GH BHoM_Model`. "
        "Openings and doors are left out."
    )
    geometry.note = vkt.Text("The layout is fixed; the sliders stretch it. The basement level stays at -3.2 m.")
    geometry.bay_width = vkt.NumberField("Bay width", min=4.0, max=9.0, step=0.1, default=6.0, suffix="m",
                                         variant="slider", flex=100)
    geometry.span = vkt.NumberField("Span", min=5.0, max=9.0, step=0.1, default=7.2, suffix="m",
                                    variant="slider", flex=100)
    geometry.ground_storey = vkt.NumberField("Ground storey height", min=3.0, max=6.0, step=0.1, default=4.0,
                                             suffix="m", variant="slider", flex=100)
    geometry.storey = vkt.NumberField("Storey height (upper levels)", min=2.8, max=4.5, step=0.1, default=3.3,
                                      suffix="m", variant="slider", flex=100)

    bars = vkt.Section("Column and beam types")
    bars.note = vkt.Text("One row per type in layout order (6 rows). Width and height apply to concrete "
                         "rectangles, the profile to steel HE sections.")
    bars.types = vkt.Table("Bar types", default=DEFAULT_BAR_TYPES)
    bars.types.name = vkt.TextField("Revit type name")
    bars.types.kind = vkt.OptionField("Section", options=BAR_KINDS)
    bars.types.profile = vkt.OptionField("HE profile", options=list(HE_PROFILES))
    bars.types.width_mm = vkt.NumberField("Width", suffix="mm")
    bars.types.height_mm = vkt.NumberField("Height", suffix="mm")
    bars.types.material = vkt.OptionField("Material", options=MATERIALS)

    panels = vkt.Section("Wall and floor types")
    panels.note = vkt.Text("One row per type in layout order (13 rows). Hollow-core voids are deducted from the "
                           "volume; the topping is counted in its own material.")
    panels.types = vkt.Table("Panel types", default=DEFAULT_PANEL_TYPES)
    panels.types.name = vkt.TextField("Revit type name")
    panels.types.kind = vkt.OptionField("Construction", options=PANEL_KINDS)
    panels.types.thickness_mm = vkt.NumberField("Thickness", suffix="mm")
    panels.types.material = vkt.OptionField("Material", options=MATERIALS)
    panels.types.topping_mm = vkt.NumberField("Topping", suffix="mm")
    panels.void_diameter = vkt.NumberField("Hollow-core void diameter", default=180, suffix="mm", min=1, flex=33)
    panels.void_spacing = vkt.NumberField("Hollow-core void spacing", default=240, suffix="mm", min=1, flex=33)
    panels.topping_material = vkt.OptionField("Topping material", options=CONCRETE_GRADES, default="C20/25", flex=33)

    analysis = vkt.Section("Analytical model")
    analysis.note = vkt.Text(
        "JSON with nodes, bars (start/end node, section, orientation), panels (corner nodes, surface property), "
        "section constants (A, Iy, Iz, J), surface properties (thickness, hollow-core voids, topping), materials "
        "(E, ν, density, strength) and levels, in SI units. Supports, releases and loads are not in the source "
        "model: their lists are empty."
    )
    analysis.download = vkt.DownloadButton("Download analytical model (JSON)", method="download_analytical")

    revit = vkt.Section("Generate in Revit")
    revit.note = vkt.Text(
        "Builds the model in the Revit project open on your computer, as one undo step, using the types above "
        "by name. **pyRevit** uses the Revit API through the VIKTOR Revit worker: it reuses or creates levels, "
        "creates missing wall/floor types and concrete column/beam types, and can replace a previous run. "
        "**BHoM** pushes Physical_oM columns, beams, walls and floors through the BHoM Revit adapter (Generic "
        "Worker key `bhom_revit_push`, BHoM listener active in Revit); it only adds elements, tagged so a pyRevit "
        "run with *Replace* removes them."
    )
    revit.backend = vkt.OptionField("Integration", options=BACKENDS, default="pyRevit", variant="radio-inline")
    revit.replace_previous = vkt.BooleanField("Replace the previous VIKTOR model (pyRevit only)", default=True)
    revit.generate = vkt.ActionButton("Generate in Revit", method="generate_in_revit", longpoll=True)
    revit.download = vkt.DownloadButton("Download Revit job (JSON)", method="download_job")


def _settings(params) -> Settings:
    return Settings(
        bay_width_m=float(params.geometry.bay_width), span_m=float(params.geometry.span),
        ground_storey_m=float(params.geometry.ground_storey), storey_m=float(params.geometry.storey),
        void_diameter_mm=float(params.panels.void_diameter or 0), void_spacing_mm=float(params.panels.void_spacing or 0),
        topping_material=params.panels.topping_material or "C20/25",
    )


def _rows(table) -> list[dict]:
    return [dict(row) for row in (table or [])]


def _model(params) -> dict:
    try:
        return build_model(_settings(params), _rows(params.bars.types), _rows(params.panels.types))
    except ModelError as error:
        raise vkt.UserError(str(error)) from None


def _payload(model: dict) -> str:
    elements = []
    for e in model["elements"]:
        item = {k: e[k] for k in ("id", "group", "category", "type_index", "type", "material", "points",
                                  "base_level", "top_level", "volume")}
        if e["group"] == "bar":
            item["section"] = e["section"]
            item["length"] = e["length"]
        else:
            item.update(thickness=e["thickness"], area=e["area"], normal=e["normal"], kind=e["kind"])
        elements.append(item)
    data = {"levels": model["levels"], "elements": elements}
    return json.dumps(data, allow_nan=False).replace("<", "\\u003c")


class Controller(vkt.Controller):
    label = "Structure model"
    parametrization = Parametrization

    @vkt.WebView("3D model", duration_guess=1)
    def structure_3d(self, params, **kwargs):
        html = VIEW_TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", _payload(_model(params)))
        return vkt.WebResult(html=html)

    @vkt.TableView("Quantities by type", duration_guess=1)
    def quantities_by_type(self, params, **kwargs):
        rows = _model(params)["by_type"]
        data = [[r["category"], r["type"], r["material"], r["count"],
                 round(r["length"], 1) if r["group"] == "bar" else "",
                 round(r["area"], 1) if r["group"] == "panel" else "", round(r["volume"], 2)] for r in rows]
        return vkt.TableResult(data, column_headers=["Category", "Type", "Material", "Count", "Length [m]",
                                                     "Area [m²]", "Volume [m³]"])

    @vkt.TableView("Quantities by material", duration_guess=1)
    def quantities_by_material(self, params, **kwargs):
        rows = _model(params)["by_material"]
        data = [[r["material"], round(r["volume"], 2), round(r["mass_t"], 1)] for r in rows]
        data.append(["Total", round(sum(r["volume"] for r in rows), 2), round(sum(r["mass_t"] for r in rows), 1)])
        return vkt.TableResult(data, column_headers=["Material", "Volume [m³]", "Mass [t]"])

    @vkt.DataView("Revit run", duration_guess=1)
    def revit_run(self, params, **kwargs):
        try:
            run = json.loads(vkt.Storage().get(REVIT_RESULT_KEY, scope="entity").getvalue())
        except FileNotFoundError:
            return vkt.DataResult(vkt.DataGroup(vkt.DataItem("Status", "Not generated yet: use Generate in Revit")))
        report = run["report"]
        items = [vkt.DataItem("Integration", run["backend"]), vkt.DataItem("Generated", run["time"])]
        if run["backend"] == "pyRevit":
            created = report.get("created", {})
            items += [vkt.DataItem("Revit model", report.get("model", "")),
                      vkt.DataItem("Elements created", sum(created.values()),
                                   subgroup=vkt.DataGroup(*[vkt.DataItem(k, v) for k, v in sorted(created.items())])),
                      vkt.DataItem("Previous elements deleted", report.get("deleted", 0)),
                      vkt.DataItem("Levels created", ", ".join(report.get("levels_created", [])) or "none"),
                      vkt.DataItem("Types created", len(report.get("types_created", [])))]
            missing, failed = report.get("missing_types", []), report.get("failed", [])
        else:
            items += [vkt.DataItem("Elements pushed", f"{report.get('pushed', 0)} of {report.get('requested', 0)}"),
                      vkt.DataItem("With a Revit id", report.get("with_revit_id", 0)),
                      vkt.DataItem("Levels created", report.get("levels_pushed", 0))]
            missing = []
            failed = [{"id": "", "error": e} for e in report.get("errors", [])]
        if missing:
            items.append(vkt.DataItem("Missing Revit types", len(missing), status=vkt.DataStatus.WARNING,
                                      status_message="; ".join(missing)[:400]))
        if failed:
            items.append(vkt.DataItem("Failed elements", len(failed), status=vkt.DataStatus.ERROR,
                                      status_message="; ".join(f"{f['id']} {f['error']}" for f in failed[:5])[:400]))
        return vkt.DataResult(vkt.DataGroup(*items))

    def generate_in_revit(self, params, **kwargs):
        job = revit_job(_model(params), bool(params.revit.replace_previous))
        backend = params.revit.backend or "pyRevit"
        try:
            report = build_in_revit(job) if backend == "pyRevit" else push_with_bhom(job)
        except RevitRunError as error:
            raise vkt.UserError(str(error)) from None
        run = {"backend": backend, "time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "report": report}
        vkt.Storage().set(REVIT_RESULT_KEY, data=vkt.File.from_data(json.dumps(run)), scope="entity")
        vkt.UserMessage.success(f"Revit model generated with {backend}. Open the 'Revit run' view for the report.")

    def download_analytical(self, params, **kwargs):
        data = analytical_model(_model(params), _settings(params), _rows(params.panels.types))
        return vkt.DownloadResult(json.dumps(data, indent=1, allow_nan=False), "structure-model-analytical.json")

    def download_job(self, params, **kwargs):
        job = revit_job(_model(params), bool(params.revit.replace_previous))
        return vkt.DownloadResult(json.dumps(job, indent=1), "structure-model-revit-job.json")
