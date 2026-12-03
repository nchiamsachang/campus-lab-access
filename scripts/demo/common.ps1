# shared by start.ps1, issue.ps1 and stop.ps1

# an upper-case drive letter, since vitest and vite misbehave with a lower-case one on windows
$script:Repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$script:Repo = $script:Repo.Substring(0, 1).ToUpper() + $script:Repo.Substring(1)

# only processes the launcher started are listed here, so stop.ps1 never touches anything else
$script:StateFile = Join-Path $env:TEMP "campus-lab-demo-processes.json"

function Fail([string]$message) {
  Write-Host ""
  Write-Host "demo: $message" -ForegroundColor Red
  exit 1
}

function Get-Listener([int]$port) {
  $connection = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $connection) { return $null }
  $process = Get-CimInstance Win32_Process -Filter "ProcessId = $($connection.OwningProcess)"
  $command = if ($process.CommandLine) { ($process.CommandLine -replace "\s+", " ") } else { $process.Name }
  return "PID $($connection.OwningProcess): $($command.Substring(0, [Math]::Min(100, $command.Length)))"
}

# one compact json object per line, which windows powershell 5.1 reads back without nesting arrays
function Get-Started {
  if (-not (Test-Path $script:StateFile)) { return @() }
  return @(Get-Content $script:StateFile | Where-Object { $_.Trim() } | ForEach-Object { $_ | ConvertFrom-Json })
}

function Add-Started([string]$name, $process) {
  $entry = [pscustomobject]@{ name = $name; pid = $process.Id; started = $process.StartTime.ToString("o") }
  Add-Content -Path $script:StateFile -Value (ConvertTo-Json -InputObject $entry -Compress) -Encoding utf8
}

function Get-CredentialFileNames([string]$dir) {
  if (-not (Test-Path -LiteralPath $dir)) { return @() }
  return @(Get-ChildItem -LiteralPath $dir -File | ForEach-Object Name)
}

function New-IssuanceFolder([string]$parent, [string]$stamp, [string]$studentId) {
  # new-item without -force fails on an existing folder, so a set is never mixed into an older one
  for ($n = 1; $n -le 99; $n++) {
    $name = if ($n -eq 1) { "${stamp}_$studentId" } else { "${stamp}_${studentId}_$n" }
    try {
      return (New-Item -ItemType Directory -Path (Join-Path $parent $name) -ErrorAction Stop).FullName
    } catch [System.IO.IOException] {
      continue
    }
  }
  throw "could not find a free folder name for $stamp $studentId"
}

function Move-NewCredential([string]$dir, [string[]]$before, [string]$destination) {
  # exactly one new file must have appeared, so another program's file is never taken by mistake
  $new = @(Get-ChildItem -LiteralPath $dir -File | Where-Object { $before -notcontains $_.Name })
  if ($new.Count -ne 1) { throw "expected one new credential file, found $($new.Count)" }
  if (Test-Path -LiteralPath $destination) { throw "$destination already exists" }
  Move-Item -LiteralPath $new[0].FullName -Destination $destination -ErrorAction Stop
}

function Rename-Incomplete([string]$folder) {
  $target = "$folder" + "_INCOMPLETE"
  if (Test-Path -LiteralPath $target) { return $folder }
  Rename-Item -LiteralPath $folder -NewName (Split-Path $target -Leaf) -ErrorAction SilentlyContinue
  if (Test-Path -LiteralPath $target) { return $target } else { return $folder }
}

function Test-StillOurs($entry) {
  # the same process id with the same start time, so a reused id is never mistaken for ours
  if (-not $entry.pid) { return $false }
  $process = Get-Process -Id $entry.pid -ErrorAction SilentlyContinue
  return $process -and ($process.StartTime.ToString("o") -eq $entry.started)
}
