"""Opciones de arranque que la persona puso a un juego en Steam. Solo lectura: NEXUS nunca las escribe.

Steam las guarda en <Steam>\\userdata\\<id>\\config\\localconfig.vdf (KeyValues de texto):
UserLocalConfigStore > Software > Valve > Steam > apps > <appid> > LaunchOptions. Las claves se
comparan sin distinguir mayúsculas (hay versiones con «Apps»).

Algunas cambian el rendimiento sin que el menú del juego lo diga (forzar DirectX 11, otro archivo de
ajustes…): se señalan en el análisis para que NEXUS no parezca equivocarse. El texto puede llevar
datos de la persona (rutas, cuentas): se enseña en su PC, pero no va al registro de operaciones ni
al diagnóstico que se exporta.
"""

from __future__ import annotations

import re
from pathlib import Path

from nexus_agent.modules.game_center.library import parse_vdf

MAX_BYTES = 40_000_000           # localconfig.vdf crece con la cuenta; más que esto no es ese archivo
MAX_OPTIONS = 600
PATH = ("UserLocalConfigStore", "Software", "Valve", "Steam", "apps")
# Opciones que cambian el rendimiento o de dónde salen los ajustes, y qué hacen.
NOTES = (
    (re.compile(r"(?<![\w-])-(dx|d3d)11(?![\w])", re.I), "fuerza DirectX 11"),
    (re.compile(r"(?<![\w-])-(dx|d3d)12(?![\w])", re.I), "fuerza DirectX 12"),
    (re.compile(r"(?<![\w-])-vulkan(?![\w])", re.I), "fuerza Vulkan"),
    (re.compile(r"(?<![\w-])-(opengl|gl)(?![\w])", re.I), "fuerza OpenGL"),
    (re.compile(r"(?<![\w-])-ini:", re.I), "carga otro archivo de ajustes del motor"),
    (re.compile(r"(?<![\w-])-(high|useallavailablecores|malloc=\w+)(?![\w])", re.I),
     "cambia cómo usa el procesador o la memoria"),
    (re.compile(r"(?<![\w-])-(windowed|fullscreen|borderless)(?![\w])", re.I), "fuerza el modo de ventana"),
    (re.compile(r"(?<![\w-])[-+](fps_max|maxfps|limitfps|refresh|freq)\b", re.I), "pone un límite de FPS o de frecuencia"),
    (re.compile(r"(?<![\w-])-(nosplash|novid|skipintro)(?![\w])", re.I), None),      # no afecta al rendimiento
)
_CACHE: dict[str, tuple[float, int, dict]] = {}


def _child(node, name: str):
    """El hijo con ese nombre, sin distinguir mayúsculas."""
    if not isinstance(node, dict):
        return None
    wanted = name.lower()
    return next((value for key, value in node.items() if isinstance(key, str) and key.lower() == wanted), None)


def _apps(path: Path) -> dict:
    """{appid: opciones de arranque} de un localconfig.vdf, leído una vez mientras no cambie."""
    try:
        stat = path.stat()
    except OSError:
        return {}
    cached = _CACHE.get(str(path))
    if cached and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
        return cached[2]
    found: dict[str, str] = {}
    if stat.st_size <= MAX_BYTES:
        try:
            node = parse_vdf(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            node = {}
        for name in PATH:
            node = _child(node, name)
        for app_id, app in (node or {}).items() if isinstance(node, dict) else []:
            options = _child(app, "LaunchOptions")
            if isinstance(options, str) and options.strip():
                found[str(app_id)] = options.strip()[:MAX_OPTIONS]
    _CACHE[str(path)] = (stat.st_mtime, stat.st_size, found)
    return found


def notes(options: str) -> list[str]:
    """Lo que hacen las opciones que cambian el rendimiento («-dx11: fuerza DirectX 11»)."""
    found = []
    for pattern, meaning in NOTES:
        match = pattern.search(options or "")
        if match and meaning:
            found.append(f"{match.group(0).rstrip(':')}: {meaning}")
    return found


def read(steam_path, app_id) -> dict:
    """{available, value, notes} de un juego de Steam. Sin Steam, sin juego de Steam o sin opciones: vacío."""
    empty = {"available": False, "value": "", "notes": []}
    if not steam_path or not str(app_id or "").isdigit():
        return empty
    try:
        files = sorted(Path(steam_path, "userdata").glob("*/config/localconfig.vdf"),
                       key=lambda p: p.stat().st_mtime, reverse=True)       # la cuenta usada más recientemente, primero
    except OSError:
        return empty
    for path in files:
        value = _apps(path).get(str(app_id))
        if value:
            return {"available": True, "value": value, "notes": notes(value)}
    return {"available": bool(files), "value": "", "notes": []}
