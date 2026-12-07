[CmdletBinding()]
param(
    [string]$BHoMAssembliesDirectory = "C:\ProgramData\BHoM\Assemblies",
    [string]$GatewayPath = "C:\Services\BHoMRevitGateway\BHoMRevitGateway.exe",
    # One Revit year to require. Empty: report every supported year and require at least one.
    [ValidateSet("", "2022", "2023", "2024", "2025", "2026")]
    [string]$RevitVersion = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RequiredAssemblies = @(
    "Adapter_oM.dll",
    "BHoM.dll",
    "Revit_Adapter.dll",
    "Revit_Engine.dll",
    "Revit_oM.dll",
    "Serialiser_Engine.dll",
    "Socket_Adapter.dll",
    "Socket_oM.dll"
)
foreach ($Assembly in $RequiredAssemblies) {
    $Path = Join-Path $BHoMAssembliesDirectory $Assembly
    if (-not (Test-Path $Path)) {
        throw "Required BHoM assembly is missing: $Assembly"
    }
    $Version = [System.Reflection.AssemblyName]::GetAssemblyName($Path).Version
    Write-Host "$Assembly $Version"
}

# Years BHoM 9 supports; keep in step with RequestValidator.SupportedRevitVersions.
$SupportedYears = @("2022", "2023", "2024", "2025", "2026")
$Years = if ($RevitVersion) { @($RevitVersion) } else { $SupportedYears }
$Ready = @()
foreach ($Year in $Years) {
    $Checks = [ordered]@{
        "Revit.exe" = "C:\Program Files\Autodesk\Revit $Year\Revit.exe"
        "BHoM add-in" = Join-Path $env:APPDATA "Autodesk\Revit\Addins\$Year\BHoM_$Year.Addin"
        "Revit_Core_Engine" = Join-Path $BHoMAssembliesDirectory "Revit_Core_Engine_$Year.dll"
    }
    $Missing = @($Checks.Keys | Where-Object { -not (Test-Path $Checks[$_]) })
    if ($Missing.Count -eq 0) {
        Write-Host "Revit ${Year}: ready (Revit, BHoM add-in, Revit_Core_Engine_$Year)."
        $Ready += $Year
    }
    elseif ($RevitVersion) {
        throw "Revit ${Year} is not ready. Missing: " + (($Missing | ForEach-Object { "$_ ($($Checks[$_]))" }) -join "; ")
    }
    elseif (-not ($Missing -contains "Revit.exe")) {
        Write-Warning "Revit ${Year}: partly installed, missing $($Missing -join ', ')."
    }
}
if ($Ready.Count -eq 0) {
    throw "No supported Revit year ($($SupportedYears -join ', ')) has Revit, the BHoM add-in and Revit_Core_Engine installed."
}

if (Test-Path $GatewayPath) {
    $JobDirectory = Join-Path ([System.IO.Path]::GetTempPath()) (
        "bhom-revit-worker-diagnose-" + [Guid]::NewGuid().ToString("N")
    )
    New-Item -ItemType Directory -Force -Path $JobDirectory | Out-Null
    try {
        Push-Location $JobDirectory
        & $GatewayPath diagnose --events revit-events.json --runtime-manifest runtime-manifest.json
        if ($LASTEXITCODE -ne 0) {
            throw "Revit gateway diagnostic command failed."
        }
        Get-Content .\runtime-manifest.json -Raw
    }
    finally {
        Pop-Location
        Remove-Item -Recurse -Force $JobDirectory -ErrorAction SilentlyContinue
    }
}
else {
    Write-Warning "Gateway is not installed at $GatewayPath. Runtime checks passed."
}

Write-Host "Ready Revit years: $($Ready -join ', ')."
Write-Host "Live acceptance still requires one open Revit document and an activated Revit Listener."
