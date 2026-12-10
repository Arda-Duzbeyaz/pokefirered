param(
    [Parameter(Mandatory = $true)]
    [ValidateLength(1, 7)]
    [string]$TrainerName,
    [ValidateSet(0, 1)]
    [int]$Gender = 0,
    [string]$MapFile = "",
    [string]$WorldHost = "127.0.0.1",
    [int]$WorldPort = 8765,
    [int]$GdbPort = 2345,
    [string]$World = "kanto",
    [string]$IdentityFile = ""
)

$ErrorActionPreference = "Stop"
$NetplayDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BridgeScript = Join-Path $NetplayDir "gdb_bridge.py"

$PackageRoot = Split-Path -Parent $NetplayDir
if ([string]::IsNullOrWhiteSpace($MapFile)) {
    $MapFile = Join-Path $PackageRoot "pokefirered_modern.map"
}

if (-not (Test-Path $BridgeScript)) {
    throw "Could not find gdb_bridge.py beside this script: $BridgeScript"
}
if (-not (Test-Path $MapFile)) {
    throw "Could not find the ROM linker map at '$MapFile'. Extract pokefirered_modern.map beside the netplay folder or pass -MapFile."
}
$ResolvedMapFile = (Resolve-Path $MapFile).Path

if ([string]::IsNullOrWhiteSpace($IdentityFile)) {
    $SafeName = ($TrainerName -replace '[^A-Za-z0-9_-]', '_')
    $IdentityDir = Join-Path $env:LOCALAPPDATA "FireRedNetplay"
    New-Item -ItemType Directory -Force -Path $IdentityDir | Out-Null
    $IdentityFile = Join-Path $IdentityDir "$SafeName-$GdbPort.json"
}

$Arguments = @(
    $BridgeScript,
    "--map-file", $ResolvedMapFile,
    "--world-host", $WorldHost,
    "--world-port", "$WorldPort",
    "--gdb-port", "$GdbPort",
    "--world", $World,
    "--trainer-name", $TrainerName,
    "--gender", "$Gender",
    "--identity-file", $IdentityFile
)

$PyLauncher = Get-Command py -ErrorAction SilentlyContinue
if ($PyLauncher) {
    & py -3 @Arguments
} else {
    $Python = Get-Command python -ErrorAction SilentlyContinue
    if (-not $Python) {
        throw "Python 3 was not found. Install Python 3 and enable the py launcher, then try again."
    }
    & python @Arguments
}

if ($LASTEXITCODE -ne 0) {
    throw "The FireRed multiplayer bridge exited with code $LASTEXITCODE."
}
