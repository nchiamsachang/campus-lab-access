# live check of the demo flow with throwaway keys and fictional data.
# starts a local node, the backend and the frontend's live test, then cleans up only what it created.
$ErrorActionPreference = "Stop"

# an upper-case drive letter, since vitest misbehaves with a lower-case one on windows
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$repo = $repo.Substring(0, 1).ToUpper() + $repo.Substring(1)
$contracts = Join-Path $repo "contracts"
$frontend = Join-Path $repo "frontend"
$backendPy = Join-Path $repo "backend\.venv\Scripts\python.exe"
$issuerPy = Join-Path $repo "issuer-tool\.venv\Scripts\python.exe"
$helpers = Join-Path $PSScriptRoot "helpers.py"

function Fail($message) { Write-Host "live check: $message" -ForegroundColor Red; exit 1 }

# prerequisites, checked before anything starts
$node = (Get-Command node -ErrorAction SilentlyContinue).Source
if (-not $node) { Fail "Node.js is not on PATH, open a new PowerShell window after installing it" }
foreach ($need in @($backendPy, $issuerPy, (Join-Path $contracts "node_modules"), (Join-Path $frontend "node_modules"), (Join-Path $repo "backend\.env"))) {
  if (-not (Test-Path $need)) { Fail "missing $need, follow the setup steps in the README first" }
}
foreach ($port in 8545, 8000) {
  if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) { Fail "port $port is in use, stop the node or backend first" }
}

$work = Join-Path $env:TEMP ("campus-lab-live-check-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory $work | Out-Null
$deploymentFile = Join-Path $contracts "deployments\localhost.json"
$deploymentBackup = Join-Path $work "localhost.json.backup"
if (Test-Path $deploymentFile) { Copy-Item $deploymentFile $deploymentBackup }
$started = @()
$marks = $null
$passed = $false

function Step($text) { Write-Host "== $text" }
function Run($exe, [string[]]$arguments) {
  & $exe @arguments
  if ($LASTEXITCODE -ne 0) { throw "step failed: $exe $($arguments -join ' ')" }
}

try {
  $marks = (& $backendPy $helpers db-mark $work).Trim().Split(" ")

  Step "starting a local hardhat node on 127.0.0.1:8545"
  $log = Join-Path $work "node.log"
  $started += Start-Process -FilePath $node -ArgumentList (Join-Path $contracts "node_modules\hardhat\dist\src\cli.js"), "node", "--hostname", "127.0.0.1", "--port", "8545" `
    -WorkingDirectory $contracts -RedirectStandardOutput $log -RedirectStandardError (Join-Path $work "node.err.log") -PassThru -WindowStyle Hidden
  for ($i = 0; $i -lt 60 -and -not ((Test-Path $log) -and (Select-String -Path $log -Pattern "Started HTTP" -Quiet)); $i++) { Start-Sleep -Seconds 1 }

  Push-Location $contracts
  try {
    Step "deploying the contract"; Run npm.cmd @("run", "deploy:local", "--silent")
    Step "creating and registering a throwaway recorder key"
    Run $backendPy @($helpers, "make-recorder", $work)
    $env:RECORDER_ADDRESS_FILE = Join-Path $work "recorder-address.json"
    Run npm.cmd @("run", "register-recorder:local", "--silent")
    Step "setting hours for lab-closed-demo, closed today and tomorrow, with two admin approvals"
    Run npm.cmd @("run", "closed-lab:local", "--silent")
    Step "setting hours for lab-open-demo, open every day and every minute, with two admin approvals"
    Run npm.cmd @("run", "open-lab:local", "--silent")
  } finally { Pop-Location }

  Step "starting the backend on 127.0.0.1:8000"
  $started += Start-Process -FilePath $backendPy -ArgumentList $helpers, "serve", $work -WorkingDirectory (Join-Path $repo "backend") `
    -RedirectStandardOutput (Join-Path $work "backend.log") -RedirectStandardError (Join-Path $work "backend.err.log") -PassThru -WindowStyle Hidden
  for ($i = 0; $i -lt 60 -and -not (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Seconds 1 }

  Step "creating throwaway issuers and issuing three credentials to a throwaway student wallet"
  Run $issuerPy @($helpers, "issue", $work)

  Push-Location $frontend
  try {
    $env:LIVE_DEMO_DIR = $work
    Step "frontend live test: status valid, tap (expect Unlocked), wrong lab and closed lab (expect Access denied), open lab (expect Unlocked)"
    $env:LIVE_EXPECT_REVOKED = "0"; Run npx.cmd @("vitest", "run", "src/live.test.ts")
    Step "revoking the safety training credential with the issuer tool and waiting for confirmation"
    Run $issuerPy @($helpers, "revoke", $work)
    Step "frontend live test: status shows revoked before any tap, then the next taps at lab-101 and the open lab (expect Access denied, revoked)"
    $env:LIVE_EXPECT_REVOKED = "1"; Run npx.cmd @("vitest", "run", "src/live.test.ts")
    Step "creating a throwaway admin and issuer staff account"
    Run $backendPy @($helpers, "make-staff", $work)
    Step "frontend live test: staff sign-in, history outcomes, admin-only audit check, sign-out"
    $env:LIVE_ATTEMPT_MARK = $marks[0]; Run npx.cmd @("vitest", "run", "src/staff-live.test.ts")
  } finally { Pop-Location }
  $passed = $true
} catch {
  Write-Host $_ -ForegroundColor Red
} finally {
  Step "cleaning up"
  foreach ($proc in $started) { if ($proc) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } }
  Start-Sleep -Seconds 1
  if ($marks) { & $backendPy $helpers db-clean $work $marks[0] $marks[1] }
  if (Test-Path $deploymentBackup) { Copy-Item $deploymentBackup $deploymentFile -Force } elseif (Test-Path $deploymentFile) { Remove-Item $deploymentFile }
  Remove-Item Env:RECORDER_ADDRESS_FILE, Env:LIVE_DEMO_DIR, Env:LIVE_EXPECT_REVOKED, Env:LIVE_ATTEMPT_MARK -ErrorAction SilentlyContinue
  Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}

if ($passed) { Write-Host "live check passed" -ForegroundColor Green; exit 0 } else { Fail "failed, see the messages above" }
