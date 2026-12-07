# BHoM Revit Gateway installation

This gateway is installed by the administrator of the Windows VIKTOR Generic
Worker. VIKTOR web-app users do not install software locally.

## Requirements

- Windows x64
- Revit 2022, 2023, 2024, 2025 or 2026
- BHoM v9.3.beta.0 with the Revit Toolkit
- Official BHoM add-in for that Revit year registered for the current Windows user
  (`diagnose.ps1 -RevitVersion <year>` checks Revit, the add-in and `Revit_Core_Engine_<year>.dll`)
- VIKTOR Generic Worker
- Administrator access for installation

## Install

From the repository sample directory in Administrator PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File gateways\scripts\build-revit.ps1
powershell -ExecutionPolicy Bypass -File gateways\worker\revit\install-gateway.ps1
powershell -ExecutionPolicy Bypass -File gateways\worker\revit\diagnose.ps1
```

Merge `config.example.yaml` into the Generic Worker configuration and restart
the worker. Keep `maxParallelProcesses: 1` because one Revit instance owns the
listener port pair. The file has two keys on the same executable: `bhom_revit`
(read-only pull, used by the Revit connector and EPD agent) and
`bhom_revit_push` (used by `apps/structure-model`). A job that names a key the
worker does not have fails with `CONFIGURATION_ERROR: Executable not defined in
configuration file`.

### VIKTOR Desktop

With the worker managed by VIKTOR Desktop, edit the keys in the app instead of
on disk: **Integrations → Generic → ⋮ → Configure**, paste the `executables`
entries from `config.example.yaml` (keep two-space indentation), **Save**, then
stop and start the worker with the status button. The file is stored at
`%APPDATA%\viktor-desktop\workdirs\<host>\worker-<id>\configuration.yaml`;
the worker's own log is `run.log` next to it.

### Without administrator rights

`install-gateway.ps1` only copies the published folder. You can instead copy
`gateways\publish\BHoMRevitGateway\win-x64\*` to any folder you can write (for
example `C:\Services\BHoMRevitGateway`, keeping the previous folder as
`.backup-<timestamp>`) and point `path:` at that `BHoMRevitGateway.exe`.

To test a push without VIKTOR, write a job with **Download Revit job (JSON)** in
the structure-model app, save it as `revit-push-request.json` and run
`BHoMRevitGateway.exe push --request revit-push-request.json --result revit-push-result.json`
in that folder with the listener active.

For live acceptance, open exactly one Revit process, open the expected
document, activate **Revit Listener** in the BHoM ribbon, and run:

```powershell
powershell -ExecutionPolicy Bypass -File gateways\worker\revit\run-local.ps1
```
