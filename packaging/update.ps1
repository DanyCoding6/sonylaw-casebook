# Vellum automatic update. Runs every night at 3am on the main PC (scheduled task "Casebook Update", as SYSTEM).
# 1. If the "latest" release on GitHub is a newer installer than this one, installs it silently.
# 2. Otherwise fetches the newest code on the main branch (free: no build needed), checks that it starts with this
#    PC's packages, and switches to it. Code that needs new packages waits for the next installer.
$ErrorActionPreference = "Stop"

if ($args -contains "-Register") {
  # nightly at 3am, plus just after the PC is switched on (in case it was off at 3am)
  $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$($MyInvocation.MyCommand.Path)`""
  $triggers = @((New-ScheduledTaskTrigger -Daily -At 3am), (New-ScheduledTaskTrigger -AtStartup))
  $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)
  $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
  Register-ScheduledTask -TaskName "Casebook Update" -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Force | Out-Null
  exit 0
}
$Repo = "DanyCoding6/sonylaw-casebook"
$Root = Join-Path $env:ProgramData "Casebook"
$Dir = Join-Path $Root "updates"
New-Item -ItemType Directory -Force -Path $Dir | Out-Null
$Log = Join-Path $Dir "update.log"
function Log($m) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm')  $m" | Add-Content $Log }

# keep the server task's settings right on older installs (checked every 5 minutes, no 3-day limit)
$taskScript = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "server-task.ps1"
if (Test-Path $taskScript) { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $taskScript }

# ---------- newer code from the main branch, without a new installer ----------
function Update-Code {
  $codeRoot = Join-Path $Root "code"
  New-Item -ItemType Directory -Force -Path $codeRoot | Out-Null
  $head = Invoke-RestMethod -Headers $headers "https://api.github.com/repos/$Repo/commits/main"
  $sha = $head.sha
  $short = $sha.Substring(0, 12)
  $when = $head.commit.committer.date
  try { $when = ([datetime]$when).ToLocalTime().ToString("d MMM yyyy HH:mm") } catch {}
  $current = (Get-Content (Join-Path $codeRoot "current.txt") -ErrorAction SilentlyContinue | Select-Object -First 1)
  $builtFrom = (Get-Content (Join-Path $app "commit.txt") -ErrorAction SilentlyContinue | Select-Object -First 1)
  if ($builtFrom -and $sha.StartsWith($builtFrom) -and -not $current) { Log "Up to date ($installed)"; return }
  if ($current -eq $short) { Log "Up to date ($installed, with changes up to $when)"; return }
  if (Test-Path (Join-Path $codeRoot "$short.failed")) { Log "Waiting for a newer update (the one from $when couldn't be used: $(Get-Content (Join-Path $codeRoot "$short.failed") | Select-Object -First 1))"; return }
  if (-not $quiet) { Log "Changes up to $when are ready; will switch to them tonight"; return }

  $zip = Join-Path $Dir "code-$short.zip"
  $dl = $headers.Clone(); $dl.Remove("Accept")
  Invoke-WebRequest -Headers $dl -Uri "https://api.github.com/repos/$Repo/zipball/$sha" -OutFile $zip -UseBasicParsing
  $tmp = Join-Path $Dir "unpack-$short"
  if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
  Expand-Archive -Path $zip -DestinationPath $tmp -Force
  $top = Get-ChildItem $tmp -Directory | Select-Object -First 1
  if (-not $top -or -not (Test-Path (Join-Path $top.FullName "app\main.py"))) { throw "The downloaded code looks incomplete" }

  # same Python packages as the ones built into this program, or it has to wait for a new installer
  $reqNew = (Get-Content (Join-Path $top.FullName "requirements.txt") -Raw -ErrorAction SilentlyContinue)
  $reqOld = (Get-Content (Join-Path $app "requirements.txt") -Raw -ErrorAction SilentlyContinue)
  if (-not $reqOld -or -not $reqNew -or ($reqNew.Trim() -ne $reqOld.Trim())) {
    Set-Content (Join-Path $codeRoot "$short.failed") "it needs a new installer"
    Log "The changes up to $when need a new installer (new packages); they'll arrive with the next one"
    Remove-Item -Recurse -Force $tmp; Remove-Item -Force $zip; return
  }

  $dest = Join-Path $codeRoot $short
  if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
  New-Item -ItemType Directory -Force -Path $dest | Out-Null
  Copy-Item -Recurse (Join-Path $top.FullName "app") $dest
  Copy-Item -Recurse (Join-Path $top.FullName "static") $dest
  Remove-Item -Recurse -Force $tmp; Remove-Item -Force $zip

  # does it start with this PC's packages? (checked against a throwaway folder, never the real files)
  $env:CASEBOOK_NO_SUPERVISOR = "1"
  $p = Start-Process -FilePath (Join-Path $app "CasebookServer.exe") -ArgumentList "--check-code", "`"$dest`"" -Wait -PassThru -WindowStyle Hidden
  Remove-Item Env:CASEBOOK_NO_SUPERVISOR
  if ($p.ExitCode -ne 0) {
    Set-Content (Join-Path $codeRoot "$short.failed") "it didn't pass its start-up check"
    Log "The changes up to $when didn't pass their start-up check; staying on the current version (see server.log)"
    Remove-Item -Recurse -Force $dest; return
  }
  Set-Content (Join-Path $dest "when.txt") $when
  Set-Content (Join-Path $codeRoot "current.txt") $short
  Log "Switched to the changes up to $when ($short)"

  # restart Vellum on the new code
  Get-Process CasebookServer -ErrorAction SilentlyContinue | Stop-Process -Force
  Start-Sleep 2
  schtasks.exe /Run /TN "Casebook Server" | Out-Null

  # keep the last three, so there's always one to go back to
  Get-ChildItem $codeRoot -Directory | Sort-Object LastWriteTime -Descending | Select-Object -Skip 3 | Remove-Item -Recurse -Force
}

