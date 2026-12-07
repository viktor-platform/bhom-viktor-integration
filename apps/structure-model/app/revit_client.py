"""Sends the model to the Revit project open on the user's computer, through one of two integrations.

pyRevit (build_in_revit): the Revit API directly, through the pyRevit Agent Runtime.
  env STRUCTURE_REVIT_BACKEND:
    worker  (default) VIKTOR Revit worker: vkt.revit.RevitAnalysis runs run_agent.py, which calls
            `pyrevit agent run build_model.py --mode=modify` in the open Revit session
    local   runs run_agent.py with this Python on this machine (testing next to Revit, without VIKTOR)
BHoM (push_with_bhom): the Generic Worker key `bhom_revit_push` runs `BHoMRevitGateway.exe push`, which builds
  Structure_oM levels, bars and panels from the same job and pushes them through the BHoM Revit adapter
  (BHoM listener activated in Revit).
Both take the job from model.revit_job and return a report dict.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from io import BytesIO
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent.parent / "revit_scripts"
RUNNER = SCRIPTS / "run_agent.py"
TASK = SCRIPTS / "build_model.py"


class RevitRunError(RuntimeError):
    pass


def _job(inputs: dict[str, Any], timeout: int) -> dict[str, Any]:
    return {"mode": "modify", "title": "VIKTOR structure model", "timeout": timeout,
            "revit": os.environ.get("REVIT_TARGET") or None, "inputs": inputs}


def _run_worker(job: dict[str, Any], timeout: int) -> dict[str, Any]:
    import viktor as vkt

    analysis = vkt.revit.RevitAnalysis(
        script=vkt.File.from_path(RUNNER),
        files=[("revit_task.py", vkt.File.from_path(TASK)),
               ("job.json", BytesIO(json.dumps(job).encode()))],
        output_filenames=["output.json"],
    )
    analysis.execute(timeout=timeout + 60)
    output = analysis.get_output_file("output.json")
    if output is None:
        raise RevitRunError("The Revit worker returned no output.json. Is the Revit worker running in VIKTOR Desktop?")
    return json.loads(output.getvalue())


def _run_local(job: dict[str, Any], timeout: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="structure_") as folder:
        root = Path(folder)
        shutil.copy(RUNNER, root / "run_agent.py")
        shutil.copy(TASK, root / "revit_task.py")
        (root / "job.json").write_text(json.dumps(job), encoding="utf-8")
        subprocess.run([sys.executable, str(root / "run_agent.py")], capture_output=True, timeout=timeout + 60)
        output = root / "output.json"
        if not output.exists():
            raise RevitRunError("run_agent.py wrote no output.json.")
        return json.loads(output.read_text(encoding="utf-8"))


def build_in_revit(inputs: dict[str, Any], timeout: int = 600) -> dict[str, Any]:
    """Create the model in Revit (one undo step) and return the build report. Never retried: no double model."""
    job = _job(inputs, timeout)
    if os.environ.get("STRUCTURE_REVIT_BACKEND", "worker").lower() == "local":
        response = _run_local(job, timeout)
    else:
        response = _run_worker(job, timeout)
    if response.get("status") != "ok":
        error = response.get("error")
        message = error.get("message") if isinstance(error, dict) else error
        failures = "; ".join(f.get("description", "") for f in (response.get("failures") or [])[:3])
        raise RevitRunError(f"Revit run failed: {message}" + (f" | Revit says: {failures}" if failures else ""))
    if response.get("decision") not in ("committed", "no_changes", None):
        raise RevitRunError(f"Revit did not apply the model (decision: {response.get('decision')}).")
    return response["result"]


BHOM_EXECUTABLE_KEY = "bhom_revit_push"
BHOM_REQUEST = "revit-push-request.json"
BHOM_OUTPUTS = ("revit-push-result.json", "revit-events.json")


def push_with_bhom(inputs: dict[str, Any], timeout: int = 900) -> dict[str, Any]:
    """Push through the BHoM Revit adapter; returns the gateway result with its warnings and errors."""
    import viktor as vkt
    from viktor.external.generic import GenericAnalysis

    request = dict(inputs, job_id="structure-model")
    analysis = GenericAnalysis(
        files=[(BHOM_REQUEST, vkt.File.from_data(json.dumps(request).encode("utf-8")))],
        executable_key=BHOM_EXECUTABLE_KEY,
        output_filenames=list(BHOM_OUTPUTS),
    )
    analysis.execute(timeout=timeout)
    outputs = {}
    for name in BHOM_OUTPUTS:
        file = analysis.get_output_file(name)
        outputs[name] = json.loads(file.getvalue()) if file is not None else None
    events = (outputs["revit-events.json"] or {}).get("events", [])
    result = outputs["revit-push-result.json"]
    if result is None:
        errors = "; ".join(e.get("message", "") for e in events if e.get("severity") == "error")
        raise RevitRunError("The BHoM push failed" + (f": {errors}" if errors else ". Is bhom_revit_push in the "
                            "worker config and the BHoM listener active in Revit?"))
    result["warnings"] = [e.get("message", "") for e in events if e.get("severity") == "warning"][:20]
    return result
