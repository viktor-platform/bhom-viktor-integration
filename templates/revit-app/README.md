# Template: VIKTOR app on the BHoM Revit gateway

The smallest app that pulls the model open in Revit through `BHoMRevitGateway.exe` and shows its material
takeoff. Copy this folder to start a new app.

1. **Install the gateway once** on the Windows machine with Revit: `gateways\scripts\build-revit.ps1`, then
   `gateways\worker\install-all.ps1 -Gateway revit` (Administrator) and add the `bhom_revit` key from
   `gateways\worker\config.example.yaml` to the Generic Worker config.
2. **Copy the template**: `templates\revit-app` to `apps\<your-app>`, and set `registered_name` in
   `viktor.config.toml`.
3. **Write your logic** in `app.py`. `pull_model(build_request([...]))` returns every gateway output as parsed
   JSON; `takeoff.bhom.json` is a BHoM `GeneralMaterialTakeoff`, `revit-elements.bhom.json` the BHoM elements.
4. **Contract**: `revit_gateway.py` and `schemas/` (copied from `gateways/schemas/revit`; keep them in sync with
   `python gateways\scripts\sync-schemas.py`).
5. **Run**: `viktor-cli install`, `viktor-cli start`; tests: `python -m pytest tests` (no Revit needed).

| File | Purpose |
|---|---|
| `app.py` | Parametrization (categories, document, limit) + a takeoff table and download |
| `revit_gateway.py` | request builder, Generic Worker call, output parsing and schema checks |
| `schemas/` | gateway JSON Schemas (runtime copy) |
| `samples/` | gateway outputs used by the tests |
| `tests/test_app.py` | runs with mocked worker outputs |
