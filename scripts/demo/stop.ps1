# closes the windows scripts\demo\start.ps1 opened, and the programs running in them. nothing else.
. (Join-Path $PSScriptRoot "common.ps1")

$entries = Get-Started
$stoppedChain = $false
if (-not $entries) { Write-Host "demo: nothing started by the launcher is recorded, nothing to stop."; exit 0 }
foreach ($entry in $entries) {
  if (Test-StillOurs $entry) {
    # /t also ends the node or python program running inside the window
    & taskkill.exe /T /F /PID $entry.pid | Out-Null
    Write-Host "stopped $($entry.name) (PID $($entry.pid))"
    if ($entry.name -eq "Campus Lab chain") { $stoppedChain = $true }
  } else {
    Write-Host "$($entry.name) was already closed"
  }
}
Remove-Item $StateFile -ErrorAction SilentlyContinue
if ($stoppedChain) {
  Write-Host "demo stopped. The local chain is gone; keys, credential files and the attempt log are kept."
} else {
  Write-Host "demo stopped. The launcher did not start the running chain, so it was left running."
}
