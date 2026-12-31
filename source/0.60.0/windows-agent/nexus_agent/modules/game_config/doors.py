"""Prueba de puertas (0.43): por dónde le entra a un juego de Unreal una variable del motor.

Una «puerta» es un sitio de usuario que Unreal lee al arrancar. Según la documentación de Epic
(«Console Variables in C++» y «Configuration Files», leídas el 08-12-2026):

- Cada variable recuerda quién la puso, y quien manda menos no pisa a quien manda más. De menos a más:
  constructor, Scalability.ini, ajustes del juego, ajustes del proyecto, perfil de dispositivo,
  [SystemSettings] de un .ini, ConsoleVariables.ini, línea de órdenes, código del juego, consola.
- Las variables de consola de un proyecto van en la sección [ConsoleVariables] de su Engine.ini.
- De los .ini de una categoría, los últimos que se leen son los «User»: uno global para todos los juegos
  (en LocalAppData y en Documentos) y uno del proyecto, <proyecto>/Config/User<Categoría>.ini.

De ahí salen las puertas que NEXUS prueba, todas por juego y con vuelta atrás exacta:

1. Engine.ini del jugador, sección [SystemSettings] (la de siempre).
2. Engine.ini del jugador, sección [ConsoleVariables].
3. UserEngine.ini en la carpeta Config del proyecto, dentro de la instalación.

Lo que NO se usa, y por qué:
- El perfil de dispositivo (DeviceProfiles.ini): manda menos que [SystemSettings]; donde esa falla, falla él.
- Los UserEngine.ini globales: valen para TODOS los juegos de Unreal del PC, no para uno.
- ConsoleVariables.ini: va en la carpeta del motor y Epic lo reserva al desarrollador.
- La línea de órdenes (-ini:, -ExecCmds): habría que escribir las opciones de arranque de Steam, y NEXUS
  no las escribe nunca.
- Si el juego pone la variable desde su código, manda más que cualquier archivo: ninguna puerta sirve.

La sonda es UNA variable de efecto enorme y evidente, que exista en el ejecutable. Se prueba por una puerta
en cada arranque, se mide y se quita.
"""

from __future__ import annotations

from pathlib import Path

SYSTEM, CONSOLE, USER = "system_settings", "console_variables", "user_engine"
ORDER = (SYSTEM, CONSOLE, USER)
SECTIONS = {SYSTEM: "[SystemSettings]", CONSOLE: "[ConsoleVariables]", USER: "[SystemSettings]"}
NAMES = {SYSTEM: "Engine.ini, sección [SystemSettings]",
         CONSOLE: "Engine.ini, sección [ConsoleVariables]",
         USER: "UserEngine.ini en la carpeta Config del juego"}

# La imagen entera a la mitad de resolución (una cuarta parte de los píxeles). La primera no depende del
# escalador (DLSS, FSR, TSR), que muchos juegos manejan desde su código; la segunda es la escala de siempre.
PROBES = (("r.SecondaryScreenPercentage.GameViewport", "50"), ("r.ScreenPercentage", "50"))

GAIN, DOUBT = 1.30, 1.10          # +30 % de FPS: obedeció. Entre +10 % y +30 %: dudoso, se repite una vez.
GPU_DROP = 25.0                   # o la gráfica trabaja 25 puntos menos sin perder FPS (juego con tope de FPS)
OBEYED, IGNORED, UNCLEAR = "obedece", "ignora", "dudoso"


def probe(names) -> tuple[str, str] | None:
    """La sonda de este juego: la primera que exista en su ejecutable, escrita como él la escribe."""
    lower = {n.lower(): n for n in names}
    for cvar, value in PROBES:
        if cvar.lower() in lower:
            return lower[cvar.lower()], value
    return None


def target(door: str, engine_path: Path | None, install_dir, project: str | None) -> tuple[Path | None, str]:
    """(archivo, sección) de una puerta en este juego. Sin archivo, esa puerta no existe aquí."""
    if door == USER:
        if not install_dir or not project or not (Path(install_dir) / project).is_dir():
            return None, SECTIONS[door]
        return Path(install_dir) / project / "Config" / "UserEngine.ini", SECTIONS[door]
    return engine_path, SECTIONS.get(door, SECTIONS[SYSTEM])


def verdict(before: dict, after: dict) -> str:
    """¿Se notó la sonda? before/after: {"fps": media, "gpu": % de uso de la gráfica o None}."""
    fps_before, fps_after = before.get("fps"), after.get("fps")
    if not fps_before or not fps_after:
        return UNCLEAR
    if fps_after >= fps_before * GAIN:
        return OBEYED
    gpu_before, gpu_after = before.get("gpu"), after.get("gpu")
    if gpu_before and gpu_after and gpu_before - gpu_after >= GPU_DROP and fps_after >= fps_before * 0.95:
        return OBEYED
    if fps_after >= fps_before * DOUBT:
        return UNCLEAR
    return IGNORED
