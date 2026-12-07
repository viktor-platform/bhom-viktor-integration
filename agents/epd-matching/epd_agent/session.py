"""Matching state and the logic behind the agent's tools (no VIKTOR imports, so it is testable locally).

The agent searches as often as it needs, reads the candidates' metadata and
proposes one EPD per Revit material. A proposal is accepted only for an EPD a
search returned for that material, with a declared unit a volume takeoff can be
converted to (Mass with a density, or Volume).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from typing import Any

from .catalog import EpdRecord, load_snapshot
from .materials import RevitMaterial
from .search import EpdIndex

CONVERTIBLE = ("Mass", "Volume")
MAX_QUERIES_PER_CALL = 6
MAX_SEARCH_CALLS = 60
SEARCHES_PER_MATERIAL = 6
MAX_GROUP = 6  # materials per matching piece
CONFIDENCE = ("high", "medium", "low")
MAX_HIGH_SPREAD = 0.30  # shortlist disagreement above this caps confidence at medium
# Name parts that usually mark a specific use, mix or product: percentages ("80%") and letter-digit codes
# ("PAV2", "RC30", "75R"). A proposal whose EPD name has one the Revit data does not mention needs specific_ok.
SPECIFIC_CODE = re.compile(r"\d+(?:\.\d+)?\s?%|(?<![A-Za-z0-9])(?:[A-Za-z]{2,}\d+[A-Za-z]*|\d+[A-Z]{1,2})(?![A-Za-z0-9])")


class ToolError(Exception):
    """Returned to the agent as the tool result, so it can correct the call."""


@lru_cache(maxsize=1)
def epd_index() -> EpdIndex:
    return EpdIndex(load_snapshot())


def sources() -> list[str]:
    """Top-level dataset folders, usable as the search 'source' filter."""
    return sorted({r.dataset_file.replace("\\", "/").split("/")[0] for r in epd_index().records})


def takeoff_fingerprint(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()[:16]


@dataclass
class MatchingSession:
    takeoff_id: str
    takeoff_name: str
    materials: dict[str, dict[str, Any]]
    seen: dict[str, list[str]] = field(default_factory=dict)  # material -> catalog ids returned by searches
    proposals: dict[str, dict[str, Any]] = field(default_factory=dict)
    search_calls: int = 0
    proposals_made: list[str] = field(default_factory=list)  # every propose_epd call, in order
    failures: dict[str, str] = field(default_factory=dict)  # material -> why its last matching piece failed

    @classmethod
    def from_materials(cls, takeoff_id: str, takeoff_name: str, materials: list[RevitMaterial]) -> "MatchingSession":
        return cls(takeoff_id, takeoff_name, {m.name: m.to_dict() for m in materials})

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MatchingSession":
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    # -- tools ---------------------------------------------------------------
    def describe_materials(self) -> dict[str, Any]:
        rows = []
        for name, m in self.materials.items():
            proposal = self.proposals.get(name)
            rows.append({
                "name": name,
                "volume_m3": m["volume_m3"],
                "density_kg_m3": m["density_kg_m3"],
                "structural_type": m["structural_type"],
                "strength_mpa": m["strength_mpa"],
                "params": m["params"],
                "status": self.status_of(name),
                "proposed_epd": proposal["epd_name"] if proposal else None,
            })
        return {"takeoff": self.takeoff_name, "materials": rows, "sources": sources()}

    def search_epds(self, material: str, queries: list[str], source: str | None = None, count: int = 8) -> dict[str, Any]:
        """Run several independent queries; return the unique candidates with the queries that found them."""
        self._material(material)
        queries = [q.strip() for q in queries if q and q.strip()]
        if not queries:
            raise ToolError("Give at least one non-empty query.")
        if len(queries) > MAX_QUERIES_PER_CALL:
            raise ToolError(f"At most {MAX_QUERIES_PER_CALL} queries per call.")
        if source and source not in sources():
            raise ToolError(f"source must be one of: {', '.join(sources())}.")
        if self.search_calls >= self.search_budget():
            raise ToolError("Search budget used up: propose from the candidates already found.")
        self.search_calls += 1
        count = max(1, min(int(count), 15))
        filters = {"quantity_type": list(CONVERTIBLE), "dataset": [source] if source else None}
        found: dict[str, dict[str, Any]] = {}
        for query in queries:
            for rank, hit in enumerate(epd_index().search(query, filters, count), start=1):
                entry = found.setdefault(hit.catalog_id, {**_candidate(hit.record), "found_by": []})
                entry["found_by"].append(f"{query} (#{rank})")
        seen = self.seen.setdefault(material, [])
        seen.extend(cid for cid in found if cid not in seen)
        return {"material": material, "candidates": list(found.values()),
                "note": "Ordered by text similarity, not suitability: short names with unexplained codes often rank "
                        "first. Only Mass and Volume EPDs are listed: a volume takeoff cannot use other units."}

    def propose_epd(self, material: str, catalog_id: str, reason: str, confidence: str,
                    density_kg_m3: float | None = None, alternatives: list[str] | None = None,
                    specific_ok: bool = False) -> dict[str, Any]:
        m = self._material(material)
        if catalog_id not in self.seen.get(material, []):
            raise ToolError("Propose only an EPD that search_epds returned for this material. Copy catalog_id exactly.")
        alternatives = [a for a in dict.fromkeys(alternatives or []) if a != catalog_id]
        unseen = [a for a in alternatives if a not in self.seen.get(material, [])]
        if unseen:
            raise ToolError(f"alternatives must be catalog_ids search_epds returned for this material: {unseen}")
        record = epd_index().get(catalog_id)
        if record is None or record.a1toa3 is None:
            raise ToolError("This EPD has no A1-A3 climate value.")
        if record.quantity_type not in CONVERTIBLE:
            raise ToolError(f"{record.quantity_type} EPDs cannot use a volume takeoff.")
        if confidence not in CONFIDENCE:
            raise ToolError("confidence must be high, medium or low.")
        if not reason or not reason.strip():
            raise ToolError("Explain the choice in reason.")
        codes = self._unexplained_codes(m, material, record.name)
        if codes and not specific_ok:
            raise ToolError(
                f"'{record.name}' has {codes}, which the Revit data for this material does not mention. Such codes "
                "and percentages usually mean a specific use, mix, recycled content or product. Prefer a candidate "
                "without them; if this one is still the right product, call again with specific_ok=true and say in "
                "reason what the code means.")
        if density_kg_m3 is not None and not 1 <= float(density_kg_m3) <= 25000:
            raise ToolError("density_kg_m3 must be between 1 and 25000.")
        density, density_source = m["density_kg_m3"], "Revit"
        if not density and density_kg_m3:
            density, density_source = float(density_kg_m3), "agent"
        if not density and record.density_kg_m3:
            density, density_source = record.density_kg_m3, "EPD"
        if record.quantity_type == "Mass" and not density:
            raise ToolError("Mass EPD and no density in Revit or the EPD: give density_kg_m3 or pick another EPD.")
        factor = density if record.quantity_type == "Mass" else 1.0
        kg_co2e = float(m["volume_m3"]) * record.a1toa3 * factor
        spread = self._spread(m, record.a1toa3 * factor, alternatives)
        note = None
        if confidence == "high" and spread is not None and spread > MAX_HIGH_SPREAD:
            confidence = "medium"
            note = (f"Confidence lowered to medium: the shortlist differs by {spread:.0%} per m3 "
                    f"(more than {MAX_HIGH_SPREAD:.0%}). Mention this to the engineer.")
        self.proposals[material] = {
            "catalog_id": catalog_id,
            "epd_name": record.name,
            "dataset": record.dataset_file.replace("\\", "/"),
            "quantity_type": record.quantity_type,
            "a1toa3": record.a1toa3,
            "density_kg_m3": round(float(density), 1) if density else None,
            "density_source": density_source if density else "",
            "kg_co2e": round(kg_co2e, 1),
            "confidence": confidence,
            "reason": reason.strip(),
            "biogenic": record.a1toa3 < 0,
            "alternatives": alternatives,
            "spread_pct": None if spread is None else round(spread * 100),
        }
        self.proposals_made.append(material)
        self.failures.pop(material, None)
        out = {"material": material, "saved": self.proposals[material]}
        if note:
            out["note"] = note
        return out

    def adopt(self, previous: "MatchingSession") -> list[str]:
        """Keep proposals for materials that are still in the takeoff, recomputed with the new volumes."""
        kept = []
        for material, p in previous.proposals.items():
            if material not in self.materials:
                continue
            self.seen[material] = list(previous.seen.get(material, []))
            agent_density = p["density_kg_m3"] if p.get("density_source") == "agent" else None
            try:
                self.propose_epd(material, p["catalog_id"], p["reason"], p["confidence"], agent_density,
                                 p.get("alternatives"), specific_ok=True)
            except ToolError:
                continue
            kept.append(material)
        self.proposals_made.clear()
        return kept

    def choose_epd(self, material: str, catalog_id: str, reason: str,
                   density_kg_m3: float | None = None) -> dict[str, Any]:
        """Save the EPD the engineer picked from a search: it replaces the proposal, marked as the engineer's choice."""
        if not reason or not reason.strip():
            raise ToolError("Say why the engineer chose it in reason (their words).")
        self.propose_epd(material, catalog_id, "Engineer's choice: " + reason.strip(), "high", density_kg_m3,
                         specific_ok=True)
        self.failures.pop(material, None)
        return self.record(material)

    def update_proposal(self, material: str, density_kg_m3: float | None = None, confidence: str | None = None,
                        reason: str | None = None) -> dict[str, Any]:
        """Patch a saved proposal in place (same EPD, no new search)."""
        p = self.proposals.get(material)
        if p is None:
            raise ToolError(f"'{material}' has no proposal to update; match it first.")
        if density_kg_m3 is None and confidence is None and not reason:
            raise ToolError("Give density_kg_m3, confidence or reason to change.")
        if density_kg_m3 is not None:
            if not 1 <= float(density_kg_m3) <= 25000:
                raise ToolError("density_kg_m3 must be between 1 and 25000.")
            p["density_kg_m3"], p["density_source"] = round(float(density_kg_m3), 1), "engineer"
            if p["quantity_type"] == "Mass":
                p["kg_co2e"] = round(float(self.materials[material]["volume_m3"]) * p["a1toa3"] * p["density_kg_m3"], 1)
        if confidence is not None:
            if confidence not in CONFIDENCE:
                raise ToolError("confidence must be high, medium or low.")
            p["confidence"] = confidence
        if reason:
            p["reason"] = p["reason"] + " Update: " + reason.strip()
        return self.record(material)

    def status_of(self, name: str) -> str:
        if name in self.proposals:
            return "matched"
        return "failed" if name in self.failures else "pending"

    def record(self, name: str) -> dict[str, Any]:
        """Everything known about one material: the atomic result saved to storage per material."""
        m = self._material(name)
        p = self.proposals.get(name)
        index = epd_index()
        seen = [index.get(cid) for cid in self.seen.get(name, [])]
        return {
            "material": name,
            "takeoff_id": self.takeoff_id,
            "category": self.category(name),
            "status": self.status_of(name),
            "error": self.failures.get(name),
            "revit": m,
            "proposal": p,
            "alternatives": [_candidate(r) for r in (index.get(c) for c in (p or {}).get("alternatives", [])) if r],
            "candidates_seen": len([r for r in seen if r]),
        }

    def confidence_summary(self, names: list[str] | None = None) -> dict[str, Any]:
        """Counted facts for an answer, so the agent quotes them instead of counting: materials per confidence,
        failed, pending, biogenic, and the estimated total."""
        names = list(self.materials) if names is None else names
        by: dict[str, list[str]] = {"high": [], "medium": [], "low": []}
        for name in names:
            if name in self.proposals:
                by[self.proposals[name]["confidence"]].append(name)
        matched = sum(len(v) for v in by.values())
        return {
            "matched": matched,
            "of": len(names),
            "counts": {level: len(members) for level, members in by.items()},
            "medium": by["medium"],
            "low": by["low"],
            "failed": [n for n in names if self.status_of(n) == "failed"],
            "pending": [n for n in names if self.status_of(n) == "pending"],
            "biogenic": [n for n in names if self.proposals.get(n, {}).get("biogenic")],
            "estimate_kgco2e": round(sum(self.proposals[n]["kg_co2e"] for n in names if n in self.proposals), 1),
        }

    def status(self) -> dict[str, Any]:
        missing = [name for name in self.materials if name not in self.proposals]
        return {
            "proposed": len(self.proposals),
            "materials": len(self.materials),
            "missing": missing,
            "failed": {name: self.failures[name] for name in missing if name in self.failures},
            "search_calls": self.search_calls,
            "total_a1toa3_kg_co2e": round(sum(p["kg_co2e"] for p in self.proposals.values()), 1),
        }

    @staticmethod
    def _unexplained_codes(m: dict[str, Any], material: str, epd_name: str) -> list[str]:
        revit_text = " ".join([material, str(m.get("structural_type") or ""),
                               *(f"{k} {v}" for k, v in (m.get("params") or {}).items())]).lower().replace(" ", "")
        return [c for c in dict.fromkeys(SPECIFIC_CODE.findall(epd_name)) if c.lower().replace(" ", "") not in revit_text]

    def _spread(self, m: dict[str, Any], chosen_per_m3: float, alternatives: list[str]) -> float | None:
        """Relative range of kgCO2e per m3 over the chosen EPD and its shortlisted alternatives."""
        values = [chosen_per_m3]
        for catalog_id in alternatives:
            r = epd_index().get(catalog_id)
            if r is None or r.a1toa3 is None or r.quantity_type not in CONVERTIBLE:
                continue
            density = m["density_kg_m3"] or r.density_kg_m3
            if r.quantity_type == "Mass" and not density:
                continue
            values.append(r.a1toa3 * (density if r.quantity_type == "Mass" else 1.0))
        scale = max(abs(v) for v in values)
        if len(values) < 2 or scale == 0:
            return None
        return (max(values) - min(values)) / scale

    def groups(self, names: list[str], max_size: int = MAX_GROUP) -> list[tuple[str, list[str]]]:
        """Split materials into category pieces (Revit material class, else structural type), at most max_size each,
        so each piece can be matched by its own focused agent."""
        by_category: dict[str, list[str]] = {}
        for name in names:
            by_category.setdefault(self.category(name), []).append(name)
        pieces = []
        for category, members in sorted(by_category.items()):
            chunks = [members[i:i + max_size] for i in range(0, len(members), max_size)]
            for n, chunk in enumerate(chunks, start=1):
                pieces.append((category if len(chunks) == 1 else f"{category} {n}", chunk))
        return pieces

    def category(self, name: str) -> str:
        m = self._material(name)
        for value in (m["params"].get("material_class"), m["structural_type"]):
            value = str(value or "").strip()
            if value and not value.lower().startswith("generic"):
                return value
        return "Other"

    def search_budget(self) -> int:
        return max(MAX_SEARCH_CALLS, SEARCHES_PER_MATERIAL * len(self.materials))

    def _material(self, name: str) -> dict[str, Any]:
        if name not in self.materials:
            raise ToolError(f"Unknown material '{name}'. Use the exact names from describe_materials.")
        return self.materials[name]


def _candidate(r: EpdRecord) -> dict[str, Any]:
    return {
        "catalog_id": r.catalog_id,
        "name": r.name,
        "dataset": r.dataset_file.replace("\\", "/"),
        "quantity_type": r.quantity_type,
        "a1toa3": r.a1toa3,
        "density_kg_m3": r.density_kg_m3,
        "strength_mpa": r.strength_mpa,
        "jurisdiction": r.jurisdiction or r.dataset_location,
        "description": r.description[:140],
    }
