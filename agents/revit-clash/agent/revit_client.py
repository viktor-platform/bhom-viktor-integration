"""Runs one clash operation (revit_scripts/clash_ops.py) in the Revit model open on the user's computer.

Backends (env CLASH_REVIT_BACKEND):
  worker  (default) VIKTOR Revit worker: vkt.revit.RevitAnalysis sends run_agent.py + clash_ops.py
  local   run run_agent.py with this Python on this machine (viktor-cli start next to Revit, or tests)
Both paths execute the same run_agent.py, so they behave the same.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent.parent / "revit_scripts"
RUNNER = SCRIPTS / "run_agent.py"
OPS = SCRIPTS / "clash_ops.py"


class RevitRunError(RuntimeError):
    pass


MODIFY_OPS = {"create_clash_view"}  # every other operation only reads the model


def _job(op: str, args: dict[str, Any], timeout: int) -> dict[str, Any]:
    return {
        "mode": "modify" if op in MODIFY_OPS else "query",
        "title": "VIKTOR clash " + op,
        "timeout": timeout,
        "revit": os.environ.get("REVIT_TARGET") or None,
        "inputs": dict(args, op=op),
    }


def _run_worker(job: dict[str, Any], timeout: int) -> dict[str, Any]:
    import viktor as vkt

    analysis = vkt.revit.RevitAnalysis(
        script=vkt.File.from_path(RUNNER),
        files=[("revit_task.py", vkt.File.from_path(OPS)),
               ("job.json", BytesIO(json.dumps(job).encode()))],
        output_filenames=["output.json"],
    )
    analysis.execute(timeout=timeout + 60)
    output = analysis.get_output_file("output.json")
    if output is None:
        raise RevitRunError("The Revit worker returned no output.json. Is the Revit worker running?")
    return json.loads(output.getvalue())


def _run_local(job: dict[str, Any], timeout: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="clash_") as folder:
        root = Path(folder)
        shutil.copy(RUNNER, root / "run_agent.py")
        shutil.copy(OPS, root / "revit_task.py")
        (root / "job.json").write_text(json.dumps(job), encoding="utf-8")
        subprocess.run([sys.executable, str(root / "run_agent.py")], capture_output=True, timeout=timeout + 60)
        output = root / "output.json"
        if not output.exists():
            raise RevitRunError("run_agent.py wrote no output.json.")
        return json.loads(output.read_text(encoding="utf-8"))


def run_op(op: str, timeout: int = 300, **args: Any) -> dict[str, Any]:
    """Run one clash operation and return its `result`; raises RevitRunError with Revit's message."""
    job = _job(op, args, timeout)
    backend = os.environ.get("CLASH_REVIT_BACKEND", "worker").lower()
    if backend == "local":
        response = _run_local(job, timeout)
    else:
        # A dropped HTTPS connection to VIKTOR should not end a whole check: retry read-only runs.
        # Modify runs are not retried, so a change is never applied twice.
        attempts = 1 if job["mode"] == "modify" else 3
        for attempt in range(1, attempts + 1):
            try:
                response = _run_worker(job, timeout)
                break
            except (ConnectionError, OSError) as error:
                if attempt == attempts:
                    raise RevitRunError(f"Connection to the VIKTOR worker failed {attempts} times: {error}") from error
                time.sleep(2 * attempt)
    if response.get("status") != "ok":
        error = response.get("error")
        message = error.get("message") if isinstance(error, dict) else error
        failures = "; ".join(f.get("description", "") for f in (response.get("failures") or [])[:3])
        raise RevitRunError(f"Revit run failed: {message}" + (f" | Revit says: {failures}" if failures else ""))
    if job["mode"] == "modify" and response.get("decision") not in ("committed", "no_changes"):
        raise RevitRunError(f"Revit did not apply the change (decision: {response.get('decision')}).")
    return response["result"]
