"""Describe each Revit material in a BHoM GeneralMaterialTakeoff.

Takeoff items repeat per element category, so items are aggregated by material
name. Everything the matcher may use is collected: Revit identity parameters
(class, description, comments, keywords, manufacturer), the structural
fragment type (Concrete, Steel, Timber...), densities and concrete strength.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .catalog import parse_strength

_IDENTITY_PARAMS = {
    "Material Type": "material_class",
    "Class": "material_class",
    "Description": "description",
    "Comments": "comments",
    "Keywords": "keywords",
    "Manufacturer": "manufacturer",
    "Model": "model",
    "Mark": "mark",
}
_STRUCTURAL_FAMILY = {
    "Concrete": "concrete",
    "Steel": "metal",
    "Aluminium": "metal",
    "Timber": "timber",
    "GenericIsotropicMaterial": "",
    "GenericOrthotropicMaterial": "",
}


@dataclass
class RevitMaterial:
    name: str
    volume_m3: float = 0.0
    element_count: int = 0
    density_kg_m3: float | None = None
    density_source: str = ""
    structural_type: str = ""
    family_hint: str = ""
    strength_mpa: tuple[float, float] | None = None
    params: dict[str, str] = field(default_factory=dict)

    def text(self) -> str:
        """All descriptive text, used by query planners."""
        parts = [self.name, *self.params.values(), self.structural_type]
        return " ".join(p for p in parts if p)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "volume_m3": round(self.volume_m3, 4),
            "element_count": self.element_count,
            "density_kg_m3": self.density_kg_m3,
            "density_source": self.density_source,
            "structural_type": self.structural_type,
            "family_hint": self.family_hint,
            "strength_mpa": self.strength_mpa,
            "params": self.params,
        }


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _absorb(target: RevitMaterial, material: dict[str, Any]) -> None:
    for prop in material.get("Properties") or []:
        kind = str(prop.get("_t", "")).rsplit(".", 1)[-1]
        density = _positive(prop.get("Density"))
        if kind == "SolidMaterial":
            # Revit's thermal asset density: the value Revit shows to users.
            if density and target.density_source != "thermal":
                target.density_kg_m3, target.density_source = density, "thermal"
        elif kind in _STRUCTURAL_FAMILY:
            target.structural_type = kind
            target.family_hint = _STRUCTURAL_FAMILY[kind] or target.family_hint
            if density and target.density_kg_m3 is None:
                target.density_kg_m3, target.density_source = density, "structural"
            cylinder = _positive(prop.get("CylinderStrength"))
            cube = _positive(prop.get("CubeStrength"))
            if cylinder and target.strength_mpa is None:
                # BHoM stores strength in Pa.
                c = cylinder / 1e6 if cylinder > 1e4 else cylinder
                k = (cube / 1e6 if cube > 1e4 else cube) if cube else round(c * 1.25)
                target.strength_mpa = (round(c, 1), round(k, 1))
    for fragment in material.get("Fragments") or []:
        if not str(fragment.get("_t", "")).endswith("RevitPulledParameters"):
            continue
        params = (fragment.get("Parameters") or {}).get("_v") or []
        for param in params:
            key = _IDENTITY_PARAMS.get(str(param.get("Name")))
            value = param.get("Value")
            if key and isinstance(value, str) and value.strip():
                target.params.setdefault(key, value.strip())
    if target.strength_mpa is None:
        target.strength_mpa = parse_strength(target.text())


def read_takeoff(path: Path) -> list[RevitMaterial]:
    return read_takeoff_data(json.loads(Path(path).read_text(encoding="utf-8-sig")))


def read_takeoff_bytes(content: bytes) -> list[RevitMaterial]:
    return read_takeoff_data(json.loads(content.decode("utf-8-sig")))


def read_takeoff_data(data: dict[str, Any]) -> list[RevitMaterial]:
    by_name: dict[str, RevitMaterial] = {}
    for item in data.get("MaterialTakeoffItems") or []:
        material = item.get("Material") or {}
        name = str(material.get("Name") or "").strip()
        if not name:
            continue
        entry = by_name.setdefault(name, RevitMaterial(name=name))
        entry.volume_m3 += float(item.get("Volume") or 0)
        entry.element_count += int(item.get("NumberItem") or 0)
        _absorb(entry, material)
    return sorted(by_name.values(), key=lambda m: -m.volume_m3)
