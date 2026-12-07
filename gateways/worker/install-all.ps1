[CmdletBinding()]
param(
    [ValidateSet("revit", "material-lookup", "lca")]
    [string[]]$Gateway = @("revit", "material-lookup", "lca")
)

# Installs the selected, already built gateways into C:\Services\<GatewayName>.
# Run from an Administrator PowerShell session, then merge the matching entries of
# worker\config.example.yaml into the Generic Worker configuration and restart the worker.
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

foreach ($Name in $Gateway) {
    Write-Host "=== Installing $Name gateway"
    & (Join-Path $PSScriptRoot "$Name\install-gateway.ps1")
}
Write-Host "Installed: $($Gateway -join ', ')"
Write-Host "Next: merge worker\config.example.yaml (keys for the gateways above) into the Generic Worker config and restart it."
