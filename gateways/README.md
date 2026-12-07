# BHoM gateways

Windows command-line programs that run BHoM on the user's machine. Each gateway reads one JSON request file
from its working folder and writes JSON result files next to it. It knows nothing about VIKTOR, so you can use
it on its own (scripts, CI, Grasshopper) or through the VIKTOR Generic Worker, which is how the apps in
`apps/` call it.

| Gateway | Command | Worker key | Used by |
|---|---|---|---|
| `BHoMRevitGateway.exe` (.NET Framework 4.8) | `pull`, `push`, `diagnose` | `bhom_revit`, `bhom_revit_push` | `apps/revit-connector`, `agents/epd-matching`, `apps/structure-model` |
| `BHoMMaterialLookupGateway.exe` (.NET 8) | `query`, `diagnose` | `bhom_material_lookup` | `apps/material-mapping` |
| `BHoMLcaGateway.exe` (.NET 8) | `run`, `diagnose` | `bhom_lca` | `apps/lca`, `agents/epd-matching` |

The Revit gateway covers a read-only BHoM pull by category with material takeoff, and `push`, which builds
levels and Physical_oM columns, beams, walls and floors from the structure-model job and pushes them through the
BHoM Revit adapter (the adapter refuses Structure_oM bars and panels). See
[docs/revit-gateway.md](docs/revit-gateway.md).

## Layout

```
gateways/
├─ BHoMGateways.sln          all gateways and their tests
├─ src/<Gateway>/            one project per exe
├─ tests/<Gateway>.PortableTests/   checks that run without BHoM or Revit
├─ schemas/<gateway>/        JSON Schemas of the request and result files (source of truth)
├─ scripts/                  build-all.ps1, build-<gateway>.ps1, install-bhom.ps1, sync-schemas.py, ...
├─ worker/                   config.example.yaml (all keys), install-all.ps1, <gateway>/ install + diagnose + run-local
└─ publish/<Gateway>/win-x64/   build output (git-ignored)
```

## Build

Needs the .NET SDK and BHoM installed in `C:\ProgramData\BHoM` (`scripts\install-bhom.ps1`).

```powershell
.\gateways\scripts\build-all.ps1                       # or -Gateway revit, material-lookup, lca
dotnet build .\gateways\BHoMGateways.sln -c Release
dotnet run --project .\gateways\tests\BHoMLcaGateway.PortableTests -c Release
```

## Install for the VIKTOR Generic Worker

From an Administrator PowerShell session:

```powershell
.\gateways\worker\install-all.ps1                      # or -Gateway lca
```

This copies each gateway to `C:\Services\<Gateway>`. Then merge the matching keys of
`worker\config.example.yaml` into the Generic Worker's `config.yaml` and restart the worker.

## The contract between an app and a gateway

An app sends files with `GenericAnalysis(files=[...], executable_key=..., output_filenames=[...])`. The worker
runs the exe with the arguments from `config.yaml` in a temporary folder and sends the output files back.
The three must agree:

1. the executable key (`bhom_revit`, ...);
2. the input and output file names (the `arguments` in `worker/config.example.yaml`);
3. the file contents: `schemas/<gateway>/`. BHoM objects (`*.bhom.json`) follow the BHoM object model of the
   BHoM version reported in `runtime-manifest.json`.

Apps keep runtime copies of the schemas, because a VIKTOR app only uploads its own folder. After changing a
schema run `python gateways\scripts\sync-schemas.py`; `--check` fails when a copy is stale.

## Use a gateway without VIKTOR

```powershell
mkdir job; cd job
copy ..\apps\lca\samples\analysis-request.json, ..\apps\lca\samples\takeoff.bhom.json, ..\apps\lca\samples\template-materials.bhom.json .
C:\Services\BHoMLcaGateway\BHoMLcaGateway.exe run --request analysis-request.json --output analysis-result.json `
  --raw-output bhom-results.json --events analysis-events.json --runtime-manifest runtime-manifest.json
```

`worker\<gateway>\run-local.ps1` does the same with the samples of the app that uses the gateway.
