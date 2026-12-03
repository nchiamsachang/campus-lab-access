# issues the three demo credentials to a browser wallet address with the normal issuer tool commands.
# each issuer's password is asked for, hidden, by the issuer tool itself.
# every run gets its own folder in issuer-tool\credentials, named with the local date, time and test id.
param(
  [string]$Address,
  [string]$StudentId = "TEST-0001",
  # the fictional lab-open-demo is open for assistants at every hour; use -Lab lab-101 or lab-closed-demo for other demos
  [string]$Lab = "lab-open-demo",
  # assistant hours on lab-101 are monday to saturday 07:00 to 22:00 chicago time
  [string]$Role = "assistant",
  [int]$Days = 30
)
. (Join-Path $PSScriptRoot "common.ps1")

$tool = Join-Path $Repo "issuer-tool"
$python = Join-Path $tool ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { Fail "missing $python. Follow the issuer tool setup in the README first." }
# the test id becomes part of a folder name, so only the fictional format is accepted
if ($StudentId -notmatch "^TEST-[0-9]{4,8}$") { Fail "the test id must look like TEST-0001." }
if (-not $Address) { $Address = (Read-Host "Wallet address from the page (Copy next to the wallet)").Trim() }
if ($Address -notmatch "^0x[0-9a-fA-F]{40}$") { Fail "that is not a wallet address (0x followed by 40 hex characters)." }

$credentials = Join-Path $tool "credentials"
$stamp = Get-Date -Format "yyyy-MM-dd_HHmmss"
$runs = @(
  @{ type = "enrollment"; file = "enrollment.json"; who = "department"; fields = @("--department", "Computer Science") },
  @{ type = "safety-training"; file = "safety-training.json"; who = "safety office"; fields = @("--training", "general-lab-safety") },
  @{ type = "lab-permission"; file = "lab-permission.json"; who = "faculty sponsor"; fields = @("--lab", $Lab, "--role", $Role) }
)

$folder = $null
$done = @()
$failure = $null
Push-Location $tool
try {
  foreach ($run in $runs) {
    Write-Host ""
    Write-Host "== issuing $($run.type) for $StudentId (enter the $($run.who) password)"
    $before = Get-CredentialFileNames $credentials
    & $python -m issuer_tool issue $run.type --holder $Address --student-id $StudentId --days $Days @($run.fields)
    if ($LASTEXITCODE -ne 0) { $failure = "issuing $($run.type) failed, see the message above"; break }
    # the folder is made after the first success, inside the folder the issuer tool keeps private
    if (-not $folder) { $folder = New-IssuanceFolder $credentials $stamp $StudentId }
    try {
      Move-NewCredential $credentials $before (Join-Path $folder $run.file)
    } catch {
      $failure = "issued $($run.type), but could not file it: $($_.Exception.Message)"; break
    }
    $done += $run.file
  }
} finally { Pop-Location }

Write-Host ""
if ($failure) {
  Write-Host "INCOMPLETE: $failure." -ForegroundColor Red
  if ($folder) {
    $marked = Rename-Incomplete $folder
    Write-Host "Issued before the failure: $($done -join ', '), in $marked" -ForegroundColor Red
    Write-Host "Do not import that folder. Fix the problem and run issue.ps1 again for a new complete set." -ForegroundColor Red
  } else {
    Write-Host "Nothing was issued. Fix the problem and run issue.ps1 again." -ForegroundColor Red
  }
  exit 1
}

Write-Host "Complete set for $StudentId at $Lab ($Role) in:" -ForegroundColor Green
Write-Host "  $folder"
Write-Host "In the page, click Import credentials and select the three files in that folder."
Write-Host "To revoke the safety training credential later, copy this whole line into PowerShell:"
Write-Host "  cd `"$tool`"; .venv\Scripts\python.exe -m issuer_tool revoke `"$(Join-Path $folder 'safety-training.json')`""
