"""El manifiesto de Ludusavi como otra capa del detector: dónde guarda cada juego sus ajustes.

Los datos salen de https://github.com/mtkennerly/ludusavi-manifest (licencia MIT; los recoge de
PCGamingWiki) y van dentro de NEXUS ya reducidos (tools/import_ludusavi.py): el PC del usuario no
descarga nada. Aquí solo se lee: se busca el juego (por su número de Steam o de GOG, o por su nombre
exacto) y se convierten sus rutas en carpetas y archivos de este PC.

- «c»: rutas de ajustes. El detector las mira y valida su contenido como cualquier otra.
- «v»: rutas de partidas guardadas. NEXUS no las toca nunca: lo que cae ahí no se ofrece.
"""

from __future__ import annotations

import glob
import gzip
import json
import os
import re
from functools import lru_cache
from pathlib import Path

from . import discovery

FILE = Path(__file__).with_name("ludusavi_manifest.json.gz")
MAX_MATCHES = 200
PLACEHOLDER = re.compile(r"<(\w+)>")


@lru_cache(maxsize=4)
def _index(path: str, stamp: tuple) -> dict:
    """Los juegos del manifiesto, por número de Steam, por número de GOG y por nombre normalizado."""
    index: dict = {"steam": {}, "gog": {}, "name": {}, "imported": None, "games": 0}
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, EOFError):
        return index                       # sin manifiesto, el detector sigue con sus otras capas
    index["imported"] = data.get("imported")
    for row in data.get("games") or []:
        index["games"] += 1
        if row.get("s"):
            index["steam"].setdefault(int(row["s"]), row)
        if row.get("g"):
            index["gog"].setdefault(int(row["g"]), row)
        key = discovery._norm(row.get("n") or "")
        if key:
            index["name"].setdefault(key, row)
    return index


def index(path: Path | None = None) -> dict:
    path = Path(path or FILE)
    try:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)      # si el archivo cambia, se vuelve a leer
    except OSError:
        stamp = (0, 0)
    return _index(str(path), stamp)


def find(game, path: Path | None = None) -> dict | None:
    """La ficha del juego en el manifiesto, o None. Por número de tienda; si no, por nombre exacto."""
    data = index(path)
    launcher = str(getattr(game, "launcher", "") or "").lower()
    app_id = str(getattr(game, "app_id", "") or "")
    if app_id.isdigit() and launcher in ("steam", "gog"):
        row = data[launcher].get(int(app_id))
        if row:
            return row
    return data["name"].get(discovery._norm(getattr(game, "name", "") or ""))


def _bases(pattern: str, game, locations) -> list[tuple[Path, str]]:
    """(carpeta de este PC, resto del patrón) para el principio de una ruta del manifiesto."""
    install = Path(game.install_dir)
    home_folders = [
        ("<home>/AppData/LocalLow", [locations.locallow]),
        ("<home>/AppData/Local", [locations.local]),
        ("<home>/AppData/Roaming", [locations.roaming]),
        ("<home>/Documents", locations.documents_folders()),
        ("<home>/Saved Games", locations.saved_games_folders()),
        ("<winLocalAppDataLow>", [locations.locallow]),
        ("<winLocalAppData>", [locations.local]),
        ("<winAppData>", [locations.roaming]),
        ("<winDocuments>", locations.documents_folders()),
        ("<home>", [locations.home]),
        ("<base>", [install]),
    ]
    lowered = pattern.lower()
    for prefix, folders in home_folders:
        if lowered == prefix.lower() or lowered.startswith(prefix.lower() + "/"):
            return [(Path(folder), pattern[len(prefix):].lstrip("/")) for folder in folders]
    return []


def expand(pattern: str, game, locations) -> list[Path]:
    """Lo que existe en este PC para una ruta del manifiesto (con sus comodines)."""
    app_id = str(getattr(game, "app_id", "") or "")
    values = {"storeUserId": "*", "osUserName": locations.home.name, "game": Path(game.install_dir).name,
              "storeGameId": app_id or "*"}
    found: list[Path] = []
    for base, rest in _bases(pattern, game, locations):
        rest = PLACEHOLDER.sub(lambda m: values.get(m.group(1), "\0"), rest)
        if "\0" in rest or ".." in rest.split("/"):
            continue                        # un comodín que NEXUS no sabe resolver, o una ruta que sale de su sitio
        if not rest:
            matches = [str(base)] if base.exists() else []
        else:
            matches = glob.glob(os.path.join(glob.escape(str(base)), *rest.split("/")), recursive=True)
        for match in sorted(matches)[:MAX_MATCHES]:
            path = Path(match)
            if path not in found:
                found.append(path)
    return found


def config_paths(game, row: dict, locations) -> list[Path]:
    """Carpetas y archivos de ajustes del juego que existen en este PC."""
    found: list[Path] = []
    for pattern in row.get("c") or []:
        found += [p for p in expand(pattern, game, locations) if p not in found]
    return found


def save_paths(game, row: dict, locations) -> list[Path]:
    """Carpetas y archivos de partidas guardadas del juego que existen en este PC."""
    found: list[Path] = []
    for pattern in row.get("v") or []:
        found += [p for p in expand(pattern, game, locations) if p not in found]
    return found


def is_inside(path: Path, roots: list[Path]) -> bool:
    text = os.path.normcase(str(path))
    for root in roots:
        base = os.path.normcase(str(root))
        if text == base or text.startswith(base.rstrip("\\/") + os.sep):
            return True
    return False
