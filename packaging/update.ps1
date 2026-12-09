# Casebook automatic update. Runs every night at 3am on the main PC (scheduled task "Casebook Update", as SYSTEM).
# Checks the "latest" release on GitHub; if it's newer than what's installed, installs it silently.
# Builds only reach that release after they've passed the automatic tests.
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
  $rel = Invoke-RestMethod -Headers $headers "https://api.github.com/repos/$Repo/releases/tags/latest"
  if ($rel.name -notmatch '(\d+\.\d+\.\d+)') { throw "Release has no version number" }
  $latest = $Matches[1]
  if ([version]$latest -le [version]$installed) { Log "Up to date ($installed)"; exit 0 }

  # never restart Casebook while people are working: only at night or just after the PC starts
  $hour = (Get-Date).Hour
  $uptime = (Get-Date) - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime
  if ($hour -ge 7 -and $hour -lt 20 -and $uptime.TotalMinutes -gt 15) { Log "Version $latest is ready; will install tonight"; exit 0 }

  $asset = $rel.assets | Where-Object { $_.name -eq "Casebook-Main-PC-Setup.exe" } | Select-Object -First 1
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
