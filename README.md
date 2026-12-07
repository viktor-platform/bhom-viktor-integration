# BHoM + VIKTOR integration

VIKTOR apps and agents that use BHoM on the user's Windows machine, plus the BHoM gateways they call.

## What's in this repo

| Part | What it is | Folder |
|---|---|---|
| **Revit clash agent** | Chat agent that checks clashes and clearances in the open Revit model | [`agents/revit-clash`](agents/revit-clash) |
| **EPD matching agent** | Chat agent that matches Revit materials to BHoM EPDs and runs the LCA | [`agents/epd-matching`](agents/epd-matching) |
| **Revit connector** | App: BHoM model, geometry and material takeoff from Revit | [`apps/revit-connector`](apps/revit-connector) |
| **Material template mapping** | App: match takeoff materials to BHoM Library_Engine EPD datasets | [`apps/material-mapping`](apps/material-mapping) |
| **LCA** | App: embodied carbon through BHoM LCA | [`apps/lca`](apps/lca) |
| **Structure model** | App: parametric test building with volume take-off, generated in Revit | [`apps/structure-model`](apps/structure-model) |
| **Gateways** | Windows exes (Revit, material lookup, LCA) that the agents and apps call through the VIKTOR Generic Worker | [`gateways`](gateways/README.md) |
| **Templates** | Smallest Revit app, to copy for a new app | [`templates/revit-app`](templates/revit-app) |
| **Archive** | Deprecated workflow agent, kept for reference | [`archive`](archive) |

```
gateways/    Windows side: BHoM*Gateway.exe command-line programs, their JSON contract and Generic Worker setup
agents/      VIKTOR chat agents
apps/        VIKTOR apps with a form, each calling a gateway
templates/   starting points for new apps
archive/     deprecated work, kept for reference
```

## Quick install (Windows gateways)

Installs the three gateways from the latest [release](../../releases) into `C:\Services`. Needs Windows x64,
BHoM in `C:\ProgramData\BHoM` ([`install-bhom.ps1`](gateways/scripts/install-bhom.ps1)), Revit for the Revit gateway,
and the VIKTOR Generic Worker.

In an **Administrator PowerShell**:

```powershell
irm https://raw.githubusercontent.com/viktor-platform/bhom-viktor-integration/main/gateways/scripts/install-release.ps1 -OutFile install-release.ps1
.\install-release.ps1      # downloads the release, verifies SHA-256, unzips to C:\Services, runs diagnose
```

Then add the gateways to the Generic Worker's `config.yaml` (keep any entries already there) and restart the worker in
VIKTOR Desktop. The install script saves the full config as `C:\Services\worker-config.example.yaml`.

<details>
<summary>Or copy the worker config from here</summary>

```yaml
executables:
  bhom_revit:
    path: 'C:\Services\BHoMRevitGateway\BHoMRevitGateway.exe'
    arguments:
      - 'pull'
      - '--request'
      - 'revit-pull-request.json'
      - '--metadata'
      - 'revit-metadata.json'
      - '--elements'
      - 'revit-elements.bhom.json'
      - '--takeoff'
      - 'takeoff.bhom.json'
      - '--events'
      - 'revit-events.json'
      - '--runtime-manifest'
      - 'runtime-manifest.json'
  bhom_revit_push:
    path: 'C:\Services\BHoMRevitGateway\BHoMRevitGateway.exe'
    arguments:
      - 'push'
      - '--request'
      - 'revit-push-request.json'
      - '--result'
      - 'revit-push-result.json'
      - '--events'
      - 'revit-events.json'
      - '--runtime-manifest'
      - 'runtime-manifest.json'
  bhom_material_lookup:
    path: 'C:\Services\BHoMMaterialLookupGateway\BHoMMaterialLookupGateway.exe'
    arguments:
      - 'query'
      - '--request'
      - 'lookup-request.json'
      - '--output'
      - 'lookup-result.json'
      - '--events'
      - 'lookup-events.json'
      - '--runtime-manifest'
      - 'runtime-manifest.json'
  bhom_lca:
    path: 'C:\Services\BHoMLcaGateway\BHoMLcaGateway.exe'
    arguments:
      - 'run'
      - '--request'
      - 'analysis-request.json'
      - '--output'
      - 'analysis-result.json'
      - '--raw-output'
      - 'bhom-results.json'
      - '--events'
      - 'analysis-events.json'
      - '--runtime-manifest'
      - 'runtime-manifest.json'
maxParallelProcesses: 1
```

