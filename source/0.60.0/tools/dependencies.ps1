# Pin official releases. Use a new folder outside the repository.
param([Parameter(Mandatory=$true)][string]$Target)
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $Target) { throw "Choose a new output folder." }
$dest=(New-Item -ItemType Directory -Path $Target).FullName
function Get-CheckedRelease([string]$Url,[string]$Name,[string]$Digest) {
  $local=Join-Path $dest $Name
  Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $local -TimeoutSec 120
  if ((Get-FileHash -LiteralPath $local -Algorithm SHA256).Hash -ne $Digest) { throw "SHA-256 mismatch for $Name" }
}
Get-CheckedRelease 'https://github.com/GameTechDev/PresentMon/releases/download/v2.6.0/PresentMon-2.6.0-x64.exe' 'PresentMon-2.6.0-x64.exe' 'b2a706bc6ad475749e3b7e3409263aa1e6906d45bdcf993f6dbc0f660188f1af'
Get-CheckedRelease 'https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.6/LibreHardwareMonitor.zip' 'monitor.zip' '086d9f1b5a99e643edc2cfaaac16051685b551e4c5ac0b32a57c58c0e529c001'
Expand-Archive -LiteralPath "$dest\monitor.zip" -DestinationPath "$dest\monitor"
$libs = @(Get-ChildItem -Path "$dest\monitor" -Filter 'LibreHardwareMonitorLib.dll' -Recurse)
if ($libs.Count -ne 1) { throw 'Missing sensor dependency' }
$libs[0].DirectoryName | Set-Content -LiteralPath "$dest\sensors-path.txt"

