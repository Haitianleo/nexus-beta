# Build only the public Windows client. Use a new output directory.
param(
    [Parameter(Mandatory = $true)][string]$Output,
    [Parameter(Mandatory = $true)][string]$SensorsDir,
    [Parameter(Mandatory = $true)][string]$PresentMon,
    [string]$Ooz = "",
    [string]$Python = "python",
    [switch]$Installer
)
$ErrorActionPreference = "Stop"
$Output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
$SensorsDir = (Resolve-Path $SensorsDir).Path
$PresentMon = (Resolve-Path $PresentMon).Path
$Edition = "beta"
$root = Split-Path $PSScriptRoot -Parent
$stage = Join-Path $Output "NEXUS"
if (Test-Path -LiteralPath $Output) { throw "Select a new empty output path" }
New-Item -ItemType Directory -Force "$stage\tools\sensors", "$stage\tools\presentmon" | Out-Null

Push-Location $root
try {
    $version = (& $Python -c "import nexus_agent; print(nexus_agent.__version__)").Trim()

    # Servicio (corre como SYSTEM): solo lo imprescindible, nada del servidor web.
    & $Python -m PyInstaller --noconfirm --clean --log-level WARN --name nexus-service `
        --onedir --console --paths . `
        --distpath "$Output\dist" --workpath "$Output\build\service" --specpath "$Output\build" `
        --hidden-import win32timezone --collect-all pythonnet --collect-all clr_loader `
        --exclude-module fastapi --exclude-module uvicorn --exclude-module pydantic `
        --exclude-module cryptography --exclude-module psutil --exclude-module pytest `
        nexus_service\__main__.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller fallo al empaquetar el servicio" }

    # Agente (proceso del usuario) y su linea de comandos.
    & $Python -m PyInstaller --noconfirm --clean --log-level WARN `
        --distpath "$Output\dist" --workpath "$Output\build\agent" `
        packaging\nexus-agent.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller fallo al empaquetar el agente" }

    $env:NEXUS_EDITION_DIR = "$Output\build\edition"
    & $Python packaging\edition_build.py $env:NEXUS_EDITION_DIR
    if ($LASTEXITCODE -ne 0) { throw "Could not stage public UI" }

    # Aplicacion de escritorio (ventana e icono de bandeja).
    & $Python -m PyInstaller --noconfirm --clean --log-level WARN `
        --distpath "$Output\dist" --workpath "$Output\build\desktop" `
        packaging\nexus-desktop.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller fallo al empaquetar la aplicacion de escritorio" }
}
finally { Pop-Location; Remove-Item Env:\NEXUS_EDITION_DIR -ErrorAction SilentlyContinue }
Move-Item "$Output\dist\nexus-service" "$stage\service"
Move-Item "$Output\dist\agent" "$stage\agent"
Move-Item "$Output\dist\desktop" "$stage\desktop"

# Solo la biblioteca de sensores y sus dependencias: no la aplicacion con ventana.
$libs = "LibreHardwareMonitorLib.dll", "HidSharp.dll", "BlackSharp.Core.dll",
        "DiskInfoToolkit.dll", "RAMSPDToolkit-NDD.dll"
foreach ($lib in $libs) { Copy-Item (Join-Path $SensorsDir $lib) "$stage\tools\sensors\" }
Copy-Item (Join-Path $SensorsDir "System.*.dll") "$stage\tools\sensors\"
Copy-Item (Join-Path $SensorsDir "Microsoft.Bcl.*.dll") "$stage\tools\sensors\"
Copy-Item $PresentMon "$stage\tools\presentmon\"
if ($Ooz) {
    # Descompresor ooz (GPL v3), programa aparte: solo para LEER la configuración interna de los juegos.
    $Ooz = (Resolve-Path $Ooz).Path
    if (-not (Test-Path (Join-Path $Ooz "nexus-ooz.exe"))) { throw "No hay nexus-ooz.exe en $Ooz" }
    if (-not (Test-Path (Join-Path $Ooz "LICENSE"))) { throw "Falta la licencia GPL de ooz" }
    Copy-Item $Ooz "$stage\tools\ooz" -Recurse
}
Copy-Item (Join-Path $PSScriptRoot "THIRD-PARTY-NOTICES.txt") $stage
Copy-Item (Join-Path $root "..\LICENSE") "$stage\LICENSE.txt"
"Paquete $version ($Edition) listo en $stage"

if ($Installer) {
    # ISCC: el del PATH o el de su carpeta habitual. Vale Inno Setup 7 (de 64 o de 32 bits) e Inno Setup
    # 6.6 o posterior: nexus.iss se adapta a la versión con #if Ver (ver su cabecera).
    $iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
    if (-not $iscc) {
        $iscc = @("$env:ProgramFiles\Inno Setup 7", "${env:ProgramFiles(x86)}\Inno Setup 7",
                  "${env:ProgramFiles(x86)}\Inno Setup 6") |
            ForEach-Object { Join-Path $_ "ISCC.exe" } | Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if (-not $iscc) { throw "No se encuentra Inno Setup (ISCC.exe): hace falta Inno Setup 6.6 o posterior" }
    # Imagenes del asistente (modo oscuro, azul neon; la Dev en naranja), generadas aqui mismo.
    $art = "$Output\build\installer-art"
    & $Python (Join-Path $PSScriptRoot "make_installer_art.py") --edition $Edition --out $art
    if ($LASTEXITCODE -ne 0) { throw "No se pudieron generar las imagenes del instalador" }
    & $iscc "/DStage=$stage" "/DAppVersion=$version" "/DEdition=$Edition" "/DArtDir=$art" "/O$Output\installer" `
        (Join-Path $PSScriptRoot "nexus.iss")
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup fallo" }
    # Con que Inno Setup se ha hecho: lo dice el propio instalador (la version de su formato de datos).
    foreach ($exe in Get-ChildItem "$Output\installer" -Filter *.exe) {
        $head = [System.Text.Encoding]::ASCII.GetString([System.IO.File]::ReadAllBytes($exe.FullName))
        $made = [regex]::Match($head, "Inno Setup Setup Data \(([0-9A-Za-z.\-]+)\)")
        "$($exe.Name): compilado con Inno Setup $(if ($made.Success) { $made.Groups[1].Value } else { '(version no reconocida)' }) ($iscc)"
    }
    "Instalador listo en $Output\installer"
}
