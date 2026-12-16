param(
    [string]$HostAddress = "127.0.0.1",
    [int]$Port = 8765,
    [string]$Database = "kanto-world.sqlite3",
    [switch]$Tailscale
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

if ($Tailscale) {
    if ($PSBoundParameters.ContainsKey("HostAddress")) {
        throw "Use either -Tailscale or -HostAddress."
    }
    if ($Port -lt 1 -or $Port -gt 65535) {
        throw "Choose a Tailscale server port from 1 to 65535."
    }

    $TailscaleCommand = Get-Command tailscale.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($TailscaleCommand) {
        $TailscalePath = $TailscaleCommand.Source
    } else {
        $TailscalePath = Join-Path $env:ProgramFiles "Tailscale/tailscale.exe"
        if (-not (Test-Path -LiteralPath $TailscalePath -PathType Leaf)) {
            throw "Install Tailscale for Windows and sign in before starting the server."
        }
    }

    $AddressOutput = @(& $TailscalePath ip -4)
    if ($LASTEXITCODE -ne 0 -or $AddressOutput.Count -ne 1) {
        throw "No Tailscale IPv4 address found. Connect Tailscale on this PC and try again."
    }
    $DetectedAddress = $AddressOutput[0].Trim()
    $Address = $null
    if (-not [System.Net.IPAddress]::TryParse($DetectedAddress, [ref]$Address) -or
        $Address.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork -or
        $Address.ToString() -ne $DetectedAddress) {
        throw "Tailscale returned an invalid IPv4 address."
    }
    $AddressBytes = $Address.GetAddressBytes()
    if ($AddressBytes[0] -ne 100 -or $AddressBytes[1] -lt 64 -or $AddressBytes[1] -gt 127) {
        throw "Tailscale returned an address outside its IPv4 range."
    }
    $HostAddress = $DetectedAddress
    Write-Host "iPhone Multiplayer address: ${HostAddress}:${Port}"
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
