# Start FinAlly in Docker (Windows PowerShell).
# Usage: scripts\start_windows.ps1 [-Build] [-NoOpen]
[CmdletBinding()]
param(
    [switch]$Build,
    [switch]$NoOpen
)

# Native docker commands are checked via $LASTEXITCODE; 'Stop' would turn their stderr into exceptions on PowerShell 5.1
$ErrorActionPreference = 'Continue'

$Image = 'finally'
$Container = 'finally'
$Volume = 'finally-data'
$Port = if ($env:PORT) { $env:PORT } else { '8000' }
$Url = "http://localhost:$Port"
$RootDir = Split-Path -Parent $PSScriptRoot
$EnvFile = Join-Path $RootDir '.env'

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Error 'docker is not installed or not on PATH.'
    exit 1
}

docker image inspect $Image *> $null
$imageExists = ($LASTEXITCODE -eq 0)

if ($Build -or -not $imageExists) {
    Write-Host "Building Docker image '$Image'..."
    docker build -t $Image $RootDir
    if ($LASTEXITCODE -ne 0) { Write-Error 'Docker build failed.'; exit 1 }
}

# Remove any existing container (running or stopped) so this script is idempotent
docker container inspect $Container *> $null
if ($LASTEXITCODE -eq 0) {
    Write-Host "Removing existing '$Container' container..."
    docker rm -f $Container *> $null
}

$runArgs = @('run', '-d', '--name', $Container, '-v', "${Volume}:/app/db", '-p', "${Port}:8000")
if (Test-Path $EnvFile) {
    $runArgs += @('--env-file', $EnvFile)
} else {
    Write-Warning "$EnvFile not found; starting without it (AI chat will be unconfigured)."
    Write-Warning 'Copy .env.example to .env and set OPENROUTER_API_KEY to enable chat.'
}
$runArgs += $Image

Write-Host "Starting '$Container' container..."
docker @runArgs | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Error 'Failed to start container.'; exit 1 }

Write-Host "FinAlly is running at $Url"
Write-Host 'Stop it with: scripts\stop_windows.ps1'

if (-not $NoOpen) {
    Start-Process $Url
}
