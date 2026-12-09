# Keeps Vellum's office server running on the main PC.
# The "Casebook Server" task starts it when the person signs in, then checks every 5 minutes and starts it
# again if it has stopped (the server itself also restarts after a crash). It is never stopped for running
# too long: Windows' default would stop it after 3 days.
# Run by the installer with -Create; run every night by update.ps1 so older installs get the same settings.
param([switch]$Create, [string]$Exe)
$ErrorActionPreference = "Stop"
$Name = "Casebook Server"
$Log = Join-Path $env:ProgramData "Casebook\updates\update.log"
function Log($m) { try { "$(Get-Date -Format 'yyyy-MM-dd HH:mm')  $m" | Add-Content $Log } catch {} }

try {
  if ($Create) {
    $me = "$env:USERDOMAIN\$env:USERNAME"
    $action = New-ScheduledTaskAction -Execute $Exe
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $me
    $principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger -Principal $principal -Force | Out-Null
  }
  $t = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
  if (-not $t) { exit 0 }
  $t.Settings.ExecutionTimeLimit = "PT0S"
  $t.Settings.MultipleInstances = "IgnoreNew"
  $t.Settings.DisallowStartIfOnBatteries = $false
  $t.Settings.StopIfGoingOnBatteries = $false
  $every5 = (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)).Repetition
  $every5.Duration = ""                                  # empty = for as long as the person is signed in
  foreach ($tr in $t.Triggers) { $tr.Repetition = $every5 }
  Set-ScheduledTask -InputObject $t | Out-Null
  Log "Server task: checks every 5 minutes, no time limit"
} catch {
  Log "Server task settings not changed: $($_.Exception.Message)"
}
