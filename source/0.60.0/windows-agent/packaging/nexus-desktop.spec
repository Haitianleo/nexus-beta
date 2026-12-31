# PyInstaller: NEXUS Desktop, la ventana de la aplicacion (proceso del usuario).
import os
import re

from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                  VarFileInfo, VarStruct, VSVersionInfo)

root = os.path.abspath(os.path.join(SPECPATH, ".."))
package = os.path.join(root, "nexus_desktop")
icon = os.path.join(package, "nexus.ico")

# Nombre y version dentro del programa: Windows los ensena en sus avisos («NEXUS») y en el
# Administrador de tareas. Sin ellos, los avisos saldrian a nombre de «nexus-desktop».
with open(os.path.join(root, "nexus_agent", "__init__.py"), encoding="utf-8") as source:
    version = re.search(r'__version__ = "([^"]+)"', source.read()).group(1)
numbers = tuple(int(part) for part in version.split(".")[:3]) + (0,)
edition_dir = os.environ.get("NEXUS_EDITION_DIR")
edition = "dev"
if edition_dir:
    import json
    with open(os.path.join(edition_dir, "edition.json"), encoding="utf-8") as source:
        edition = json.load(source).get("edition", "beta")
title = "NEXUS Dev" if edition == "dev" else "NEXUS"
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[StringFileInfo([StringTable("040904B0", [
        StringStruct("FileDescription", title),
        StringStruct("ProductName", "NEXUS AI Ecosystem"),
        StringStruct("FileVersion", version),
        StringStruct("ProductVersion", version),
        StringStruct("InternalName", "nexus-desktop"),
        StringStruct("OriginalFilename", "nexus-desktop.exe"),
    ])]), VarFileInfo([VarStruct("Translation", [0x0409, 1200])])])

# Interfaz de la edicion (Beta o Dev) preparada por packaging/edition_build.py desde build.ps1.
# Sin ella (compilacion a mano) se empaqueta la Dev tal cual esta en el codigo fuente.
if edition_dir:
    datas = [(os.path.join(edition_dir, "ui"), "nexus_desktop/ui"),
             (os.path.join(edition_dir, "edition.json"), "nexus_desktop"), (icon, "nexus_desktop")]
else:
    datas = [(os.path.join(package, "ui"), "nexus_desktop/ui"), (icon, "nexus_desktop")]
datas.append((os.path.join(package, "menu_ocr.ps1"), "nexus_desktop"))
datas.append((os.path.join(package, "logo.png"), "nexus_desktop"))     # logo de los avisos de Windows
# Idiomas: los mismos catalogos que usa el agente (un archivo por idioma).
datas.append((os.path.join(root, "nexus_agent", "i18n", "locales"), "nexus_agent/i18n/locales"))
datas.append((os.path.join(root,"nexus_agent","modules","game_config","settings_sheets.json"), "nexus_agent/modules/game_config"))
binaries, hidden = [], []
for name in ("webview", "pythonnet", "clr_loader"):  # ventana nativa con WebView2
    d, b, h = collect_all(name)
    datas += d
    binaries += b
    hidden += h

# La ventana solo habla con el agente: no necesita el servidor web ni los modulos. psutil SI va: «Salir
# completamente de NEXUS» comprueba con el que el proceso del agente ha terminado (sin el, fallaba en silencio).
excluded = ["pytest", "PyInstaller", "fastapi", "uvicorn", "pydantic",
            "cryptography", "pynvml", "segno", "tkinter"]

a = Analysis([os.path.join(package, "__main__.py")], pathex=[root], datas=datas,
             binaries=binaries, hiddenimports=hidden, excludes=excluded)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="nexus-desktop",
          console=False, icon=icon, version=version_info)
COLLECT(exe, a.binaries, a.datas, name="desktop")
