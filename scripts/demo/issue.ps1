# issues the three demo credentials to a browser wallet address with the normal issuer tool commands.
# each issuer's password is asked for, hidden, by the issuer tool itself.
param(
  [string]$Address,
  [string]$StudentId = "TEST-0001",
  [string]$Lab = "lab-101",
  # assistant hours cover every day and time, so a rehearsal works at any hour
  [string]$Role = "assistant",
  [int]$Days = 30
)
. (Join-Path $PSScriptRoot "common.ps1")

$tool = Join-Path $Repo "issuer-tool"
$python = Join-Path $tool ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { Fail "missing $python. Follow the issuer tool setup in the README first." }
if (-not $Address) { $Address = (Read-Host "Wallet address from the page (Copy address)").Trim() }
if ($Address -notmatch "^0x[0-9a-fA-F]{40}$") { Fail "that is not a wallet address (0x followed by 40 hex characters)." }

$credentials = Join-Path $tool "credentials"
$before = if (Test-Path $credentials) { @(Get-ChildItem $credentials -File | ForEach-Object Name) } else { @() }

Push-Location $tool
try {
  $runs = @(
    @("enrollment", "--department", "Computer Science", "department"),
    @("safety-training", "--training", "general-lab-safety", "safety office"),
    @("lab-permission", "--lab", $Lab, "--role", $Role, "faculty sponsor")
  )
  foreach ($run in $runs) {
    $type = $run[0]; $who = $run[-1]; $fields = $run[1..($run.Count - 2)]
    Write-Host ""
    Write-Host "== issuing $type for $StudentId (enter the $who password)"
    & $python -m issuer_tool issue $type --holder $Address --student-id $StudentId --days $Days @fields
    if ($LASTEXITCODE -ne 0) { Fail "issuing $type failed, see the message above. Nothing after it was issued." }
  }
} finally { Pop-Location }

$new = @(Get-ChildItem $credentials -File | Where-Object { $before -notcontains $_.Name } | ForEach-Object FullName)
Write-Host ""
Write-Host "Import these files into the page (Import credential files):" -ForegroundColor Green
$new | ForEach-Object { Write-Host "  $_" }
