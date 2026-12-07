"""Worker script: runs revit_task.py in the open Revit model through the pyRevit Agent Runtime.

Reads job.json next to this file, passes the inputs as a file (the Windows command line is limited),
retries while Revit is busy and writes output.json from pyRevit's UTF-8 response.json.
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

root = Path(__file__).resolve().parent
job = json.loads((root / "job.json").read_text(encoding="utf-8"))

mode = job.get("mode", "query")
if mode not in ("query", "modify"):
    raise ValueError("Invalid mode: " + str(mode))
timeout = int(job.get("timeout", 300))

inputs_file = root / "task_inputs.json"
inputs_file.write_text(json.dumps(job.get("inputs", {}), ensure_ascii=False), encoding="utf-8")

pyrevit = (os.environ.get("REVIT_PYREVIT_EXE") or shutil.which("pyrevit")
           or os.path.expandvars(r"%APPDATA%\pyRevit-Master\bin\pyrevit.exe"))
command = [
    pyrevit, "agent", "run", str(root / "revit_task.py"),
    "--mode=" + mode,
    "--engine=cpython",
    "--title=" + str(job.get("title", "VIKTOR"))[:60],
    "--inputs=" + json.dumps({"inputs_file": str(inputs_file)}),
    "--timeout=" + str(timeout),
]
def running_revit_pids():
    """PIDs of the Revit.exe processes actually running (one fast tasklist call), or None if unknown."""
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Revit.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, timeout=15).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    pids = set()
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[0].lower().strip('"') == "revit.exe" and parts[1].isdigit():
            pids.add(parts[1])
    return pids


def pick_session():
    """With several Revit sessions open, target the only one that has a project open; else name them all.
    pyRevit keeps listing sessions of Revit windows closed long ago; querying each one costs ~1.5 s, so only
    live processes are considered, and a single live Revit is used directly."""
    try:
        status = subprocess.run([pyrevit, "agent", "status", "--json"], capture_output=True, timeout=30)
        sessions = json.loads(status.stdout.decode("utf-8", "replace") or "[]")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    live = running_revit_pids()
    if live is not None:
        sessions = [s for s in sessions if str(s.get("pid")) in live]
        if len(sessions) == 1:
            return str(sessions[0].get("pid"))
    if len(sessions) < 2:
        return None
    with_project, described = [], []
    for session in sessions:
        pid = str(session.get("pid"))
        try:
            ctx = subprocess.run([pyrevit, "agent", "context", "--revit=" + pid], capture_output=True, timeout=30)
            document = json.loads(ctx.stdout.decode("utf-8", "replace")).get("document") or {}
        except (OSError, ValueError, subprocess.TimeoutExpired):
            document = {}
        title = document.get("title") or "no model open"
        described.append(f"Revit {session.get('revit_version')} pid {pid}: {title}")
        if document and not document.get("is_family"):
            with_project.append(pid)
    if len(with_project) == 1:
        return with_project[0]
    raise SystemExit(json.dumps({"status": "error", "error": "Several Revit sessions have a model open; set "
                                 "REVIT_TARGET to a year or pid. " + "; ".join(described)}))


target = job.get("revit")
if not target:
    try:
        target = pick_session()
    except SystemExit as stop:
        (root / "output.json").write_text(str(stop.code), encoding="utf-8")
        raise
if target:
    command.append("--revit=" + str(target))


def read_response(raw):
    """stdout is in the OEM code page: use it only to find run_dir, then read the UTF-8 response.json."""
    text = raw.decode("utf-8", errors="replace")
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON in pyrevit output: " + text[:300])
    printed = json.loads(text[start:].replace(chr(0xFFFD), "?"))
    run_dir = printed.get("run_dir")
    if run_dir and (Path(run_dir) / "response.json").exists():
        stored = json.loads((Path(run_dir) / "response.json").read_text(encoding="utf-8"))
        stored.setdefault("run_dir", run_dir)
        printed = stored
    path = printed.get("result_path")
    if printed.get("result_truncated") and path and Path(path).exists():  # large results live in a file
        printed["result"] = json.loads(Path(path).read_text(encoding="utf-8"))
        printed["result_truncated"] = False
    return printed


def run():
    deadline = time.monotonic() + timeout + 30
    for attempt in range(4):
        try:
            process = subprocess.run(command, capture_output=True, timeout=max(5, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            return {"status": "error", "error": "pyRevit agent run timed out."}
        except FileNotFoundError:
            return {"status": "error", "error": "The worker could not find the pyRevit CLI."}
        try:
            response = read_response(process.stdout)
        except ValueError:
            message = (process.stderr or process.stdout).decode("utf-8", "replace").strip()
            return {"status": "error", "error": message or "The pyRevit CLI returned no JSON response."}
        busy = response.get("status") != "ok" and "revit_busy" in json.dumps(response.get("error"))
        if not busy or attempt == 3 or deadline - time.monotonic() <= 4:
            return response
        time.sleep(4)
    return {"status": "error", "error": "Revit stayed busy."}


(root / "output.json").write_text(json.dumps(run(), indent=2, ensure_ascii=False), encoding="utf-8")
