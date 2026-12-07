# EPD matching agent (Revit LCA agent)

A VIKTOR chat agent that pulls the open Revit model through BHoM, proposes a BHoM EPD for every Revit material for
the engineer to approve, runs the BHoM LCA (A1-A3) and answers questions about the results. It runs on the VIKTOR
built-in LLM. Revit and the LCA run on the Windows Generic Worker through the `bhom_revit` and `bhom_lca` gateways
(see [`gateways/`](../../gateways/README.md)).

![EPD matching agent: chat and chart](assets/agent-chat.png)

![EPD matching agent: EPD proposals and LCA table](assets/epd-proposals.png)

## Layout

| Path | Purpose |
|---|---|
| `app.py` | Chat, "EPD proposals and LCA" table and chart views |
| `epd_agent/agent.py` | Agent instructions and tools (identify materials, propose EPDs, run LCA, charts) |
| `epd_agent/workers.py` | Generic Worker calls (`bhom_revit` pull, `bhom_lca` run) |
| `epd_agent/bhom/` | Gateway request/result contracts; `schemas/` is synced from `gateways/schemas/` |
| `epd_agent/data/` | EPD snapshot built from the installed BHoM datasets |
| `samples/takeoff.bhom.json` | Sample takeoff for the tests |
| `scripts/build_catalog.py` | Rebuilds the EPD snapshot after BHoM datasets change |

## Run

```powershell
viktor-cli install
viktor-cli start
```

The agent starts empty: ask it to pull the open Revit model, or upload a BHoM takeoff. Try
*"Pull the Revit model"*, *"Propose an EPD for every material and run the LCA"*, then *"Which materials contribute most?"*. A live pull needs
Revit open with the BHoM listener active and the Generic Worker running.

## Checks

```powershell
venv\Scripts\python.exe -m unittest
python ..\..\gateways\scripts\sync-schemas.py --check
```

The installed EPD datasets (ICE, Quartz, EC3, ...) only report A1toA3, and raw Revit material names can rank the
wrong EPD first, so the engineer approves every proposal before the LCA is used.
