param(
    [string]$HostAddress = "127.0.0.1",
    [int]$Port = 8765,
    [string]$Database = "kanto-world.sqlite3"
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerScript = Join-Path $ScriptDir "server.py"
$RepositoryRoot = Split-Path -Parent $ScriptDir

if (-not (Test-Path $ServerScript)) {
    throw "Could not find server.py beside this script: $ServerScript"
}

if (-not [System.IO.Path]::IsPathRooted($Database)) {
    $Database = Join-Path $RepositoryRoot $Database
}

if ($HostAddress -eq "0.0.0.0") {
    Write-Warning "This exposes the development server to your local network. Do not port-forward it or expose it directly to the public internet."
}

$PyLauncher = Get-Command py -ErrorAction SilentlyContinue
if ($PyLauncher) {
    & py -3 $ServerScript --host $HostAddress --port $Port --db $Database
} else {
    $Python = Get-Command python -ErrorAction SilentlyContinue
    if (-not $Python) {
        throw "Python 3 was not found. Install Python 3 and enable the py launcher, then try again."
    }
    & python $ServerScript --host $HostAddress --port $Port --db $Database
}

if ($LASTEXITCODE -ne 0) {
    throw "The FireRed multiplayer server exited with code $LASTEXITCODE."
}
