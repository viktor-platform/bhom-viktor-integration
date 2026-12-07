[CmdletBinding()]
param(
    [string]$Version = "1.0.0",
    [ValidateSet("Revit", "MaterialLookup", "Lca")]
    [string[]]$Gateway = @("Revit", "MaterialLookup", "Lca"),
    # Folder that already holds the release zips and .sha256 files. When empty they are downloaded with gh.
    [string]$ZipDirectory = "",
    [string]$InstallRoot = "C:\Services",
    [string]$Repository = "viktor-platform/bhom-viktor-integration"
)

# Installs the gateways from a GitHub release: download (no login needed, the repo is public), verify SHA-256, unzip into C:\Services\<Gateway>,
# run `diagnose`, and save the worker config next to them. Run from an Administrator PowerShell session.
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$Version = $Version.TrimStart("v")
$Tag = "v$Version"

if ($InstallRoot -eq "C:\Services") {
    $Principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Run this from an Administrator PowerShell session."
    }
}
if (-not (Test-Path "C:\ProgramData\BHoM")) {
    Write-Warning "BHoM not found in C:\ProgramData\BHoM. Install it first: gateways\scripts\install-bhom.ps1"
}

$ProgressPreference = "SilentlyContinue"
if ([string]::IsNullOrWhiteSpace($ZipDirectory)) {
    $ZipDirectory = Join-Path ([System.IO.Path]::GetTempPath()) "bhom-gateways-$Version"
    New-Item -ItemType Directory -Force -Path $ZipDirectory | Out-Null
    Write-Host "Downloading release $Tag from $Repository"
    foreach ($Key in $Gateway) {
        $File = "BHoM${Key}Gateway-$Version-win-x64.zip"
        foreach ($Asset in @($File, "$File.sha256")) {
            Invoke-WebRequest -UseBasicParsing "https://github.com/$Repository/releases/download/$Tag/$Asset" `
                -OutFile (Join-Path $ZipDirectory $Asset)
        }
    }
}
$ZipDirectory = (Resolve-Path $ZipDirectory).Path
New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null

foreach ($Key in $Gateway) {
    $Name = "BHoM${Key}Gateway"
    $Zip = Join-Path $ZipDirectory "$Name-$Version-win-x64.zip"
    if (-not (Test-Path $Zip)) { throw "Missing $Zip" }

    $Expected = ((Get-Content "$Zip.sha256" -Raw).Trim() -split "\s+")[0].ToLowerInvariant()
    $Actual = (Get-FileHash $Zip -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($Expected -ne $Actual) { throw "SHA-256 mismatch for $Name (expected $Expected, got $Actual)" }

    $Target = Join-Path $InstallRoot $Name
    if (Test-Path $Target) {
        $Backup = "$Target.backup-" + [DateTimeOffset]::Now.ToString("yyyyMMdd-HHmmss")
        Move-Item $Target $Backup
        Write-Host "Previous $Name moved to $Backup"
    }
    Expand-Archive -Path $Zip -DestinationPath $Target -Force

    $Work = Join-Path ([System.IO.Path]::GetTempPath()) ("bhom-diag-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $Work | Out-Null
    try {
        Push-Location $Work
        & (Join-Path $Target "$Name.exe") diagnose --events events.json --runtime-manifest runtime-manifest.json | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "$Name diagnose failed (is BHoM installed?)" }
    }
    finally {
        Pop-Location
        Remove-Item -Recurse -Force $Work -ErrorAction SilentlyContinue
    }
    Write-Host "OK  $Name -> $Target"
}

# Worker config: take it from this repo checkout, otherwise from the release tag.
$ConfigOut = Join-Path $InstallRoot "worker-config.example.yaml"
$RepoConfig = Join-Path $PSScriptRoot "..\worker\config.example.yaml"
if (Test-Path $RepoConfig) {
    Copy-Item $RepoConfig $ConfigOut -Force
}
else {
    Invoke-WebRequest -UseBasicParsing "https://raw.githubusercontent.com/$Repository/$Tag/gateways/worker/config.example.yaml" `
        -OutFile $ConfigOut
}

Write-Host ""
Write-Host "Last step: merge the 'executables:' entries of $ConfigOut"
Write-Host "into the VIKTOR Generic Worker config.yaml, then restart the Generic worker in VIKTOR Desktop."
