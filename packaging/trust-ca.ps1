# Downloads the main office PC's own certificate authority and trusts it on this PC,
# so the connection to Vellum is encrypted without browser warnings.
param([Parameter(Mandatory = $true)][string]$Server)
$ErrorActionPreference = "Stop"
$tmp = Join-Path $env:TEMP "casebook-ca.crt"
# The office CA isn't trusted yet, so this one download skips the certificate check.
add-type @"
using System.Net; using System.Security.Cryptography.X509Certificates;
public class TrustAllCb : ICertificatePolicy { public bool CheckValidationResult(ServicePoint s, X509Certificate c, WebRequest r, int p) { return true; } }
"@
[System.Net.ServicePointManager]::CertificatePolicy = New-Object TrustAllCb
[System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12
for ($i = 0; $i -lt 3; $i++) {
  try { Invoke-WebRequest -UseBasicParsing -Uri "https://${Server}:8765/ca.crt" -OutFile $tmp; break }
  catch { if ($i -eq 2) { throw "Couldn't reach Vellum on $Server. Is that computer on, and is the name right?" }; Start-Sleep 3 }
}
$cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $tmp
if ($cert.Subject -notlike "*Casebook*") { throw "That computer didn't send a Vellum certificate." }
Import-Certificate -FilePath $tmp -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
Remove-Item $tmp
