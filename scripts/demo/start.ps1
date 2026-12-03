# starts the local demo: chain, deployment and registration, backend (asks for the recorder password in
# its own window) and the demo screens. stop everything it started with scripts\demo\stop.ps1.
param(
  # deploy onto a chain that is already running instead of refusing
  [switch]$UseRunningChain,
  [switch]$NoBrowser,
  # how long to wait for the recorder password to be typed in the backend window
  [int]$BackendWaitSeconds = 300,
  # hidden windows with logs instead of visible ones, for automated checks; the backend cannot prompt then
  [switch]$Background
)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")

$contracts = Join-Path $Repo "contracts"
$backend = Join-Path $Repo "backend"
$frontend = Join-Path $Repo "frontend"
$logs = Join-Path $env:TEMP "campus-lab-demo-logs"

function Step([string]$text) { Write-Host "== $text" }

function Start-DemoWindow([string]$title, [string]$dir, [string]$command) {
  $inner = "`$host.UI.RawUI.WindowTitle = '$title'; Set-Location -LiteralPath '$dir'; $command"
  if ($Background) {
    New-Item -ItemType Directory -Force $logs | Out-Null
    $name = $title -replace "\W", "-"
    $process = Start-Process powershell.exe -ArgumentList "-NoProfile", "-Command", $inner -WindowStyle Hidden -PassThru `
      -RedirectStandardOutput (Join-Path $logs "$name.log") -RedirectStandardError (Join-Path $logs "$name.err.log")
  } else {
    # -NoExit keeps the window open after an error, so its message can be read
    $process = Start-Process powershell.exe -ArgumentList "-NoProfile", "-NoExit", "-Command", $inner -PassThru
  }
  Add-Started $title $process
  return $process
}

function Test-ChainId {
  try {
    $answer = Invoke-RestMethod -Uri "http://127.0.0.1:8545" -Method Post -ContentType "application/json" `
      -Body '{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}' -TimeoutSec 3
    return $answer.result -eq "0x7a69"
  } catch { return $false }
}

function Test-Url([string]$url) {
  try { return (Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 } catch { return $false }
}

function Invoke-Checked([string]$what, [string[]]$arguments) {
  & npm.cmd @arguments
  if ($LASTEXITCODE -ne 0) { Fail "$what failed (see the messages above). Close the opened windows with scripts\demo\stop.ps1." }
}

# everything is checked before anything starts
Step "checking prerequisites"
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Fail "Node.js is not on PATH. Open a new PowerShell window after installing it." }
foreach ($need in @(
    (Join-Path $backend ".venv\Scripts\python.exe"), (Join-Path $backend ".env"),
    (Join-Path $contracts "node_modules"), (Join-Path $frontend "node_modules"))) {
  if (-not (Test-Path $need)) { Fail "missing $need. Follow the setup steps in the README first." }
}
$recorderKeystore = if ($env:RECORDER_KEYSTORE) { $env:RECORDER_KEYSTORE } else { Join-Path $backend "keys\recorder.json" }
$recorderAddress = if ($env:RECORDER_ADDRESS_FILE) { $env:RECORDER_ADDRESS_FILE } else { Join-Path $backend "recorder-address.json" }
$issuerAddresses = if ($env:ISSUER_ADDRESSES) { $env:ISSUER_ADDRESSES } else { Join-Path $Repo "issuer-tool\addresses.json" }
if (-not (Test-Path $recorderKeystore) -or -not (Test-Path $recorderAddress)) {
  Fail "no recorder key yet. Once, from backend\: .venv\Scripts\python.exe scripts\create_recorder_key.py"
}
if (-not (Test-Path $issuerAddresses)) {
  Fail "no issuer keys yet. Once, from issuer-tool\: .venv\Scripts\python.exe -m issuer_tool init-keys"
}
foreach ($entry in Get-Started) {
  if (Test-StillOurs $entry) { Fail "a previous demo is still running ($($entry.name)). Run scripts\demo\stop.ps1 first." }
}
Remove-Item $StateFile -ErrorAction SilentlyContinue
foreach ($port in 8000, 5173) {
  $busy = Get-Listener $port
  if ($busy) { Fail "port $port is already in use ($busy). Stop it first; the launcher does not stop programs it did not start." }
}
$chainRunning = Get-Listener 8545
if ($chainRunning -and -not $UseRunningChain) {
  Fail ("a chain is already running on port 8545 ($chainRunning). The launcher will not reset or replace it. " +
    "Stop it first, or rerun with -UseRunningChain to deploy a new contract on it (credentials issued for the old contract stop working).")
}

