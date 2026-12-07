"""BHoM EnvironmentalProductDeclaration catalogue: read the installed datasets, or the app's snapshot.

The app does not need BHoM installed: ``scripts/build_catalog.py`` reads the
installed datasets once and writes ``data/epd_catalog.json`` (metadata and
climate values only), which the app searches.

BHoM installs its LCA datasets as JSON files under
``C:\\ProgramData\\BHoM\\Datasets\\LifeCycleAssessment``. Each file is a
``BH.oM.Data.Library.Dataset`` whose ``Data`` holds the EPDs. The EPD's
``BHoM_Guid`` is the same ``catalog_id`` the lookup gateway returns, so a match
made here can be approved in the mapping app unchanged.
"""

from __future__ import annotations

import gzip
import json
import math
import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

SNAPSHOT = Path(__file__).resolve().parent / "data" / "epd_catalog.json"
FULL_EPDS = SNAPSHOT.with_name("epd_full.json.gz")  # complete BHoM EPD objects, for the LCA templates
DEFAULT_ROOT = Path(r"C:\ProgramData\BHoM\Datasets\LifeCycleAssessment")
EPD_TYPE = "BH.oM.LifeCycleAssessment.MaterialFragments.EnvironmentalProductDeclaration"
CLIMATE_TOTAL = "ClimateChangeTotalMetric"
MODULES = ("A1", "A2", "A3", "A1toA3", "A4", "A5", "B1", "C1", "C2", "C3", "C4", "D")

# Dataset files and folders that describe a material family. Used as metadata,
# never as the only reason for a match.
_FAMILY_HINTS: tuple[tuple[str, str], ...] = (
    ("concrete", "concrete"),
    ("cementmortar", "concrete"),
    ("cement", "concrete"),
    ("steel", "metal"),
    ("aluminium", "metal"),
    ("metal", "metal"),
    ("timber", "timber"),
    ("wood", "timber"),
    ("glass", "glass"),
    ("masonry", "masonry"),
    ("brick", "masonry"),
    ("clay", "masonry"),
    ("insulation", "insulation"),
    ("plaster", "plaster"),
    ("gypsum", "plaster"),
    ("plastic", "plastic"),
    ("stone", "stone"),
)


@dataclass(frozen=True)
class EpdRecord:
    catalog_id: str
    name: str
    dataset_name: str
    dataset_file: str
    dataset_title: str
    dataset_location: str
    family: str
    epd_type: str
    quantity_type: str
    density_kg_m3: float | None
    climate_modules: dict[str, float]
    description: str = ""
    manufacturer: str = ""
    plant_name: str = ""
    jurisdiction: str = ""
    reference_year: int | None = None
    lifespan_years: float | None = None
    strength_mpa: tuple[float, float] | None = None
    epd: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def a1toa3(self) -> float | None:
        return self.climate_modules.get("A1toA3")

    def summary(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("epd")
        return data


_STRENGTH = re.compile(r"(?<![\d.])(\d{2,3})\s*/\s*(\d{2,3})(?![\d.])")


def parse_strength(text: str) -> tuple[float, float] | None:
    """Return a concrete strength class (cylinder, cube) found in text, e.g. 28/35."""
    match = _STRENGTH.search(text or "")
    if not match:
        return None
    first, second = float(match.group(1)), float(match.group(2))
    if not (8 <= first <= 120 and first < second <= 140):
        return None
    return first, second


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _family(path: Path, root: Path) -> str:
    key = re.sub(r"[^a-z]", "", str(path.relative_to(root)).lower())
    for hint, family in _FAMILY_HINTS:
        if hint in key:
            return family
    return "other"


def _record(epd: dict[str, Any], dataset: dict[str, Any], path: Path, root: Path) -> EpdRecord:
    fragments = epd.get("Fragments") or []
    additional = next((f for f in fragments if str(f.get("_t", "")).endswith("AdditionalEPDData")), {})
    density_fragment = next((f for f in fragments if str(f.get("_t", "")).endswith("EPDDensity")), {})
    climate = next(
        (m for m in epd.get("EnvironmentalMetrics") or [] if str(m.get("_t", "")).endswith(CLIMATE_TOTAL)),
        {},
    )
    modules = {key: value for key in MODULES if (value := _finite(climate.get(key))) is not None}
    source = dataset.get("SourceInformation") or {}
    name = str(epd.get("Name") or "")
    description = str(additional.get("Description") or "")
    year = _finite(additional.get("ReferenceYear"))
    return EpdRecord(
        catalog_id=str(epd.get("BHoM_Guid") or ""),
        name=name,
        dataset_name=path.stem,
        dataset_file=str(path.relative_to(root)),
        dataset_title=str(source.get("Title") or dataset.get("Name") or path.stem),
        dataset_location=str(source.get("Location") or ""),
        family=_family(path, root),
        epd_type=str(epd.get("Type") or ""),
        quantity_type=str(epd.get("QuantityType") or ""),
        density_kg_m3=_finite(density_fragment.get("Density")),
        climate_modules=modules,
        description=description,
        manufacturer=str(additional.get("Manufacturer") or ""),
        plant_name=str(additional.get("PlantName") or ""),
        jurisdiction=str(additional.get("Jurisdiction") or ""),
        reference_year=int(year) if year else None,
        lifespan_years=_finite(additional.get("LifeSpan")),
        strength_mpa=parse_strength(f"{name} {description}"),
        epd=epd,
    )


def load_catalog(root: Path = DEFAULT_ROOT) -> list[EpdRecord]:
    """Load every EPD under root, de-duplicated by BHoM_Guid (first file wins)."""
    records: dict[str, EpdRecord] = {}
    for path in sorted(root.rglob("*.json")):
        try:
            dataset = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        for item in dataset.get("Data") or []:
            if isinstance(item, dict) and item.get("_t") == EPD_TYPE:
                record = _record(item, dataset, path, root)
                if record.catalog_id and record.catalog_id not in records:
                    records[record.catalog_id] = record
    return list(records.values())


def write_snapshot(records: list[EpdRecord], path: Path = SNAPSHOT) -> None:
    payload = {"count": len(records), "records": [r.summary() for r in records]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False), encoding="utf-8")


def load_snapshot(path: Path = SNAPSHOT) -> list[EpdRecord]:
    records = []
    for data in json.loads(path.read_text(encoding="utf-8"))["records"]:
        strength = data.get("strength_mpa")
        data["strength_mpa"] = tuple(strength) if strength else None
        records.append(EpdRecord(**data))
    return records


def write_full_epds(records: list[EpdRecord], path: Path = FULL_EPDS) -> None:
    payload = json.dumps({r.catalog_id: r.epd for r in records}, separators=(",", ":"), allow_nan=False)
    path.write_bytes(gzip.compress(payload.encode("utf-8"), 9))


@lru_cache(maxsize=1)
def _full_epds(path: Path = FULL_EPDS) -> dict[str, dict[str, Any]]:
    return json.loads(gzip.decompress(path.read_bytes()))


def full_epd(catalog_id: str) -> dict[str, Any] | None:
    """The complete BHoM EnvironmentalProductDeclaration object, as the LCA gateway expects it."""
    return _full_epds().get(catalog_id)
