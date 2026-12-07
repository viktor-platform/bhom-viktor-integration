"""Parametric structure model: the Grasshopper logic of 20261202_GH BHoM_Model.gh in plain Python.

Layout (app/data/layout.json) is in grid units: x = bay index, y = span index, z = level index.
  x * bay width, y * span, z -> level height, where the levels are
  [-3.2 (basement), 0.0, ground storey height, + storey height x 4]   (index 0..6 = -01, 00, 01..05)
Bars are centrelines, panels are centre-plane outlines (as in BHoM Structure_oM).
Volumes follow BHoM SolidVolume: bar length x section area, panel area x volume per area (no overlap deduction).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

LAYOUT_PATH = Path(__file__).resolve().parent / "data" / "layout.json"

BASEMENT_LEVEL_M = -3.2
UPPER_LEVEL_COUNT = 5
LEVEL_NAMES = ["-01", "00", "01", "02", "03", "04", "05"]

CONCRETE_GRADES = ["C12/15", "C16/20", "C20/25", "C25/30", "C30/37", "C35/45", "C40/50", "C45/55", "C50/60",
                   "C55/67", "C60/75", "C70/85", "C80/95", "C90/105"]
STEEL_GRADES = ["S235", "S275", "S355", "S450"]
MASONRY = ["Calcium silicate CS20"]
MATERIALS = CONCRETE_GRADES + STEEL_GRADES + MASONRY

DENSITY = {**{g: 2400.0 for g in CONCRETE_GRADES}, **{g: 7850.0 for g in STEEL_GRADES}, "Calcium silicate CS20": 1850.0}

# EU HE profiles: h, b, tw, tf, r in mm (EN 10365). Area = 2 b tf + (h - 2 tf) tw + (4 - pi) r^2.
HE_PROFILES: dict[str, tuple[float, float, float, float, float]] = {
    "HE 100 A": (96, 100, 5, 8, 12), "HE 120 A": (114, 120, 5, 8, 12), "HE 140 A": (133, 140, 5.5, 8.5, 12),
    "HE 160 A": (152, 160, 6, 9, 15), "HE 180 A": (171, 180, 6, 9.5, 15), "HE 200 A": (190, 200, 6.5, 10, 18),
    "HE 220 A": (210, 220, 7, 11, 18), "HE 240 A": (230, 240, 7.5, 12, 21), "HE 260 A": (250, 260, 7.5, 12.5, 24),
    "HE 280 A": (270, 280, 8, 13, 24), "HE 300 A": (290, 300, 8.5, 14, 27), "HE 320 A": (310, 300, 9, 15.5, 27),
    "HE 340 A": (330, 300, 9.5, 16.5, 27), "HE 360 A": (350, 300, 10, 17.5, 27), "HE 400 A": (390, 300, 11, 19, 27),
    "HE 450 A": (440, 300, 11.5, 21, 27), "HE 500 A": (490, 300, 12, 23, 27), "HE 550 A": (540, 300, 12.5, 24, 27),
    "HE 600 A": (590, 300, 13, 25, 27),
    "HE 100 B": (100, 100, 6, 10, 12), "HE 120 B": (120, 120, 6.5, 11, 12), "HE 140 B": (140, 140, 7, 12, 12),
    "HE 160 B": (160, 160, 8, 13, 15), "HE 180 B": (180, 180, 8.5, 14, 15), "HE 200 B": (200, 200, 9, 15, 18),
    "HE 220 B": (220, 220, 9.5, 16, 18), "HE 240 B": (240, 240, 10, 17, 21), "HE 260 B": (260, 260, 10, 17.5, 24),
    "HE 280 B": (280, 280, 10.5, 18, 24), "HE 300 B": (300, 300, 11, 19, 27), "HE 320 B": (320, 300, 11.5, 20.5, 27),
    "HE 340 B": (340, 300, 12, 21.5, 27), "HE 360 B": (360, 300, 12.5, 22.5, 27), "HE 400 B": (400, 300, 13.5, 24, 27),
    "HE 450 B": (450, 300, 14, 26, 27), "HE 500 B": (500, 300, 14.5, 28, 27), "HE 550 B": (550, 300, 15, 29, 27),
    "HE 600 B": (600, 300, 15.5, 30, 27),
}

BAR_KINDS = ["Concrete rectangle", "Steel HE"]
PANEL_KINDS = ["Solid", "Hollow core", "Hollow core + topping"]

# Defaults = the Revit model 20261201_Structure_Model (row order = type index in the layout).
DEFAULT_BAR_TYPES = [
    {"name": "IHWG KOLOM 400x400 C45/55", "kind": "Concrete rectangle", "profile": "HE 200 A", "width_mm": 400, "height_mm": 400, "material": "C45/55"},
    {"name": "IHWG BALK 400x600 C45/55", "kind": "Concrete rectangle", "profile": "HE 200 A", "width_mm": 400, "height_mm": 600, "material": "C45/55"},
    {"name": "HEA200 S235", "kind": "Steel HE", "profile": "HE 200 A", "width_mm": 0, "height_mm": 0, "material": "S235"},
    {"name": "HEB240 S355", "kind": "Steel HE", "profile": "HE 240 B", "width_mm": 0, "height_mm": 0, "material": "S355"},
    {"name": "HE300A S355", "kind": "Steel HE", "profile": "HE 300 A", "width_mm": 0, "height_mm": 0, "material": "S355"},
    {"name": "HE500B S355", "kind": "Steel HE", "profile": "HE 500 B", "width_mm": 0, "height_mm": 0, "material": "S355"},
]
DEFAULT_PANEL_TYPES = [
    {"name": "16_WA_IHWG KELDERWAND D=300 C30/37", "kind": "Solid", "thickness_mm": 300, "material": "C30/37", "topping_mm": 0},
    {"name": "21_WA_IHWG WAND D=200 C30/37", "kind": "Solid", "thickness_mm": 200, "material": "C30/37", "topping_mm": 0},
    {"name": "22_WA_IHWG WAND D=200 C30/37", "kind": "Solid", "thickness_mm": 200, "material": "C30/37", "topping_mm": 0},
    {"name": "16_FL_IHWG KELDERVLOER D=400 C30/37", "kind": "Solid", "thickness_mm": 400, "material": "C30/37", "topping_mm": 0},
    {"name": "23_FL_IHWG VLOER D=300 C30/37", "kind": "Solid", "thickness_mm": 300, "material": "C30/37", "topping_mm": 0},
    {"name": "22_WA_IHWG KERNWAND D=200 C35/45", "kind": "Solid", "thickness_mm": 200, "material": "C35/45", "topping_mm": 0},
    {"name": "23_FL_BREEDPLAATVLOER D=280 C35/45", "kind": "Solid", "thickness_mm": 280, "material": "C35/45", "topping_mm": 0},
    {"name": "27_FL_BREEDPLAAT DAKVLOER D=280 C35/45", "kind": "Solid", "thickness_mm": 280, "material": "C35/45", "topping_mm": 0},
    {"name": "27_FL_IHWG TERRASVLOER D=300 C35/45", "kind": "Solid", "thickness_mm": 300, "material": "C35/45", "topping_mm": 0},
    {"name": "22_WA_IHWG KERNWAND D=250 C45/55", "kind": "Solid", "thickness_mm": 250, "material": "C45/55", "topping_mm": 0},
    {"name": "22_WA_KZS WAND D=150 CS20", "kind": "Solid", "thickness_mm": 150, "material": "Calcium silicate CS20", "topping_mm": 0},
    {"name": "23_FL_KANAALPLAATVLOER D=260 C45/55", "kind": "Hollow core", "thickness_mm": 260, "material": "C45/55", "topping_mm": 0},
    {"name": "23_FL_KANAALPLAATVLOER D=260+DRUKLAAG D=70", "kind": "Hollow core + topping", "thickness_mm": 260, "material": "C45/55", "topping_mm": 70},
]


class ModelError(ValueError):
    """An input the user can correct (shown as a VIKTOR UserError)."""


@dataclass(frozen=True)
class Settings:
    bay_width_m: float = 6.0
    span_m: float = 7.2
    ground_storey_m: float = 4.0
    storey_m: float = 3.3
    void_diameter_mm: float = 180.0
    void_spacing_mm: float = 240.0
    topping_material: str = "C20/25"


@lru_cache(maxsize=1)
def load_layout() -> dict:
    return json.loads(LAYOUT_PATH.read_text(encoding="utf-8"))


def levels(s: Settings) -> list[float]:
    """Level heights by index: basement, 0, then the Grasshopper Series(ground storey, storey height, 5)."""
    upper = [s.ground_storey_m + i * s.storey_m for i in range(UPPER_LEVEL_COUNT)]
    return [BASEMENT_LEVEL_M, 0.0] + upper


def to_world(point: list[float], s: Settings, heights: list[float]) -> list[float]:
    x, y, z = point
    level = int(round(z))
    if abs(z - level) > 1e-6 or not 0 <= level < len(heights):
        raise ModelError(f"Layout point {point} has no whole level index.")
    return [round(x * s.bay_width_m, 6), round(y * s.span_m, 6), round(heights[level], 6)]


def he_area_m2(profile: str) -> float:
    h, b, tw, tf, r = HE_PROFILES[profile]
    return (2 * b * tf + (h - 2 * tf) * tw + (4 - math.pi) * r * r) / 1e6


def bar_section(row: dict) -> dict:
    """Section description for volume, 3D view and Revit; dimensions in metres."""
    if row["kind"] == "Steel HE":
        profile = row.get("profile")
        if profile not in HE_PROFILES:
            raise ModelError(f"Bar type '{row['name']}': choose an HE profile.")
        h, b, tw, tf, r = HE_PROFILES[profile]
        return {"shape": "I", "profile": profile, "h": h / 1000, "b": b / 1000, "tw": tw / 1000, "tf": tf / 1000,
                "r": r / 1000, "area": he_area_m2(profile)}
    width, height = float(row.get("width_mm") or 0), float(row.get("height_mm") or 0)
    if width <= 0 or height <= 0:
        raise ModelError(f"Bar type '{row['name']}': width and height must be above 0 mm.")
    return {"shape": "rect", "b": width / 1000, "h": height / 1000, "area": width * height / 1e6}


def panel_layers(row: dict, s: Settings) -> list[dict]:
    """Material layers with their volume per m2 (m3/m2). Hollow-core voids are deducted as in BHoM."""
    thickness = float(row.get("thickness_mm") or 0) / 1000
    if thickness <= 0:
        raise ModelError(f"Panel type '{row['name']}': thickness must be above 0 mm.")
    if row["kind"] == "Solid":
        return [{"material": row["material"], "thickness": thickness, "volume_per_m2": thickness}]
    diameter, spacing = s.void_diameter_mm / 1000, s.void_spacing_mm / 1000
    if not 0 < diameter < thickness or spacing < diameter:
        raise ModelError("Hollow core: the void diameter must be smaller than the plank and the spacing.")
    void = math.pi * diameter ** 2 / 4 / spacing
    layers = [{"material": row["material"], "thickness": thickness, "volume_per_m2": thickness - void}]
    if row["kind"] == "Hollow core + topping":
        topping = float(row.get("topping_mm") or 0) / 1000
        if topping <= 0:
            raise ModelError(f"Panel type '{row['name']}': the topping must be above 0 mm.")
        layers.append({"material": s.topping_material, "thickness": topping, "volume_per_m2": topping})
    return layers


def _sub(a, b):
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def _norm(v):
    return math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)


def polygon_area(points: list[list[float]]) -> tuple[float, list[float]]:
    """Area and unit normal of a planar polygon (Newell's method)."""
    n = [0.0, 0.0, 0.0]
    for i, p in enumerate(points):
        q = points[(i + 1) % len(points)]
        n[0] += (p[1] - q[1]) * (p[2] + q[2])
        n[1] += (p[2] - q[2]) * (p[0] + q[0])
        n[2] += (p[0] - q[0]) * (p[1] + q[1])
    length = _norm(n)
    return length / 2, ([c / length for c in n] if length else [0.0, 0.0, 1.0])


def _check_rows(rows: list[dict], expected: int, label: str) -> None:
    if len(rows) != expected:
        raise ModelError(f"The layout has {expected} {label} types: keep exactly {expected} rows in the table "
                         f"(row order = type), now {len(rows)}.")
    for i, row in enumerate(rows):
        if not str(row.get("name") or "").strip():
            raise ModelError(f"{label.capitalize()} type row {i + 1} needs a name.")
        if row.get("material") not in MATERIALS:
            raise ModelError(f"{label.capitalize()} type '{row['name']}': choose a material.")


def build_model(s: Settings, bar_types: list[dict], panel_types: list[dict]) -> dict:
    """All elements in metres with type, material, geometry and volumes, plus summaries."""
    layout = load_layout()
    _check_rows(bar_types, len(layout["bars"]), "bar")
    _check_rows(panel_types, len(layout["panels"]), "panel")
    if min(s.bay_width_m, s.span_m, s.ground_storey_m, s.storey_m) <= 0:
        raise ModelError("Bay width, span and storey heights must be above 0 m.")
    heights = levels(s)
    elements: list[dict] = []

    for t, curves in sorted(layout["bars"].items(), key=lambda kv: int(kv[0])):
        row = bar_types[int(t)]
        section = bar_section(row)
        for i, curve in enumerate(curves):
            start, end = (to_world(p, s, heights) for p in (curve[0], curve[-1]))
            length = _norm(_sub(end, start))
            vertical = abs(start[0] - end[0]) < 1e-6 and abs(start[1] - end[1]) < 1e-6
            lo, hi = sorted((int(round(curve[0][2])), int(round(curve[-1][2]))))
            elements.append({
                "id": f"B{t}-{i + 1}", "group": "bar", "category": "column" if vertical else "beam",
                "type_index": int(t), "type": row["name"], "material": row["material"], "section": section,
                "points": [start, end], "length": round(length, 4),
                "base_level": LEVEL_NAMES[lo], "top_level": LEVEL_NAMES[hi],
                "layers": [{"material": row["material"], "volume": length * section["area"]}],
            })

    for t, outlines in sorted(layout["panels"].items(), key=lambda kv: int(kv[0])):
        row = panel_types[int(t)]
        layers = panel_layers(row, s)
        for i, outline in enumerate(outlines):
            points = [to_world(p, s, heights) for p in outline]
            area, normal = polygon_area(points)
            zs = sorted({int(round(p[2])) for p in outline})
            elements.append({
                "id": f"P{t}-{i + 1}", "group": "panel", "category": "floor" if abs(normal[2]) > 0.99 else "wall",
                "type_index": int(t), "type": row["name"], "kind": row["kind"], "material": row["material"],
                "points": points, "normal": [round(c, 6) for c in normal], "area": round(area, 4),
                "thickness": sum(layer["thickness"] for layer in layers),
                "base_level": LEVEL_NAMES[zs[0]], "top_level": LEVEL_NAMES[zs[-1]],
                "layers": [{"material": layer["material"], "volume": area * layer["volume_per_m2"]} for layer in layers],
            })

    for e in elements:
        e["volume"] = round(sum(layer["volume"] for layer in e["layers"]), 6)
    return {"levels": [{"name": n, "elevation": round(h, 4)} for n, h in zip(LEVEL_NAMES, heights)],
            "elements": elements, "by_type": summary_by_type(elements), "by_material": summary_by_material(elements)}


def summary_by_type(elements: list[dict]) -> list[dict]:
    rows: dict[tuple, dict] = {}
    for e in elements:
        key = (e["group"], e["type_index"])
        row = rows.setdefault(key, {"group": e["group"], "type_index": e["type_index"], "type": e["type"],
                                    "category": e["category"], "material": e["material"], "count": 0,
                                    "length": 0.0, "area": 0.0, "volume": 0.0})
        row["count"] += 1
        row["length"] += e.get("length", 0.0)
        row["area"] += e.get("area", 0.0)
        row["volume"] += e["volume"]
    return [rows[k] for k in sorted(rows)]


def summary_by_material(elements: list[dict]) -> list[dict]:
    totals: dict[str, float] = {}
    for e in elements:
        for layer in e["layers"]:
            totals[layer["material"]] = totals.get(layer["material"], 0.0) + layer["volume"]
    return [{"material": m, "volume": v, "mass_t": v * DENSITY[m] / 1000} for m, v in sorted(totals.items())]


def revit_job(model: dict, replace_previous: bool) -> dict:
    """Inputs for revit_scripts/build_model.py: levels and elements in metres with their Revit type names."""
    elements = []
    for e in model["elements"]:
        item = {"id": e["id"], "category": e["category"], "type_name": e["type"], "material": e["material"],
                "points": e["points"], "base_level": e["base_level"], "top_level": e["top_level"]}
        if e["group"] == "bar":
            item["section"] = e["section"]
        else:
            item["thickness"] = e["thickness"]
            item["kind"] = e["kind"]
        elements.append(item)
    return {"op": "build", "tag": "VIKTOR structure model", "replace_previous": bool(replace_previous),
            "levels": model["levels"], "elements": elements}


# ---------- analytical model export ----------

STEEL_FY_MPA = {"S235": 235.0, "S275": 275.0, "S355": 355.0, "S450": 440.0}  # EN 10025, t <= 40 mm


def material_properties(name: str) -> dict:
    """Mechanical properties in SI units (Pa, kg/m3). Concrete: EN 1992-1-1 table 3.1 (Ecm from fcm)."""
    if name in CONCRETE_GRADES:
        fck = float(name[1:].split("/")[0])
        ecm = 22e9 * ((fck + 8) / 10) ** 0.3
        return {"name": name, "kind": "concrete", "E": round(ecm, -6), "nu": 0.2, "alpha_T": 1e-5,
                "density": DENSITY[name], "fck": fck * 1e6, "fck_cube": float(name.split("/")[1]) * 1e6}
    if name in STEEL_GRADES:
        return {"name": name, "kind": "steel", "E": 210e9, "nu": 0.3, "alpha_T": 1.2e-5,
                "density": DENSITY[name], "fy": STEEL_FY_MPA[name] * 1e6}
    # calcium silicate masonry: values of the GenericIsotropicMaterial in the Grasshopper definition
    return {"name": name, "kind": "masonry", "E": 7e9, "nu": 0.2, "alpha_T": 8e-6, "density": DENSITY[name]}


def section_properties(section: dict) -> dict:
    """Section constants in m units. y = strong axis. Rectangle: exact A, I; J by the Saint-Venant series.
    HE: A, Iy, Iz and J including the root fillets (EN tables: A, Iy, Iz within 0.1 %, J within 3 %)."""
    if section["shape"] == "rect":
        b, h = section["b"], section["h"]
        a, c = max(b, h), min(b, h)
        j = a * c ** 3 * (1 / 3 - 0.21 * (c / a) * (1 - c ** 4 / (12 * a ** 4)))
        return {"shape": "rectangle", "b": b, "h": h, "A": b * h, "Iy": b * h ** 3 / 12, "Iz": h * b ** 3 / 12, "J": j}
    h, b, tw, tf, r = (section[k] for k in ("h", "b", "tw", "tf", "r"))
    hw = h - 2 * tf
    fillet = (1 - math.pi / 4) * r * r          # one root fillet
    e = (10 - 3 * math.pi) / (12 - 3 * math.pi) * r  # its centroid from the web/flange corner
    iy = (b * h ** 3 - (b - tw) * hw ** 3) / 12 + 4 * fillet * (h / 2 - tf - e) ** 2
    iz = (2 * tf * b ** 3 + hw * tw ** 3) / 12 + 4 * fillet * (tw / 2 + e) ** 2
    # St Venant torsion with fillets (ArcelorMittal / EN 10365 sales programme formula)
    a1 = -0.042 + 0.2204 * tw / tf + 0.1355 * r / tf - 0.0865 * r * tw / tf ** 2 - 0.0725 * tw ** 2 / tf ** 2
    d1 = ((tf + r) ** 2 + tw * (r + tw / 4)) / (2 * r + tf)
    j = 2 / 3 * b * tf ** 3 + 1 / 3 * hw * tw ** 3 + 2 * a1 * d1 ** 4 - 0.420 * tf ** 4
    return {"shape": "I", "profile": section["profile"], "h": h, "b": b, "tw": tw, "tf": tf, "r": r,
            "A": section["area"], "Iy": iy, "Iz": iz, "J": j}


def analytical_model(model: dict, s: Settings, panel_types: list[dict]) -> dict:
    """Nodes, bars, panels, sections, surface properties, materials and levels of the model (SI units).

    Bars are centrelines and panels centre-plane outlines; nodes are shared where coordinates coincide (1 mm).
    Supports, releases and loads are not defined in the source Grasshopper model and are exported empty."""
    nodes: dict[tuple, dict] = {}
    level_by_z = {round(lv["elevation"], 3): lv["name"] for lv in model["levels"]}

    def node(point: list[float]) -> str:
        key = tuple(round(c, 3) for c in point)
        if key not in nodes:
            nodes[key] = {"id": f"N{len(nodes) + 1}", "x": key[0], "y": key[1], "z": key[2],
                          "level": level_by_z.get(key[2])}
        return nodes[key]["id"]

    materials: dict[str, dict] = {}
    sections: dict[str, dict] = {}
    surfaces: dict[str, dict] = {}
    bars, panels = [], []

    for e in model["elements"]:
        if e["group"] == "bar":
            materials.setdefault(e["material"], material_properties(e["material"]))
            sections.setdefault(e["type"], dict(id=e["type"], material=e["material"],
                                                **section_properties(e["section"])))
            bars.append({"id": e["id"], "category": e["category"], "start": node(e["points"][0]),
                         "end": node(e["points"][1]), "section": e["type"], "orientation_angle": 0.0,
                         "fea_type": "Flexural", "release": None, "length": e["length"]})
        else:
            if e["type"] not in surfaces:
                row = panel_types[e["type_index"]]
                layers = panel_layers(row, s)
                for layer in layers:
                    materials.setdefault(layer["material"], material_properties(layer["material"]))
                prop = {"id": e["type"], "kind": row["kind"], "material": row["material"],
                        "thickness": layers[0]["thickness"],
                        "self_weight_thickness": layers[0]["volume_per_m2"]}
                if row["kind"] != "Solid":
                    prop.update(void_diameter=s.void_diameter_mm / 1000, void_spacing=s.void_spacing_mm / 1000,
                                span_direction="X")
                if len(layers) > 1:
                    prop.update(topping_thickness=layers[1]["thickness"], topping_material=layers[1]["material"])
                surfaces[e["type"]] = prop
            panels.append({"id": e["id"], "category": e["category"], "nodes": [node(p) for p in e["points"]],
                           "property": e["type"], "normal": e["normal"], "area": e["area"]})

    return {
        "schema": "viktor-structure-model/analytical@1",
        "source": load_layout()["source"],
        "units": {"length": "m", "force": "N", "stress": "Pa", "density": "kg/m3", "angle": "rad"},
        "axes": "global X = bays, Y = spans, Z up; bar local y = strong axis, orientation angle 0",
        "inputs": {"bay_width": s.bay_width_m, "span": s.span_m, "ground_storey_height": s.ground_storey_m,
                   "storey_height": s.storey_m},
        "levels": model["levels"],
        "materials": list(materials.values()),
        "sections": list(sections.values()),
        "surface_properties": list(surfaces.values()),
        "nodes": list(nodes.values()),
        "bars": bars,
        "panels": panels,
        "supports": [],
        "load_cases": [],
        "loads": [],
        "load_combinations": [],
        "notes": [
            "Supports, end releases, loads, load cases and combinations are not defined in the source model.",
            "Bars and panels share nodes only where their end points or corners coincide; panels are not meshed.",
            "Hollow-core floors: self_weight_thickness is the plank volume per m2 (voids deducted); "
            "the topping of a topped slab is a separate layer (topping_thickness, topping_material).",
            "Concrete density 2400 kg/m3 (plain concrete, as in the volume take-off); add reinforcement if needed.",
        ],
    }
