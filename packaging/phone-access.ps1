# Switches on phone access to Vellum through Tailscale (private link, no open ports).
# Run on the MAIN office PC, after Tailscale is installed and signed in.
$ErrorActionPreference = "Stop"
function Fail($msg) { Write-Host ""; Write-Host $msg -ForegroundColor Red; Read-Host "Press Enter to close"; exit 1 }

$ts = (Get-Command tailscale.exe -ErrorAction SilentlyContinue).Source
if (-not $ts) { $ts = Join-Path $env:ProgramFiles "Tailscale\tailscale.exe" }
if (-not (Test-Path $ts)) { Fail "Tailscale isn't installed on this PC. Install it from https://tailscale.com/download/windows and sign in, then run this again." }

$status = & $ts status --json | ConvertFrom-Json
if ($status.BackendState -ne "Running") { Fail "Tailscale isn't signed in or is switched off. Open Tailscale from the taskbar, sign in, then run this again." }
$name = $status.Self.DNSName.TrimEnd(".")
if (-not $name) { Fail "Couldn't find this PC's Tailscale name. In the Tailscale admin console, switch on MagicDNS and HTTPS certificates (DNS page), then run this again." }

Write-Host "Connecting Vellum to Tailscale..."
# Tailscale gives phones a proper certificate and forwards to Vellum on this PC.
# 'https+insecure' only refers to the hop inside this PC (Vellum's own office certificate).
& $ts serve --bg --https=443 https+insecure://localhost:8765
if ($LASTEXITCODE -ne 0) { Fail "Tailscale refused. Make sure HTTPS certificates are switched on in the Tailscale admin console (DNS page), then run this again." }

$url = "https://$name"
Set-Clipboard -Value $url
Write-Host ""
Write-Host "Phone access is on." -ForegroundColor Green
Write-Host "Phone address: $url  (copied)"
Write-Host "Now open Vellum > Settings > Phone access, paste it in and click Save."
Write-Host "To switch phone access off later, run:  tailscale serve reset"
Read-Host "Press Enter to close"
