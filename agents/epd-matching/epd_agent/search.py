"""Atomic, stateless similarity search over the installed EPD catalog.

One call = one query. The caller (an agent, a test, or the baseline planner)
runs as many independent queries as it wants and decides assignments later.

Score = 0.6 * BM25 (word tokens, normalised per query) + 0.4 * character
trigram cosine (catches spelling and naming variants such as
"glue-laminated" vs "Glulam"). Every hit carries its score parts so the caller
can see why something ranked where it did.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .catalog import EpdRecord

_TOKEN = re.compile(r"[a-z0-9]+")
# Synonyms bridge Revit/US/UK naming and BHoM dataset naming. Kept small and
# explicit: they expand the query only, never the catalogue.
SYNONYMS: dict[str, tuple[str, ...]] = {
    # Hyphens are removed before tokenising, so "In-Situ" and "Cast-in-Place"
    # become "insitu" and "castinplace".
    "castinplace": ("insitu",),
    "cip": ("insitu",),
    "readymix": ("insitu",),
    "rebar": ("reinforcement", "reinforcing"),
    "reinforcing": ("rebar",),
    "glulam": ("glued", "laminated"),
    "clt": ("cross", "laminated"),
    "crosslaminated": ("clt",),
    "aluminum": ("aluminium",),
    "drywall": ("plasterboard", "gypsum"),
    "plasterboard": ("gypsum", "drywall"),
    "gypsum": ("plasterboard",),
    "rockwool": ("stone", "mineral", "wool"),
    "mineralwool": ("mineral", "wool"),
    "cmu": ("concrete", "block"),
    "masonry": ("block", "brick"),
    "deck": ("decking",),
    "decking": ("deck",),
    "glazing": ("glass",),
    "structural": ("section",),
    "s355": ("steel", "section"),
    "a992": ("steel", "section"),
}
_STOP = {"and", "or", "the", "of", "per", "kg", "m3", "m2", "inc", "with", "for", "mm"}


_HYPHENATED = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+")


def tokens(text: str) -> list[str]:
    """Word tokens. Hyphenated words give both parts and the joined form, so
    "open-web" matches "Open Web" and "in-situ" matches "insitu"."""
    lowered = (text or "").lower()
    words = _TOKEN.findall(lowered)
    words += [match.replace("-", "") for match in _HYPHENATED.findall(lowered)]
    return [word for word in words if word not in _STOP and len(word) >= 2]


def expand(query_tokens: list[str]) -> list[str]:
    expanded = list(query_tokens)
    for token in query_tokens:
        expanded.extend(SYNONYMS.get(token, ()))
    return expanded


def trigrams(text: str) -> Counter[str]:
    cleaned = " " + " ".join(_TOKEN.findall((text or "").lower())) + " "
    return Counter(cleaned[i : i + 3] for i in range(len(cleaned) - 2))


def _cosine(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b[k] for k, v in a.items() if k in b)
    norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return dot / norm if norm else 0.0


@dataclass
class Filters:
    family: list[str] | None = None
    quantity_type: list[str] | None = None
    dataset: list[str] | None = None  # substring match on dataset_file, case-insensitive
    has_density: bool | None = None
    strength_min_mpa: float | None = None  # cylinder strength bounds
    strength_max_mpa: float | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Filters":
        data = data or {}
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})

    def accepts(self, record: EpdRecord) -> bool:
        if record.a1toa3 is None:
            return False
        if self.family and record.family not in self.family:
            return False
        if self.quantity_type and record.quantity_type not in self.quantity_type:
            return False
        if self.dataset and not any(d.lower() in record.dataset_file.lower() for d in self.dataset):
            return False
        if self.has_density is not None and (record.density_kg_m3 is not None) != self.has_density:
            return False
        if self.strength_min_mpa is not None or self.strength_max_mpa is not None:
            if record.strength_mpa is None:
                return False
            cylinder = record.strength_mpa[0]
            if self.strength_min_mpa is not None and cylinder < self.strength_min_mpa:
                return False
            if self.strength_max_mpa is not None and cylinder > self.strength_max_mpa:
                return False
        return True


@dataclass
class Hit:
    catalog_id: str
    name: str
    score: float
    bm25: float
    trigram: float
    record: EpdRecord = field(repr=False)
    bm25_raw: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        r = self.record
        return {
            "catalog_id": self.catalog_id,
            "name": self.name,
            "score": round(self.score, 4),
            "score_parts": {"bm25": round(self.bm25, 4), "trigram": round(self.trigram, 4)},
            "dataset": r.dataset_file,
            "family": r.family,
            "quantity_type": r.quantity_type,
            "density_kg_m3": r.density_kg_m3,
            "a1toa3": r.a1toa3,
            "strength_mpa": r.strength_mpa,
            "jurisdiction": r.jurisdiction,
            "reference_year": r.reference_year,
            "description": r.description[:200],
        }


class EpdIndex:
    """BM25 + trigram index over name, description and dataset title."""

    K1 = 1.4
    B = 0.75

    def __init__(self, records: list[EpdRecord]) -> None:
        self.records = records
        self.by_id = {r.catalog_id: r for r in records}
        self._docs: list[list[str]] = []
        self._tri: list[Counter[str]] = []
        df: Counter[str] = Counter()
        for r in records:
            # The name is repeated so it outweighs long descriptions.
            doc = tokens(f"{r.name} {r.name} {r.description} {r.dataset_title} {r.family}")
            self._docs.append(doc)
            self._tri.append(trigrams(r.name))
            df.update(set(doc))
        n = len(records)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self._avgdl = sum(len(d) for d in self._docs) / max(n, 1)

    def _bm25(self, query: list[str], i: int) -> float:
        doc = self._docs[i]
        counts = Counter(doc)
        score = 0.0
        for term in set(query):
            tf = counts.get(term, 0)
            if not tf:
                continue
            denom = tf + self.K1 * (1 - self.B + self.B * len(doc) / self._avgdl)
            score += self._idf.get(term, 0.0) * tf * (self.K1 + 1) / denom
        return score

    def search(self, query: str, filters: Filters | dict[str, Any] | None = None, k: int = 10) -> list[Hit]:
        flt = filters if isinstance(filters, Filters) else Filters.from_dict(filters)
        q_tokens = expand(tokens(query))
        if not q_tokens:
            return []
        q_tri = trigrams(query)
        raw: list[tuple[int, float, float]] = []
        for i, record in enumerate(self.records):
            if not flt.accepts(record):
                continue
            bm25 = self._bm25(q_tokens, i)
            tri = _cosine(q_tri, self._tri[i])
            if bm25 > 0 or tri >= 0.25:
                raw.append((i, bm25, tri))
        # BM25 is normalised by the best candidate of this query, so 1.0 means
        # "best lexical match available", whatever the query length.
        top = max((b for _, b, _ in raw), default=0.0) or 1.0
        hits = [
            Hit(self.records[i].catalog_id, self.records[i].name, 0.6 * b / top + 0.4 * t, b / top, t, self.records[i], b)
            for i, b, t in raw
        ]
        hits.sort(key=lambda h: (-h.score, h.name.lower()))
        return hits[:k]

    def get(self, catalog_id: str) -> EpdRecord | None:
        return self.by_id.get(catalog_id)
