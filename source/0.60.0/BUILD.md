# Build from source · Compilar desde el código

Maintainers only. These steps do not grant permission to compile or redistribute. Use a clean Windows x64 machine with CPython 3.12, PowerShell 7, Visual C++ 2022 x64 build tools and Windows SDK. For the optional installer use Inno Setup 6.6 or 7. WebView2 is required for the desktop. Run from this source directory. Use a new build folder outside the repository. Do not run the build as administrator.

```powershell
$ErrorActionPreference = 'Stop'
$env:PYTHONDONTWRITEBYTECODE = '1'
$work = Join-Path $env:TEMP ('nexus-build-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
python -B tools/check_public.py
python -B tools/build_portable.py "$work\NEXUS-Portable.html"
python -m venv "$work\venv"
$python = "$work\venv\Scripts\python.exe"
& $python -m pip install -r windows-agent/requirements-build.txt
Push-Location windows-agent
try {
    & $python -B -m pytest -q -p no:cacheprovider tests
    if ($LASTEXITCODE) { throw "Tests failed" }
} finally { Pop-Location }
& .\tools\dependencies.ps1 -Target "$work\deps"
& .\tools\build-ooz.ps1 -Target "$work\native"
$sensors = Get-Content "$work\deps\sensors-path.txt" -First 1
& .\windows-agent\packaging\build.ps1 -Output "$work\release" -Python $python -SensorsDir $sensors -PresentMon "$work\deps\PresentMon-2.6.0-x64.exe" -Ooz "$work\native\ooz" -Installer
Get-FileHash "$work\release\installer\NEXUS-Setup-0.60.0.exe" -Algorithm SHA256
```

Omit `-Installer` to create only the unpacked application. This does not install the Windows service. The offline HTML viewer needs only the first Python build command for that file. It parses common numeric and quality settings in text files and two frame-time CSV files. It is a companion, not the whole Windows agent.

The test suite skips OCR unless `NEXUS_TEST_WINDOWS_OCR=1` and skips the optional local game file test unless `NEXUS_TEST_LOCAL_CONFIG=1`. Do not enable the latter on shared runners. See [community setup](community/README.md) for the separate room.

The sample Actions workflow in this source folder uses read-only repository permissions. It tests and compiles the application on Windows. It does not install, sign, publish a release or notify users. Manual workflow runs can retain review artifacts. Version constraints and the two verified vendor downloads help review the build. Byte-for-byte reproducibility has not been established.

For a source archive, use `python -B tools/check_public.py --zip ../NEXUS-0.60.0-src.zip` with a new target. Review any change to the file inventory, third-party licenses and paths. Scan source and binaries before distribution. Document the exact approved build and SHA-256. Preserve the source and terms for the separate GPL tool.

## Español

Para usar el visor sin instalar NEXUS, genera el HTML con `python -B tools/build_portable.py ../NEXUS-Portable.html`. Para Windows, ejecuta las instrucciones anteriores en PowerShell desde la raíz. La compilación no instala el servicio. El instalador sí sustituye la edición que ya tengas. Para hacer pruebas usa un entorno separado.
