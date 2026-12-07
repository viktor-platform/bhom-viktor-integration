"""Model logic checks against the Grasshopper definition (no VIKTOR, Revit or BHoM needed)."""
import copy
import json
import math
from pathlib import Path

import pytest

from app.model import (DEFAULT_BAR_TYPES, analytical_model, bar_section, section_properties, DEFAULT_PANEL_TYPES, ModelError, Settings, build_model, he_area_m2,
                       levels, revit_job)

ROOT = Path(__file__).resolve().parents[1]


def model(**settings):
    return build_model(Settings(**settings), DEFAULT_BAR_TYPES, DEFAULT_PANEL_TYPES)


def test_levels_follow_the_grasshopper_series():
    assert levels(Settings()) == pytest.approx([-3.2, 0.0, 4.0, 7.3, 10.6, 13.9, 17.2])
    assert levels(Settings(ground_storey_m=5.0, storey_m=3.0)) == pytest.approx([-3.2, 0, 5, 8, 11, 14, 17])


def test_layout_counts_and_footprint():
    m = model()
    groups = [e["group"] for e in m["elements"]]
    assert groups.count("bar") == 94 and groups.count("panel") == 73
    xs = [p[0] for e in m["elements"] for p in e["points"]]
    ys = [p[1] for e in m["elements"] for p in e["points"]]
    assert (min(xs), max(xs), min(ys), max(ys)) == pytest.approx((0, 30.0, 0, 14.4))
    categories = {}
    for e in m["elements"]:
        categories[e["category"]] = categories.get(e["category"], 0) + 1
    assert categories == {"column": 46, "beam": 48, "wall": 63, "floor": 10}


def test_sliders_stretch_the_grid():
    m = model(bay_width_m=7.5, span_m=8.0)
    xs = [p[0] for e in m["elements"] for p in e["points"]]
    ys = [p[1] for e in m["elements"] for p in e["points"]]
    assert max(xs) == pytest.approx(37.5) and max(ys) == pytest.approx(16.0)


def test_he_areas_match_en_tables():
    assert he_area_m2("HE 200 A") * 1e4 == pytest.approx(53.8, abs=0.1)
    assert he_area_m2("HE 240 B") * 1e4 == pytest.approx(106.0, abs=0.1)
    assert he_area_m2("HE 300 A") * 1e4 == pytest.approx(112.5, abs=0.1)
    assert he_area_m2("HE 500 B") * 1e4 == pytest.approx(238.6, abs=0.1)


def test_volumes_by_material():
    totals = {r["material"]: r["volume"] for r in model()["by_material"]}
    assert sum(totals.values()) == pytest.approx(1058.97, abs=0.05)
    assert totals["C20/25"] == pytest.approx(345.6 * 0.07)  # topping of the topped hollow-core floor
    void = math.pi * 0.18 ** 2 / 4 / 0.24
    hollow = [r for r in model()["by_type"] if r["type"] == "23_FL_KANAALPLAATVLOER D=260 C45/55"][0]
    assert hollow["volume"] == pytest.approx(hollow["area"] * (0.26 - void))


def test_table_rows_must_match_the_layout():
    with pytest.raises(ModelError, match="6 bar types"):
        build_model(Settings(), DEFAULT_BAR_TYPES[:5], DEFAULT_PANEL_TYPES)
    rows = copy.deepcopy(DEFAULT_PANEL_TYPES)
    rows[0]["thickness_mm"] = 0
    with pytest.raises(ModelError, match="thickness"):
        build_model(Settings(), DEFAULT_BAR_TYPES, rows)


def test_revit_job_is_json_with_types_and_levels():
    job = revit_job(model(), replace_previous=True)
    json.dumps(job, allow_nan=False)
    assert job["op"] == "build" and job["replace_previous"] is True
    assert [lv["name"] for lv in job["levels"]] == ["-01", "00", "01", "02", "03", "04", "05"]
    names = {e["type_name"] for e in job["elements"]}
    assert len(names) == 19 and "22_WA_KZS WAND D=150 CS20" in names
    bar = next(e for e in job["elements"] if e["category"] == "beam")
    assert bar["section"]["shape"] in ("rect", "I") and len(bar["points"]) == 2


def test_extractor_reproduces_the_layout_when_the_gh_file_is_available():
    gh = Path.home() / "Downloads" / "20261202_GH BHoM_Model.gh"
    if not gh.exists():
        pytest.skip("Grasshopper source not on this machine")
    import importlib.util
    spec = importlib.util.spec_from_file_location("extract", ROOT / "tools" / "extract_gh_layout.py")
    extract = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extract)
    stored = json.loads((ROOT / "app" / "data" / "layout.json").read_text(encoding="utf-8"))
    assert extract.extract(gh) == stored


def test_analytical_model_references_are_consistent():
    m = model()
    a = analytical_model(m, Settings(), DEFAULT_PANEL_TYPES)
    json.dumps(a, allow_nan=False)
    node_ids = {n["id"] for n in a["nodes"]}
    sections = {sct["id"] for sct in a["sections"]}
    surfaces = {sp["id"] for sp in a["surface_properties"]}
    materials = {mt["name"] for mt in a["materials"]}
    assert len(a["bars"]) == 94 and len(a["panels"]) == 73
    assert all(b["start"] in node_ids and b["end"] in node_ids and b["section"] in sections for b in a["bars"])
    assert all(set(p["nodes"]) <= node_ids and p["property"] in surfaces for p in a["panels"])
    assert {sct["material"] for sct in a["sections"]} | {sp["material"] for sp in a["surface_properties"]} <= materials
    assert "C20/25" in materials  # topping layer
    assert a["supports"] == [] and a["loads"] == [] and a["load_cases"] == []
    assert len(node_ids) == len({(n["x"], n["y"], n["z"]) for n in a["nodes"]})  # shared nodes are merged


def test_he_section_constants_match_en_tables():
    sec = section_properties(bar_section({"name": "x", "kind": "Steel HE", "profile": "HE 300 A"}))
    assert sec["Iy"] * 1e8 == pytest.approx(18260, rel=0.002)
    assert sec["Iz"] * 1e8 == pytest.approx(6310, rel=0.002)
    assert sec["J"] * 1e8 == pytest.approx(85.17, rel=0.04)
