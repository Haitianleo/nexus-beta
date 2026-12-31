# Compile the independent GPL tool from the included source in a fresh directory.
param([Parameter(Mandatory=$true)][string]$Target)
$ErrorActionPreference='Stop'
if (Test-Path -LiteralPath $Target) { throw "Choose a new build directory" }
$dest=(New-Item -ItemType Directory -Path $Target).FullName
$src=(Resolve-Path (Join-Path $PSScriptRoot '..\third_party\ooz')).Path
$vc=& "C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if(-not $vc){throw 'Install the Visual C++ x64 tools'}
Import-Module "$vc\Common7\Tools\Microsoft.VisualStudio.DevShell.dll"
Enter-VsDevShell -VsInstallPath $vc -SkipAutomaticLocation -DevCmdArguments '-arch=x64 -host_arch=x64' | Out-Null
New-Item -ItemType Directory -Path "$dest\ooz" | Out-Null
Copy-Item -LiteralPath "$src\LICENSE","$src\README-NEXUS.md" -Destination "$dest\ooz"
Copy-Item -LiteralPath "$src\src" -Destination "$dest\ooz" -Recurse
Push-Location $dest
try {
    & cl.exe /nologo /O2 /EHsc /MT /utf-8 /Fe:ooz\nexus-ooz.exe ooz\src\nexus_ooz.cpp ooz\src\bitknit.cpp ooz\src\lzna.cpp
    if($LASTEXITCODE){throw 'ooz build failed'}
} finally { Pop-Location }

