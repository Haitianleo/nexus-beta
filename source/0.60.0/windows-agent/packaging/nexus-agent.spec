# PyInstaller: agente de NEXUS (proceso del usuario, sin privilegios).
# Genera dos ejecutables que comparten bibliotecas:
#   nexus-agent.exe  sin consola: es el que arranca solo al iniciar sesion.
#   nexus-cli.exe    con consola: diagnostico y emparejamiento (doctor, pair, devices).
import os

from PyInstaller.utils.hooks import collect_submodules

root = os.path.abspath(os.path.join(SPECPATH, ".."))
entry = os.path.join(root, "nexus_agent", "__main__.py")

hidden = (
    collect_submodules("nexus_agent")  # los modulos se cargan por nombre (importlib)
    + collect_submodules("uvicorn")
    + ["pynvml", "hid", "nexus_service.client", "nexus_service.fps", "nexus_service.protocol"]
)
# El agente no carga la biblioteca de sensores ni gestiona servicios: eso es del servicio.
excluded = ["pytest", "PyInstaller", "pythonnet", "clr_loader", "clr",
            "servicemanager", "win32serviceutil", "tkinter"]

# Idiomas: un archivo por idioma (nexus_agent/i18n/locales/*.json).
locales = [(os.path.join(root, "nexus_agent", "i18n", "locales"), "nexus_agent/i18n/locales")]
# Evidencias de los avisos de riesgo de las modificaciones gráficas (0.41).
locales.append((os.path.join(root, "nexus_agent", "modules", "game_config", "risk_rules.json"), "nexus_agent/modules/game_config"))
# Manifiesto de Ludusavi ya reducido (0.43): donde guarda cada juego sus ajustes. Lo genera tools/import_ludusavi.py.
locales.append((os.path.join(root, "nexus_agent", "modules", "game_config", "ludusavi_manifest.json.gz"), "nexus_agent/modules/game_config"))
# Fichas reducidas de juegos (0.43): solo para ordenar las pruebas de AUTO AI. Las genera la herramienta de la lista de ajustes (orden compact).
locales.append((os.path.join(root, "nexus_agent", "modules", "game_config", "settings_sheets.json"), "nexus_agent/modules/game_config"))

a = Analysis([entry], pathex=[root], datas=locales, hiddenimports=hidden, excludes=excluded)
pyz = PYZ(a.pure)
agent = EXE(pyz, a.scripts, [], exclude_binaries=True, name="nexus-agent", console=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="nexus-cli", console=True)
COLLECT(agent, cli, a.binaries, a.datas, name="agent")