</details>

Options for `install-release.ps1`: `-Version 1.0.0`, `-Gateway Lca` (or `Revit`, `MaterialLookup`),
`-ZipDirectory <folder>` for zips you downloaded by hand.

## Gateways

[`gateways/`](gateways/README.md) holds one C# solution with three exes. Each reads a JSON request and writes JSON
results, so it works on its own or through the VIKTOR Generic Worker.

| Exe | Worker key | Does |
|---|---|---|
| `BHoMRevitGateway.exe` | `bhom_revit` | pulls a read-only model snapshot and material takeoff from Revit |
| `BHoMMaterialLookupGateway.exe` | `bhom_material_lookup` | searches the installed BHoM EPD datasets |
| `BHoMLcaGateway.exe` | `bhom_lca` | runs the BHoM life-cycle assessment |

## Agents

### [Revit clash agent](agents/revit-clash)

Checks clashes and clearances in the open Revit model through the VIKTOR Revit worker and pyRevit (no gateway).

![Revit clash agent next to the Revit model](agents/revit-clash/assets/demo-revit-clash.png)

![Revit clash agent 3D clash view](agents/revit-clash/assets/clash-3d.png)

![Revit clash agent results table](agents/revit-clash/assets/clash-results.png)

### [EPD matching agent](agents/epd-matching)

Matches Revit materials to BHoM EPDs for approval and runs the LCA through the Revit and LCA gateways.

![Revit LCA agent: EPD proposals and embodied carbon chart next to the Revit model](agents/epd-matching/assets/demo-revit-lca.png)

![EPD matching agent chat](agents/epd-matching/assets/agent-chat.png)

![EPD proposals](agents/epd-matching/assets/epd-proposals.png)

## Apps

The three apps form a Revit extraction -> material/EPD mapping -> LCA workflow.

### [Revit connector](apps/revit-connector)

Extract a BHoM model, geometry and material takeoff from Revit.

![VIKTOR BHoM Revit connector](apps/revit-connector/assets/app.png)

### [Material template mapping](apps/material-mapping)

Match takeoff materials to installed BHoM Library_Engine datasets and export reusable templates.

![VIKTOR BHoM material template mapping](apps/material-mapping/assets/library-engine.png)

### [LCA](apps/lca)

Consume mapped material data and calculate embodied carbon through BHoM LCA.

![VIKTOR BHoM LCA](apps/lca/assets/thumbnail.png)

### [Structure model](apps/structure-model)

The Grasshopper BHoM test building as a parametric VIKTOR app: Three.js view, volume take-off, and generation in
Revit through pyRevit or the BHoM Revit adapter (`bhom_revit_push`).

![VIKTOR structure model](apps/structure-model/assets/app.png)

## Templates

- [Revit app](templates/revit-app): the smallest app on the Revit gateway. Copy it to start a new app.

## VIKTOR Desktop and workers

VIKTOR Desktop provides the secure connection between cloud apps and Windows executables/BHoM installations.
Install and start the Generic Worker on the Windows machine.

![VIKTOR Desktop worker](apps/revit-connector/assets/viktor-worker.png)

Build and install the gateways with `gateways\scripts\build-all.ps1` and `gateways\worker\install-all.ps1`, then
merge the keys you need from [`gateways/worker/config.example.yaml`](gateways/worker/config.example.yaml) into the
worker's `config.yaml`, preserving existing executable entries. Restart the worker after saving.

## Archive

[`archive/revit-lca-workflow-agent`](archive/revit-lca-workflow-agent) is the deprecated agent that chained the
three apps through workflow nodes.
