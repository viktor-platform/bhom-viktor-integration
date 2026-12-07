[CmdletBinding()]
param(
    [ValidateSet("revit", "material-lookup", "lca")]
    [string[]]$Gateway = @("revit", "material-lookup", "lca"),
    [ValidateSet("Debug", "Release")]
    [string]$Configuration = "Release"
)

# Builds the selected gateways into gateways\publish\<GatewayName>\win-x64 and runs each one's diagnose command.
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

foreach ($Name in $Gateway) {
    Write-Host "=== Building $Name gateway"
    & (Join-Path $PSScriptRoot "build-$Name.ps1") -Configuration $Configuration
}
Write-Host "Built: $($Gateway -join ', ')"