try {
  $app = Split-Path -Parent $MyInvocation.MyCommand.Path
  $installed = (Get-Content (Join-Path $app "version.txt") -ErrorAction SilentlyContinue | Select-Object -First 1)
  if (-not $installed) { $installed = "0.0.0" }

  $headers = @{ "User-Agent" = "casebook-updater"; "Accept" = "application/vnd.github+json" }
  $cfgPath = Join-Path $Root "config.json"
  if (Test-Path $cfgPath) {
    $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
    if ($cfg.update_token) { $headers["Authorization"] = "Bearer $($cfg.update_token)" }
    if ($cfg.auto_update -eq $false) { Log "Automatic updates are switched off"; exit 0 }
  }
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  # never restart Vellum while people are working: only at night or just after the PC starts
  $hour = (Get-Date).Hour
  $uptime = (Get-Date) - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime
  $quiet = -not ($hour -ge 7 -and $hour -lt 20 -and $uptime.TotalMinutes -gt 15)

  $rel = Invoke-RestMethod -Headers $headers "https://api.github.com/repos/$Repo/releases/tags/latest"
  if ($rel.name -notmatch '(\d+\.\d+\.\d+)') { throw "Release has no version number" }
  $latest = $Matches[1]
  if ([version]$latest -le [version]$installed) { Update-Code; exit 0 }

  if (-not $quiet) { Log "Version $latest is ready; will install tonight"; exit 0 }

  $asset = $rel.assets | Where-Object { $_.name -in @("Vellum-Main-PC-Setup.exe", "Casebook-Main-PC-Setup.exe") } | Sort-Object { $_.name -ne "Vellum-Main-PC-Setup.exe" } | Select-Object -First 1
  if (-not $asset) { throw "Installer missing from release" }
  $exe = Join-Path $Dir "Casebook-Main-PC-Setup-$latest.exe"
  $dl = $headers.Clone(); $dl["Accept"] = "application/octet-stream"
  Invoke-WebRequest -Headers $dl -Uri $asset.url -OutFile $exe -UseBasicParsing
  if ((Get-Item $exe).Length -lt 10MB) { throw "Download looks incomplete" }

  Log "Installing $latest (was $installed)"
  $p = Start-Process -FilePath $exe -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE=1", "/LOG=`"$Dir\install-$latest.log`"" -Wait -PassThru
  if ($p.ExitCode -ne 0) { throw "Installer exit code $($p.ExitCode)" }
  Log "Updated to $latest"
  Get-ChildItem $Dir -Filter "Casebook-Main-PC-Setup-*.exe" | Sort-Object LastWriteTime -Descending | Select-Object -Skip 2 | Remove-Item -Force
} catch {
  Log "Update failed: $($_.Exception.Message)"
  # make sure Casebook is running again even if the update went wrong
  schtasks.exe /Run /TN "Casebook Server" | Out-Null
  exit 1
}
