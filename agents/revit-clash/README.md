# Revit Clash Agent (VIKTOR + pyRevit Agent Runtime)

A chat agent that checks clashes and clearances in the Revit model open on the user's computer. It uses the
same agent runtime as the BHoM LCA agent (now in `archive/revit-lca-workflow-agent`), but its tools are small, read-only
Revit operations run through `pyrevit agent run`.

![Revit clash agent: chat and Clash 3D view](assets/clash-3d.png)

![Revit clash agent: clash results table](assets/clash-results.png)

## Layout

| File | Runs in | Purpose |
|---|---|---|
| `app.py` | VIKTOR | Chat + "Clash 3D" view + "Clash results" table |
| `views/clash_3d.html` | browser | three.js clash viewer (list, A/B/overlap/nearby meshes, element info on click) |
| `agent/runner.py` | VIKTOR | OpenAI Agents SDK runtime (VIKTOR LLM), streams tool progress |
| `agent/system_prompt.md` | VIKTOR | Agent instructions |
| `agent/tools.py` | VIKTOR | One FunctionTool per clash operation (pydantic args, JSON responses) |
| `agent/revit_client.py` | VIKTOR | Runs an operation: Revit worker (default) or local pyRevit |
| `agent/report.py` | VIKTOR | Candidates + solid results (table) and clash meshes (3D view) in Storage |
| `revit_scripts/run_agent.py` | Revit worker | Calls `pyrevit agent run`, picks the Revit session, reads `response.json` |
| `revit_scripts/clash_ops.py` | Revit | The operations (CPython; query mode, `create_clash_view` modify mode) |
| `harness.py` | local | Calls the agent tools exactly as the LLM does, without VIKTOR |

## Tools

`model_info`, `list_categories`, `list_types`, `get_elements`, `get_bboxes`, `clash_bbox`, `clash_solid`,
`clash_context`, `create_clash_view`. `clash_context` returns level, system, size, mark, comments, clash point and nearest elements to
the agent, and stores the meshes (elements, overlap solid, nearby elements, metres around the clash point) in
Storage (`revit_clash_geometry`, entity scope) for the "Clash 3D" view. About 3 s and 15-60 KB per clash.
`create_clash_view` is the only tool that changes the model: one Revit 3D view per pair ("VKT Clash <a> x <b>")
with the same context as `clash_context` (section box of `context_radius_m` around the clash point, A orange,
B blue, the same nearby elements faded, the rest hidden). It runs in modify mode as one undo step.
See `agent/system_prompt.md` for arguments and semantics (selection sets, tolerance vs clearance).

- Placeholders are excluded only with exact `"family | type"` pairs (`exclude`); `clash_bbox` reports what each pair
  removed (`excluded`). Whole-family exclusion is not offered to the LLM: gpt-oss used it to drop all rectangular ducts.
- `clash_solid(top_candidates=N)` confirms the N deepest unchecked candidates of the last `clash_bbox` run
  server-side, so the LLM never copies candidate ids by hand (it picked wrong pairs from long lists).
- Read-only Revit runs retry dropped connections; modify runs (`create_clash_view`) are never retried.
- The VIKTOR gpt-oss endpoint ends the stream early (`ModelBehaviorError`) when the input holds assistant text
  followed by a tool call. The runner therefore removes the agent's progress text from the input before each model
  call (the user still sees it). If a stream still drops, it resumes from the completed tool results (up to 2 times).

## Run locally without VIKTOR (harness)

Revit open with the model active, pyRevit 7 Agent Host on:

```
python harness.py model_info
python harness.py list_types "{\"categories\": [\"Ducts\"], \"name_contains\": [\"riser\"]}"
python harness.py clash_bbox @args.json
python harness.py demo
```

## Run in VIKTOR

```
viktor-cli install
viktor-cli start
```

The app always runs through the VIKTOR Revit worker (`worker_integrations = ["revit"]`, the Python worker in
VIKTOR Desktop, set up as in `viktor-revit-colour-by-category`). `CLASH_REVIT_BACKEND=local` is only used by
`harness.py` (it sets it itself) to test without VIKTOR; do not set it for the app. Set `REVIT_TARGET` (year or
pid) when several Revit sessions have a model open; with one model open the session is picked automatically.

## Notes

- The agent runtime traces every Python line, so loops in Revit are slow (~250 µs per iteration). Heavy work
  stays native: selection by `ElementMulticategoryFilter`, candidate search by `BoundingBoxIntersectsFilter`.
  Ducts x pipes/fittings/trays/conduits (1021 x 3614) takes ~8 s.
- Clearance rows report the bounding-box gap, a lower bound of the true gap.
- Linked models are not checked yet.
- Tested with Haiku sub-agents driving `harness.py` (two runs; their friction lists shaped the paging,
  `by_type_pair`, `name_contains`, the clearance semantics and the Revit session pick).
