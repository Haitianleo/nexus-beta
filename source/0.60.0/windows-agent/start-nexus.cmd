@echo off
rem Arranca el agente NEXUS solo en este equipo.
rem La primera vez crea el entorno virtual e instala las dependencias.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Preparando el entorno de NEXUS por primera vez...
    python -m venv .venv || goto :error
    ".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -e . || goto :error
)
".venv\Scripts\python.exe" -m nexus_agent serve
goto :eof

:error
echo No se pudo preparar el entorno. Comprueba que Python 3.11 o superior esta instalado.
pause
