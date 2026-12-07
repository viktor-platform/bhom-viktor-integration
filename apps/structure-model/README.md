# Structure model

The Grasshopper definition `20261202_GH BHoM_Model.gh` as a VIKTOR app: a stepped 5-storey test building
(30 x 14.4 m, basement, two cores) with the types of the Revit model `20261201_Structure_Model`, a Three.js view,
volume take-off per type and material, and **Generate in Revit** through pyRevit or BHoM.

## What it does

| Grasshopper | App |
|---|---|
| 4 sliders (bay width, span, ground storey, storey height) | `Geometry` sliders, same ranges and defaults |
| Element table on the grid (internalised curves) | `app/data/layout.json`, extracted once by `tools/extract_gh_layout.py` |
| Scale NU + Series + List Item (grid and levels) | `model.levels` / `model.to_world` |
| ConcreteRectangleSection, EU HE sections + steel grade | `Column and beam types` table (6 rows, layout order) |
| ConstantThickness, HollowCore (Ø180 @ 240), ToppedSlab | `Wall and floor types` table (13 rows, layout order) |
| SolidVolume, AggregateVolumetricMaterialTakeoff | `Quantities by type` / `Quantities by material` |
| Extrude / Geometry3D preview | `3D model` (Three.js WebView: colour by material or type, filters, pick for details) |
| ETABS / Robot Push | `Generate in Revit` (pyRevit or BHoM) |

The layout is data, not rules: the sliders stretch the fixed layout (5 bays x 2 spans, levels -01 to 05) the same way
the Grasshopper definition does. Levels are `[-3.2, 0, ground storey, + storey height x 4]`. Volumes follow BHoM
`SolidVolume` (bar length x section area, panel area x volume per area; hollow-core voids deducted, no deduction at
junctions).

## Analytical model (JSON)

**Download analytical model (JSON)** writes `structure-model-analytical.json` (schema
`viktor-structure-model/analytical@1`, SI units): `levels`, `materials` (E, ν, α, density, fck / fy), `sections`
(A, Iy, Iz, J; HE constants include the root fillets), `surface_properties` (thickness, volume-equivalent thickness,
hollow-core voids and span direction, topping), `nodes` (merged at 1 mm), `bars` (start/end node, section,
orientation 0, Flexural) and `panels` (corner nodes, property, normal). `supports`, `load_cases`, `loads` and
`load_combinations` are empty because the Grasshopper model defines none; panels are not meshed.

## Generate in Revit

Both integrations take the same job (`model.revit_job`, also available as **Download Revit job (JSON)**) and use the
type names from the tables.

| | pyRevit (default) | BHoM |
|---|---|---|
| Path | VIKTOR Revit worker -> `revit_scripts/run_agent.py` -> `pyrevit agent run build_model.py --mode=modify` | Generic Worker key `bhom_revit_push` -> `BHoMRevitGateway.exe push` -> BHoM Revit adapter (Physical_oM elements) |
| Needs in Revit | pyRevit 7 Agent Host | BHoM listener activated (BHoM tab) |
| Levels | reuses a level at the same elevation (5 mm), else creates `VKT <name>` | pushes `VKT <name>` levels |
| Walls / floors | type with the exact name, else a duplicate of a basic type with one structural layer of the thickness and material | `Wall` / `Floor` with a one-layer `Construction` named after the type |
| Columns / beams | family type with the exact name; concrete rectangles: duplicate of a type with `b`/`h`; HE: a type named like the profile; **no family loaded: DirectShape** in the right category with the section geometry and a `DirectShapeType` named after the type | `Column` / `Beam` with a `ConstantFramingProperty` (rectangle or I profile) named after the type |
| Rerun | `Replace the previous VIKTOR model` deletes elements with Comments = `VIKTOR structure model` first; one undo step | adds elements only; they get the same Comments tag, so a pyRevit run with Replace removes them |

Tested on 2026-12-06 in Revit 2026.5 with an empty project (no structural families): pyRevit created 46 columns,
48 beams, 63 walls and 10 floors on 7 levels; reruns replace the model. The BHoM backend, run from the app with the
BHoM listener active, created the same 167 elements (all with a Revit id) in about 15 s; a following pyRevit run with
Replace removed them, leaving exactly one tagged model.

## Files

| File | Purpose |
|---|---|
| `app/app.py` | Parametrization, views, Revit button |
| `app/model.py` | Grid, levels, types, volumes, Revit job |
| `app/revit_client.py` | `build_in_revit` (pyRevit) and `push_with_bhom` (gateway) |
| `app/views/structure_3d.html` | Three.js view (three 0.185.1 from jsDelivr) |
| `app/data/layout.json` | 94 bar centrelines and 73 panel outlines in grid units |
| `revit_scripts/build_model.py` | Runs inside Revit (pyRevit Agent Runtime, modify mode) |
| `revit_scripts/run_agent.py` | Worker script, same as `agents/revit-clash` |
| `tools/extract_gh_layout.py` | Reads the `.gh` (GH_IO binary) without Grasshopper and writes `layout.json` |
| `../../gateways/src/BHoMRevitGateway/PushRunner.cs` | The gateway `push` command |

## Run

```powershell
viktor-cli install
viktor-cli start
```

- pyRevit: the Revit worker in VIKTOR Desktop (`worker_integrations = ["revit"]`), as for `agents/revit-clash`. Set
  `REVIT_TARGET` (year or pid) when several Revit sessions have a model open.
- BHoM: rebuild and install the Revit gateway (`gateways\scripts\build-revit.ps1`, `gateways\worker\install-all.ps1
  -Gateway revit`, or copy the published folder to `C:\Services\BHoMRevitGateway`), add `bhom_revit_push` from
  `gateways\worker\config.example.yaml` to the Generic worker (VIKTOR Desktop: Integrations -> Generic -> Configure,
  Save, then stop/start the worker), and activate the BHoM listener in Revit (BHoM tab; it resets when Revit restarts).
  Without the key the job fails with `Executable not defined in configuration file`. See
  `gateways\worker\revit\INSTALL.md`.
- Without VIKTOR, next to Revit: `$env:STRUCTURE_REVIT_BACKEND = "local"` and call `app.revit_client.build_in_revit`.

Tests: `python -m pytest tests` (model checks; the extractor check runs when the `.gh` is in `Downloads`).
Re-extract the layout after changing the Grasshopper table: `python -I tools/extract_gh_layout.py "<file>.gh"`.
