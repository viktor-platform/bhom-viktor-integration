"""Keep the agent's state in VIKTOR entity storage, so the table reads what the agent saved.

Storage is the single source of truth: the atomic tools write here, and the table, the result tools and the
agent's answers read from here.

Keys (entity scope):
- ``epd-agent/session.json``: index of the current takeoff: materials, status, searches seen and proposals.
- ``epd-agent/results/<material>.json``: one record per material, written as soon as that material is matched
  (or fails): Revit data, proposal, accepted alternatives, error.
- ``epd-agent/revit-takeoff.json``: the last takeoff pulled from Revit, with a metadata summary.
- ``epd-agent/lca-result.json``: the last LCA gateway result, with the proposals it was run on.
- ``epd-agent/chart.json``: the chart the agent last asked for (kind, grouping, top N); the Chart view draws it.

Takeoff precedence: an uploaded file, else the last Revit pull. Before either, the session is empty.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import viktor as vkt

from .materials import read_takeoff_bytes
from .session import MatchingSession, takeoff_fingerprint

SESSION_KEY = "epd-agent/session.json"
REVIT_KEY = "epd-agent/revit-takeoff.json"
LCA_KEY = "epd-agent/lca-result.json"
RESULTS_PREFIX = "epd-agent/results/"
CHART_KEY = "epd-agent/chart.json"
NO_TAKEOFF_ID = "none"
NO_TAKEOFF_NAME = "No takeoff yet: ask the agent to pull the Revit model"


def _get(key: str) -> dict[str, Any] | None:
    try:
        return json.loads(vkt.Storage().get(key, scope="entity").getvalue_binary())
    except FileNotFoundError:
        return None


def _set(key: str, payload: dict[str, Any]) -> None:
    vkt.Storage().set(key, data=vkt.File.from_data(json.dumps(payload, allow_nan=False)), scope="entity")


def _delete(key: str) -> None:
    try:
        vkt.Storage().delete(key, scope="entity")
    except FileNotFoundError:
        pass


def current_takeoff(params: Any) -> tuple[str, bytes] | None:
    upload = getattr(params, "takeoff", None)
    if upload:
        return upload.filename, upload.file.getvalue_binary()
    pulled = _get(REVIT_KEY)
    if pulled:
        return f"{pulled['summary']['document']} (Revit pull)", pulled["takeoff_json"].encode("utf-8")
    return None


def takeoff_json_for(session: MatchingSession, params: Any) -> str:
    current = current_takeoff(params)
    if current is None:
        raise vkt.UserError("No takeoff yet: pull the Revit model first.")
    name, content = current
    if takeoff_fingerprint(content) != session.takeoff_id:
        raise vkt.UserError("The takeoff changed during this request; ask again.")
    return content.decode("utf-8-sig")


def new_session(name: str, content: bytes) -> MatchingSession:
    try:
        materials = read_takeoff_bytes(content)
    except (ValueError, UnicodeDecodeError) as error:
        raise vkt.UserError(f"The takeoff file is not BHoM JSON: {error}") from None
    if not materials:
        raise vkt.UserError("The takeoff has no materials with a name and volume.")
    return MatchingSession.from_materials(takeoff_fingerprint(content), name, materials)


def load_session(params: Any) -> MatchingSession:
    """The saved session for the current takeoff, or a new one when the takeoff changed."""
    current = current_takeoff(params)
    if current is None:
        return MatchingSession(NO_TAKEOFF_ID, NO_TAKEOFF_NAME, {})
    name, content = current
    saved = _get(SESSION_KEY)
    if saved and saved.get("takeoff_id") == takeoff_fingerprint(content):
        return MatchingSession.from_dict(saved)
    return new_session(name, content)


def save_session(session: MatchingSession) -> None:
    _set(SESSION_KEY, session.to_dict())


def result_key(material: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", material.lower()).strip("-")[:40]
    return f"{RESULTS_PREFIX}{slug}-{hashlib.sha1(material.encode('utf-8')).hexdigest()[:8]}.json"


def save_result(session: MatchingSession, material: str) -> None:
    """Write one material's record, then the index, so a finished material is visible at once."""
    _set(result_key(material), session.record(material))
    save_session(session)


def load_result(session: MatchingSession, material: str) -> dict[str, Any] | None:
    saved = _get(result_key(material))
    return saved if saved and saved.get("takeoff_id") == session.takeoff_id else None


def load_results(session: MatchingSession) -> list[dict[str, Any]]:
    """Every stored per-material record for the current takeoff."""
    records = []
    for file in vkt.Storage().list(prefix=RESULTS_PREFIX, scope="entity").values():
        record = json.loads(file.getvalue_binary())
        if record.get("takeoff_id") == session.takeoff_id:
            records.append(record)
    return records


def save_revit_pull(pull: dict[str, Any]) -> None:
    _set(REVIT_KEY, pull)


def revit_pull_summary() -> dict[str, Any] | None:
    pulled = _get(REVIT_KEY)
    return pulled["summary"] if pulled else None


def save_lca(payload: dict[str, Any]) -> None:
    _set(LCA_KEY, payload)


def load_lca(session: MatchingSession) -> dict[str, Any] | None:
    saved = _get(LCA_KEY)
    return saved if saved and saved.get("takeoff_id") == session.takeoff_id else None


def save_chart_spec(spec: dict[str, Any]) -> None:
    _set(CHART_KEY, spec)


def load_chart_spec() -> dict[str, Any] | None:
    return _get(CHART_KEY)


def clear_all() -> None:
    for key in (SESSION_KEY, LCA_KEY, CHART_KEY, *vkt.Storage().list(prefix=RESULTS_PREFIX, scope="entity")):
        _delete(key)