try {
  if ($chainRunning) {
    Step "using the chain already running on port 8545"
    if (-not (Test-ChainId)) { Fail "the program on port 8545 is not a local Hardhat chain (chain id 31337)." }
  } else {
    Step "starting the local chain (window: Campus Lab chain)"
    $null = Start-DemoWindow "Campus Lab chain" $contracts "npm.cmd run node"
    for ($i = 0; $i -lt 60 -and -not (Test-ChainId); $i++) { Start-Sleep -Seconds 1 }
    if (-not (Test-ChainId)) { Fail "the chain did not start within 60 seconds. Check the Campus Lab chain window, then run scripts\demo\stop.ps1." }
  }

  Push-Location $contracts
  try {
    Step "deploying the contract"
    Invoke-Checked "deploying the contract" @("run", "deploy:local", "--silent")
    Step "registering the issuer keys (two admin approvals) and funding them"
    Invoke-Checked "registering the issuers" @("run", "register-issuers:local", "--silent")
    Step "registering the recorder key (two admin approvals) and funding it"
    Invoke-Checked "registering the recorder" @("run", "register-recorder:local", "--silent")
    Step "setting hours for the fictional lab-closed-demo, closed today and tomorrow (two admin approvals)"
    Invoke-Checked "setting the closed demo lab" @("run", "closed-lab:local", "--silent")
    Step "setting hours for the fictional lab-open-demo, open every day and every minute (two admin approvals)"
    Invoke-Checked "setting the open demo lab" @("run", "open-lab:local", "--silent")
  } finally { Pop-Location }

  Step "starting the backend (window: Campus Lab backend)"
  $backendWindow = Start-DemoWindow "Campus Lab backend" $backend "& '.\.venv\Scripts\python.exe' -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
  Step "starting the demo screens (window: Campus Lab screens)"
  $null = Start-DemoWindow "Campus Lab screens" $frontend "npm.cmd run dev"

  for ($i = 0; $i -lt 60 -and -not (Test-Url "http://127.0.0.1:5173/"); $i++) { Start-Sleep -Seconds 1 }
  if (-not (Test-Url "http://127.0.0.1:5173/")) { Fail "the demo screens did not start. Check the Campus Lab screens window, then run scripts\demo\stop.ps1." }

  Write-Host ""
  Write-Host "   Type the recorder password in the 'Campus Lab backend' window." -ForegroundColor Yellow
  $deadline = (Get-Date).AddSeconds($BackendWaitSeconds)
  $sawPython = $false
  while (-not (Test-Url "http://127.0.0.1:8000/deployment")) {
    $python = Get-CimInstance Win32_Process -Filter "ParentProcessId = $($backendWindow.Id)" | Where-Object { $_.Name -like "python*" }
    if ($python) { $sawPython = $true }
    if ($backendWindow.HasExited -or ($sawPython -and -not $python)) {
      Fail "the backend stopped before it was ready (wrong password, or no interactive terminal). Read its window, then run scripts\demo\stop.ps1."
    }
    if ((Get-Date) -gt $deadline) { Fail "the backend was not ready after $BackendWaitSeconds seconds. Check its window, then run scripts\demo\stop.ps1." }
    Start-Sleep -Seconds 2
  }
  if (-not (Test-Url "http://127.0.0.1:5173/api/deployment")) { Fail "the screens cannot reach the backend through /api. Run scripts\demo\stop.ps1 and try again." }
} catch {
  Fail "$_ Close the opened windows with scripts\demo\stop.ps1."
}

Write-Host ""
Write-Host "Demo ready at http://127.0.0.1:5173" -ForegroundColor Green
Write-Host "Next: copy a wallet address in the page, run scripts\demo\issue.ps1, then import the three files."
Write-Host "Stop everything this launcher started with scripts\demo\stop.ps1."
if (-not $NoBrowser) { Start-Process "http://127.0.0.1:5173" }
