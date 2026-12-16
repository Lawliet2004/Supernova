<#
.SYNOPSIS
  Deploys (or updates) Jarvis on your Oracle Cloud server from this PC.

.DESCRIPTION
  Packs the code, uploads it and your .env (secrets go only to your server), then runs
  server-setup.sh there: Docker, firewall, build, HTTPS. Run it again to deploy changes;
  data in the server's database is kept.

.EXAMPLE
  .\deploy\oracle\deploy.ps1 -Ip 140.238.1.2
  .\deploy\oracle\deploy.ps1 -Ip 140.238.1.2 -Key C:\Users\me\Downloads\ssh-key.key
#>
param(
  [Parameter(Mandatory = $true)][string]$Ip,
  [string]$Key = (Join-Path $HOME ".ssh\oracle-jarvis.key"),
  [string]$User = "ubuntu"
)
$ErrorActionPreference = "Stop"

function Invoke-Native([string]$What, [scriptblock]$Run) {
  & $Run
  if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)." }
}

if ($Ip -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { throw "-Ip must be the server's public IPv4 address, e.g. 140.238.1.2" }
if (-not (Test-Path $Key)) { throw "SSH key not found at $Key. Pass -Key with the private key Oracle gave you." }
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$envFile = Join-Path $root ".env"
if (-not (Test-Path $envFile)) { throw "No .env in $root. It holds the OpenAI and Firebase settings the server needs." }
$hostName = ($Ip -replace '\.', '-') + ".sslip.io"

# OpenSSH refuses a private key that other Windows users can read.
icacls $Key /inheritance:r /grant:r "$($env:USERNAME):R" | Out-Null

$sshOpts = @("-i", $Key, "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=30")
$target = "$User@$Ip"
$bundle = Join-Path $env:TEMP "jarvis-deploy.tgz"

Write-Host "==> Packing the code"
Invoke-Native "Packing" {
  tar -czf $bundle -C $root --exclude=node_modules --exclude=.venv --exclude=dist `
    --exclude=__pycache__ --exclude=.mypy_cache --exclude=.ruff_cache --exclude=.pytest_cache `
    --exclude=deploy/oracle/.env Dockerfile .dockerignore backend frontend deploy
}

Write-Host "==> Uploading to $target"
Invoke-Native "Upload" { scp @sshOpts $bundle "${target}:/tmp/jarvis.tgz" }
Invoke-Native "Upload of .env" { scp @sshOpts $envFile "${target}:/tmp/jarvis.env" }
Remove-Item $bundle

Write-Host "==> Setting up the server (first run: about 10 minutes)"
$remote = @(
  "set -e",
  "mkdir -p ~/jarvis",
  "rm -rf ~/jarvis/backend ~/jarvis/frontend ~/jarvis/deploy",
  "tar -xzf /tmp/jarvis.tgz -C ~/jarvis",
  "install -m 600 /tmp/jarvis.env ~/jarvis/.env",
  "rm -f /tmp/jarvis.tgz /tmp/jarvis.env",
  "sed -i 's/\r$//' ~/jarvis/deploy/oracle/server-setup.sh ~/jarvis/deploy/oracle/Caddyfile",
  "sudo bash ~/jarvis/deploy/oracle/server-setup.sh $hostName"
) -join "; "
Invoke-Native "Server setup" { ssh @sshOpts $target $remote }

Write-Host ""
Write-Host "Next steps:"
Write-Host "  1. Firebase console > Authentication > Settings > Authorized domains: add $hostName"
Write-Host "  2. Open https://$hostName/app, sign in, and set up the Phone line tab."
