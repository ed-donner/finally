# Stop and remove the FinAlly container (Windows PowerShell). The finally-data volume is kept.
# Native docker commands are checked via $LASTEXITCODE; 'Stop' would turn their stderr into exceptions on PowerShell 5.1
$ErrorActionPreference = 'Continue'

$Container = 'finally'

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Error 'docker is not installed or not on PATH.'
    exit 1
}

docker container inspect $Container *> $null
if ($LASTEXITCODE -eq 0) {
    Write-Host "Stopping and removing '$Container' container..."
    docker rm -f $Container *> $null
    Write-Host "Stopped. Data is preserved in the 'finally-data' volume."
} else {
    Write-Host "No '$Container' container is running."
}
