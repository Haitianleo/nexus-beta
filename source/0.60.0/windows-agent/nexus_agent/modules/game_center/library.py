"""Biblioteca de juegos: lee lo que cada lanzador guarda en este PC (manifiestos, registro…).

No se consulta ningún servicio en línea ni se inventa ningún título: un juego
aparece solo si su lanzador lo tiene anotado y su carpeta de instalación existe. La única
excepción es la portada de un juego de Epic: su dirección sale del catálogo local
del lanzador y la imagen se descarga una vez del CDN de Epic (ver EpicScanner).

Steam y Epic están aquí; los demás lanzadores, en el paquete `scanners`. Todos cumplen el
mismo contrato: `launcher` (identificador corto), `games()`, `cover(app_id)` y, si pueden
contestar sin esperar, `has_cover(app_id)`.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

import psutil

from nexus_agent.core import readonly

LOG = logging.getLogger("nexus.config_detector")   # la capa 1 del detector de configuraciones
# Lanzadores que NEXUS conoce y cómo se llaman en pantalla. El orden importa: cuando el mismo juego
# sale en dos (uno de EA comprado en Steam), se queda el del lanzador que va antes.
LAUNCHERS = {
    "steam": "Steam", "epic": "Epic Games", "gog": "GOG", "xbox": "Xbox", "ea": "EA app",
    "ubisoft": "Ubisoft Connect", "amazon": "Amazon Games", "riot": "Riot Games", "battlenet": "Battle.net",
    "steamsc": "Steam (juego añadido)", "manual": "Añadido a mano",
}
LAUNCHER_ORDER = tuple(LAUNCHERS)


def launcher_name(launcher: str) -> str:
    return LAUNCHERS.get(launcher, launcher)


def safe_id(text) -> str:
    """Un identificador apto para URL: letras, números, punto, guion y guion bajo. Sin «/»."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(text))[:70]


def same_folder(a, b) -> bool:
    return _folder_key(a) == _folder_key(b)


def _folder_key(path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def is_inside(path, folder) -> bool:
    """¿Está `path` dentro de `folder` (o es la misma)? Solo por el texto de la ruta."""
    child, parent = _folder_key(path), _folder_key(folder)
    return child == parent or child.startswith(parent.rstrip("\\/") + os.sep)
_VDF_TOKEN = re.compile(r'"((?:\\.|[^"\\])*)"|([{}])')
# Paquetes de Steam que no son juegos.
STEAM_NON_GAMES = {"228980"}  # Steamworks Common Redistributables
ANTICHEAT_MARKERS = {
    "easyanticheat": "Easy Anti-Cheat",
    "start_protected_game.exe": "Easy Anti-Cheat",
    "battleye": "BattlEye",
    "vanguard": "Riot Vanguard",
}
# Trozos de nombre (carpeta o archivo) que delatan otros antitrampas o variantes de los anteriores,
# p. ej. AION2 lleva NCGuard en <juego>/Aion2/Plugins/NCGuardSDK.
ANTICHEAT_TOKENS = (
    ("easyanticheat", "Easy Anti-Cheat"), ("battleye", "BattlEye"), ("ncguard", "NCGuard"),
    ("gameguard", "nProtect GameGuard"), ("nprotect", "nProtect GameGuard"), ("xigncode", "XIGNCODE3"),
    ("anticheatexpert", "Anti-Cheat Expert"), ("eaanticheat", "EA Anti-Cheat"), ("equ8", "EQU8"),
    ("hackshield", "AhnLab HackShield"), ("mhyprot", "mhyprot"),
)


def anticheat_label(name: str) -> str | None:
    """Nombre del antitrampas al que pertenece este archivo o carpeta, o None."""
    lower = name.lower()
    if lower in ANTICHEAT_MARKERS:
        return ANTICHEAT_MARKERS[lower]
    return next((label for token, label in ANTICHEAT_TOKENS if token in lower), None)


def parse_vdf(text: str) -> dict:
    """Analiza el formato KeyValues de Valve (libraryfolders.vdf, *.acf)."""
    root: dict = {}
    stack = [root]
    key = None
    for match in _VDF_TOKEN.finditer(text):
        string, brace = match.group(1), match.group(2)
        if brace == "{":
            child: dict = {}
            stack[-1][key] = child
            stack.append(child)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
        elif key is None:
            key = string.replace("\\\\", "\\")
        else:
            stack[-1][key] = string.replace("\\\\", "\\")
            key = None
    return root


@dataclass(frozen=True)
class Game:
    id: str  # estable y apto para URL, p. ej. steam-4115450
    name: str
    launcher: str
    app_id: str
    install_dir: Path
    launch_uri: str
    # Lo que el lanzador dice que ejecuta, como rutas relativas a install_dir (p. ej. el
    # «LaunchExecutable» de Epic). Campos nuevos: siempre al final y con valor por defecto.
    exe_hints: tuple[str, ...] = ()
    package_family: str | None = None          # Xbox y Microsoft Store: PackageFamilyName
    data_dirs: tuple[Path, ...] = ()           # carpetas de datos propias del juego (fuera de la instalación)
    # Antitrampas que se sabe por el lanzador o por una lista, no por la carpeta (p. ej. Riot
    # Vanguard, que es un controlador del sistema). Solo puede añadir prudencia, nunca quitarla.
    anticheat_hint: str | None = None
    launch_args: tuple[str, ...] = ()          # cuando launch_uri es un ejecutable: sus argumentos
    # Por qué el propio lanzador no da la instalación por terminada (p. ej. Steam: descarga o actualización a
    # medias). Vacío si el lanzador no dice nada en contra.
    install_note: str = ""

    def detection(self) -> dict:
        """¿Detección confirmada o probable? Confirmada: el lanzador la da por instalada y en su carpeta hay
        algún ejecutable. Probable: falta una de las dos cosas. Se calcula una vez por objeto, como el antitrampas."""
        try:
            return self.__dict__["_detection"]
        except KeyError:
            pass
        reasons = [self.install_note] if self.install_note else []
        if not _has_executable(self.install_dir):
            reasons.append("NEXUS no encontró ningún ejecutable en su carpeta (instalación incompleta o movida)")
        found = {"level": "probable" if reasons else "confirmed", "reasons": reasons}     # códigos
        self.__dict__["_detection"] = found
        return found

    def anticheat(self) -> str | None:
        """Sistema antitrampas del juego: el que se sabe de antemano o el que hay en su carpeta.

        Recorrer la carpeta cuesta y se pregunta en cada tarjeta de juego: la respuesta se guarda en
        este objeto, que vive lo mismo que la lista de juegos de la biblioteca (GAMES_TTL).
        """
        if self.anticheat_hint:
            return self.anticheat_hint
        try:
            return self.__dict__["_anticheat"]
        except KeyError:
            found = self._find_anticheat()
            self.__dict__["_anticheat"] = found          # no es un campo: ni cambia el juego ni su igualdad
            return found

    def _find_anticheat(self) -> str | None:
        """Se miran dos niveles y, además, donde los juegos de Unreal suelen dejarlo: junto al
        ejecutable (<Proyecto>/Binaries/<plataforma>) y entre los complementos (<Proyecto>/Plugins).
        Un antitrampas instalado fuera de la carpeta del juego (como controlador del sistema) no se ve así.
        """
        try:
            entries = list(self.install_dir.iterdir())
            entries += [c for e in entries if e.is_dir() for c in _safe_iterdir(e)]
            for folder in [e for e in entries if e.is_dir()]:
                name = folder.name.lower()
                if name == "plugins":
                    entries += _safe_iterdir(folder)
                elif name == "binaries":
                    entries += [c for p in _safe_iterdir(folder) if p.is_dir() for c in _safe_iterdir(p)]
        except OSError:
            return None
        for entry in entries:
            if (label := anticheat_label(entry.name)):
                return label
        return None


def _has_executable(folder: Path, depth: int = 4, budget: int = 4000) -> bool:
    """¿Hay algún .exe en la carpeta (a pocos niveles)? Con tope de entradas: no recorre juegos enteros."""
    pending, seen = [(folder, 0)], 0
    while pending:
        current, level = pending.pop()
        for entry in _safe_iterdir(current):
            seen += 1
            if seen > budget:
                return True              # carpeta grande y llena: no es una instalación vacía
            name = entry.name.lower()
            if name.endswith(".exe"):
                return True
            if level < depth and "." not in name[-5:] and entry.is_dir():
                pending.append((entry, level + 1))
    return False


def _safe_iterdir(path: Path) -> list[Path]:
    try:
        return list(path.iterdir())
    except OSError:
        return []


def _registry_text(root, key: str, name: str) -> str | None:
    import winreg

    try:
        with winreg.OpenKey(root, key) as handle:
            return str(winreg.QueryValueEx(handle, name)[0])
    except OSError:
        return None


def real_steam_dir(candidates, is_steam=None) -> Path | None:
    """La primera carpeta que de verdad es Steam: con steam.exe y steamapps.

    «SteamPath» de HKCU no basta: algunos programas lo sobrescriben. Visto el 26-11-2026: un emulador de la
    API de Steam dentro de la carpeta de un juego (ColdClientLoader) lo dejó apuntando a esa carpeta, y NEXUS
    dejó de ver todos los juegos de Steam.
    """
    check = is_steam or (lambda p: (p / "steam.exe").is_file() and (p / "steamapps").is_dir())
    for raw in candidates:
        if not raw:
            continue
        path = Path(str(raw).replace("/", "\\"))
        if path.suffix.lower() == ".exe":
            path = path.parent
        if check(path):
            return path
        LOG.info("[capa 1] Steam: %s no es una instalación de Steam; se prueba otra ruta", path)
    return None


def _steam_path_from_registry() -> Path | None:
    if sys.platform != "win32":
        return None
    import winreg

    hkcu, hklm = winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE
    return real_steam_dir([
        _registry_text(hkcu, r"Software\Valve\Steam", "SteamPath"),
        _registry_text(hkcu, r"Software\Valve\Steam", "SteamExe"),
        _registry_text(hklm, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        _registry_text(hklm, r"SOFTWARE\Valve\Steam", "InstallPath"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Steam"),
    ])


class SteamScanner:
    launcher = "steam"

    def __init__(self, steam_path: Path | None = None) -> None:
        self.steam_path = Path(steam_path) if steam_path else _steam_path_from_registry()

    def _libraries(self) -> list[Path]:
        if not self.steam_path:
            return []
        vdf = self.steam_path / "steamapps" / "libraryfolders.vdf"
        if not vdf.is_file():
            LOG.info("[capa 1] Steam: no existe %s; se usa solo %s", vdf, self.steam_path)
            return [self.steam_path] if (self.steam_path / "steamapps").is_dir() else []
        try:
            folders = parse_vdf(vdf.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            LOG.warning("[capa 1] Steam: no se pudo leer %s: %s", vdf, exc)
            return [self.steam_path]
        return [
            Path(entry["path"])
            for entry in folders.get("libraryfolders", {}).values()
            if isinstance(entry, dict) and "path" in entry
        ]

    def games(self) -> list[Game]:
        found, seen = [], set()
        for library in self._libraries():
            steamapps = library / "steamapps"
            for manifest in sorted(steamapps.glob("appmanifest_*.acf")):
                try:
                    text = manifest.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:                  # un manifiesto ilegible no esconde los demás juegos
                    LOG.warning("[capa 1] Steam: no se pudo leer %s: %s", manifest, exc)
                    continue
                state = parse_vdf(text).get("AppState", {})
                app_id, name = state.get("appid"), state.get("name")
                install = steamapps / "common" / state.get("installdir", "")
                if not app_id or not name or app_id in STEAM_NON_GAMES or not install.is_dir() or app_id in seen:
                    continue
                seen.add(app_id)                         # el mismo juego en dos bibliotecas: el primero que existe
                try:
                    flags = int(state.get("StateFlags", "4"))
                except ValueError:
                    flags = 4
                note = "" if flags & 4 else (
                    "Steam la tiene a medias (descarga, actualización o instalación sin terminar)")
                found.append(
                    Game(f"steam-{app_id}", name, "steam", app_id, install,
                         f"steam://rungameid/{app_id}", install_note=note)
                )
        return found

    def cover(self, app_id: str, landscape: bool = False) -> Path | None:
        """La biblioteca prefiere el arte horizontal de Steam y la ficha la caja vertical."""
        if not self.steam_path:
            return None
        cache = self.steam_path / "appcache" / "librarycache"
        folder = cache / app_id
        wide = ("library_hero.jpg", "library_header.jpg", "header.jpg")
        tall = ("library_600x900.jpg", "library_capsule.jpg")
        for name in (wide + tall if landscape else tall + wide):
            old = cache / f"{app_id}_{name}"
            if old.is_file():
                return old
            if folder.is_dir():
                found = next((p for p in sorted(folder.rglob(name)) if p.is_file()), None)
                if found:
                    return found
        return None


EPIC_COVER_TYPES = ("DieselGameBoxTall", "OfferImageTall", "DieselStoreFrontTall", "CodeRedemption_340x440",
                    "Thumbnail", "DieselGameBox", "OfferImageWide", "DieselStoreFrontWide")
EPIC_IMAGE_URL = re.compile(r"^https://([a-z0-9-]+\.)*(epicgames\.com|unrealengine\.com)/[^\s\"'<>]+$", re.I)
EPIC_COVER_SIZE = "?h=900&quality=medium&resize=1&w=675"
COVER_MAX_BYTES = 8_000_000
COVER_RETRY_SECONDS = 600            # tras un fallo de descarga no se vuelve a intentar enseguida


def _image_suffix(data: bytes) -> str | None:
    """Extensión según los primeros bytes; None si no es una imagen JPEG, PNG o WebP."""
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _download(url: str) -> bytes:
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "NEXUS"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.read(COVER_MAX_BYTES + 1)


class EpicScanner:
    """Juegos de Epic por sus manifiestos.

    Portadas: el lanzador guarda su catálogo en Data/Catalog/catcache.bin (JSON en base64), con las
    imágenes de cada juego en «keyImages». Solo trae la dirección, no la imagen: NEXUS la descarga
    una vez del CDN de Epic (solo de epicgames.com o unrealengine.com) y la guarda en su carpeta.
    """

    launcher = "epic"

    def __init__(self, manifests_dir: Path | None = None, catalog_file: Path | None = None,
                 covers_dir: Path | None = None, fetch=None) -> None:
        base = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data"
        self.manifests_dir = Path(manifests_dir or base / "Manifests")
        self.catalog_file = Path(catalog_file or base / "Catalog" / "catcache.bin")
        self.covers_dir = Path(covers_dir) if covers_dir else None
        self._fetch = fetch or _download
        self._failed: dict[str, float] = {}

    def _manifest(self, app_id: str) -> dict | None:
        if not self.manifests_dir.is_dir():
            return None
        for item in sorted(self.manifests_dir.glob("*.item")):
            try:
                data = json.loads(item.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if data.get("AppName") == app_id:
                return data
        return None

    def cover_url(self, app_id: str) -> str | None:
        """Dirección de la portada en el catálogo local del lanzador (vertical si la hay)."""
        manifest = self._manifest(app_id)
        if not manifest:
            return None
        try:
            catalog = json.loads(base64.b64decode(self.catalog_file.read_bytes()))
        except (OSError, ValueError):
            return None
        if not isinstance(catalog, list):
            return None
        item_id, namespace = manifest.get("CatalogItemId"), manifest.get("CatalogNamespace")
        # Primero la entrada exacta del juego; si no está, otra del mismo espacio de nombres con imágenes.
        entries = [e for e in catalog if isinstance(e, dict) and e.get("id") == item_id]
        entries += [e for e in catalog if isinstance(e, dict) and e.get("namespace") == namespace
                    and e.get("id") != item_id]
        for entry in entries:
            images = {i.get("type"): i.get("url") for i in entry.get("keyImages") or [] if isinstance(i, dict)}
            for kind in EPIC_COVER_TYPES:
                url = images.get(kind)
                if isinstance(url, str) and EPIC_IMAGE_URL.match(url):
                    return url
        return None

    def _cached_cover(self, app_id: str) -> Path | None:
        if not self.covers_dir:
            return None
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", app_id)
        return next((p for p in (self.covers_dir / f"epic-{safe}{s}" for s in (".jpg", ".png", ".webp"))
                     if p.is_file() and p.stat().st_size), None)

    def has_cover(self, app_id: str) -> bool:
        """Sin red: ¿hay portada guardada o una dirección para descargarla?"""
        return bool(self._cached_cover(app_id) or (self.covers_dir and self.cover_url(app_id)))

    def games(self) -> list[Game]:
        found = []
        if not self.manifests_dir.is_dir():
            return found
        for item in sorted(self.manifests_dir.glob("*.item")):
            try:
                data = json.loads(item.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            # El lanzador también registra aquí plugins y el motor: solo juegos.
            if not data.get("bIsApplication") or "games" not in data.get("AppCategories", []):
                continue
            install = Path(data.get("InstallLocation", ""))
            app = data.get("AppName")
            if not app or not data.get("DisplayName") or not install.is_dir():
                continue
            # El ejecutable que abre el lanzador (relativo a la carpeta del juego), como pista.
            launch_exe = data.get("LaunchExecutable")
            hints = (launch_exe.strip(),) if isinstance(launch_exe, str) and launch_exe.strip() else ()
            found.append(
                Game(f"epic-{app}", data["DisplayName"], "epic", app, install,
                     f"com.epicgames.launcher://apps/{app}?action=launch&silent=true", exe_hints=hints)
            )
        return found

    def cover(self, app_id: str) -> Path | None:
        """Portada guardada; si no la hay, se descarga una vez del CDN de Epic y se guarda."""
        cached = self._cached_cover(app_id)
        if cached or not self.covers_dir:
            return cached
        if readonly.active():                 # pedir la portada (GET) no descarga ni guarda: lo hace el bucle del agente
            return None
        if time.monotonic() - self._failed.get(app_id, -COVER_RETRY_SECONDS) < COVER_RETRY_SECONDS:
            return None
        url = self.cover_url(app_id)
        if not url:
            return None
        if "?" not in url:
            url += EPIC_COVER_SIZE           # el CDN la entrega del tamaño de una tarjeta (~90 KB, no 1,2 MB)
        try:
            data = self._fetch(url)
        except Exception as exc:              # sin red, el CDN no responde…: sin portada por ahora
            LOG.info("[portadas] Epic %s: no se pudo descargar %s: %s", app_id, url, exc)
            self._failed[app_id] = time.monotonic()
            return None
        suffix = _image_suffix(data or b"")
        if not suffix or len(data) > COVER_MAX_BYTES:
            LOG.info("[portadas] Epic %s: %s no es una imagen válida", app_id, url)
            self._failed[app_id] = time.monotonic()
            return None
        self.covers_dir.mkdir(parents=True, exist_ok=True)
        target = self.covers_dir / f"epic-{re.sub(r'[^A-Za-z0-9_.-]', '_', app_id)}{suffix}"
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        return target


def default_scanners(covers_dir: Path | None = None, data_dir: Path | None = None) -> list:
    """Los escáneres de todos los lanzadores que NEXUS conoce, en el orden de LAUNCHER_ORDER.

    La única lista: la usan la biblioteca del agente, el diagnóstico y la línea de comandos
    (detect-configs). Con `data_dir` se incluyen los juegos añadidos a mano (<datos>/library).
    """
    from . import scanners
    from .registry import WindowsRegistry

    registry = WindowsRegistry()
    steam = SteamScanner()
    found = [steam, EpicScanner(covers_dir=covers_dir), scanners.GogScanner(registry),
             scanners.XboxScanner(registry), scanners.EaScanner(registry), scanners.UbisoftScanner(registry),
             scanners.AmazonScanner(), scanners.RiotScanner(), scanners.BattleNetScanner(),
             scanners.SteamShortcutsScanner(steam.steam_path)]
    if data_dir is not None:
        found.append(scanners.ManualScanner(Path(data_dir) / "library" / "manual.json"))
    return found


def _is_executable_path(target: str) -> bool:
    """¿Es la ruta completa de un .exe (y no una dirección steam://… o shell:…)?"""
    text = str(target or "")
    return text.lower().endswith(".exe") and (text[1:3] == ":\\" or text.startswith("\\\\"))


def _start_process(command: list[str], cwd: str) -> None:
    """Abre un programa desde su carpeta. Sin intérprete de órdenes: la lista va tal cual a Windows."""
    import subprocess

    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    try:      # fuera de la tarea del agente: así el juego no se cierra si el agente se reinicia
        subprocess.Popen(command, cwd=cwd, close_fds=True, creationflags=flags | breakaway)
    except OSError:
        subprocess.Popen(command, cwd=cwd, close_fds=True, creationflags=flags)


class GameLibrary:
    def __init__(self, scanners: list | None = None, process_lister=None, opener=None,
                 games_ttl: float | None = None, runner=None, anticheat_lookup=None) -> None:
        self.scanners = scanners if scanners is not None else default_scanners()
        self._processes = process_lister or _list_processes
        self._opener = opener or os.startfile  # type: ignore[attr-defined]
        self._runner = runner or _start_process     # (orden, carpeta): juegos que se abren por su ejecutable
        # Fase 4: antitrampas que se sabe por una lista o por el sistema (juego -> nombre o None).
        self.anticheat_lookup = anticheat_lookup
        # Repasar todos los procesos del PC cuesta: varias pantallas y tareas lo preguntan a la vez,
        # así que el resultado real se comparte durante unos segundos en vez de repetirlo cada vez.
        self._running_ttl = RUNNING_TTL if process_lister is None else 0.0
        self._running_lock = threading.Lock()
        self._running_cache: tuple[float, dict[str, list[dict]]] | None = None
        # Lo mismo con la lista de juegos: leer los manifiestos de cada lanzador en cada pregunta
        # (get(), running(), cada tarjeta, el vigilante…) era lento. En las pruebas, con procesos
        # inyectados, siempre al momento, salvo que pidan un tiempo de vida.
        if games_ttl is None:
            games_ttl = GAMES_TTL if process_lister is None else 0.0
        self._games_ttl = float(games_ttl)
        self._games_lock = threading.Lock()
        self._games_cache: tuple[float, list[Game]] | None = None
        self._failed: dict[str, str] = {}

    def games(self) -> list[Game]:
        """Juegos instalados. La lista leída de los lanzadores vale GAMES_TTL segundos."""
        with self._games_lock:
            cached = self._games_cache
            if cached is None or time.monotonic() - cached[0] >= self._games_ttl:
                cached = (time.monotonic(), self._scan())
                self._games_cache = cached
            return list(cached[1])

    def _scan(self) -> list[Game]:
        """Lee todos los lanzadores. Uno que falla no esconde los juegos de los demás."""
        found: list[Game] = []
        failed: dict[str, str] = {}
        for scanner in self.scanners:
            name = str(getattr(scanner, "launcher", type(scanner).__name__))
            try:
                found += scanner.games()
            except Exception as exc:
                failed[name] = f"{type(exc).__name__}: {exc}"
                if self._failed.get(name) != failed[name]:          # el mismo fallo no se repite en el registro
                    LOG.warning("[capa 1] %s: no se pudo leer su biblioteca y se deja fuera: %s", name, failed[name])
        self._failed = failed
        return [self._with_anticheat_hint(game) for game in self._without_duplicates(found)]

    @staticmethod
    def _without_duplicates(games: list[Game]) -> list[Game]:
        """El mismo juego en dos lanzadores sale una vez: gana el que va antes en LAUNCHER_ORDER.

        Dos juegos son el mismo si comparten carpeta de instalación. Un acceso añadido a Steam
        (steamsc) también sobra si su ejecutable está dentro de la carpeta de un juego ya listado.
        """
        def rank(game: Game) -> int:
            return LAUNCHER_ORDER.index(game.launcher) if game.launcher in LAUNCHER_ORDER else len(LAUNCHER_ORDER)

        kept: list[Game] = []
        seen: set[str] = set()
        for game in sorted(games, key=rank):                     # orden estable dentro de cada lanzador
            key = _folder_key(game.install_dir)
            if key in seen:
                continue
            if game.launcher == "steamsc" and any(is_inside(game.install_dir, other.install_dir) for other in kept):
                continue
            seen.add(key)
            kept.append(game)
        return kept

    def _with_anticheat_hint(self, game: Game) -> Game:
        """Añade el antitrampas que se sabe por una lista o por el sistema. Nunca quita el que ya trae."""
        if game.anticheat_hint or self.anticheat_lookup is None:
            return game
        try:
            hint = self.anticheat_lookup(game)
        except Exception as exc:                                  # una lista rota no esconde el juego
            LOG.warning("[antitrampas] %s: no se pudo consultar la lista: %s", game.id, exc)
            return game
        return replace(game, anticheat_hint=str(hint)) if hint else game

    def failed_scanners(self) -> dict[str, str]:
        """{lanzador: motivo} de los que fallaron en la última lectura."""
        return dict(self._failed)

    def invalidate(self) -> None:
        """La próxima pregunta vuelve a leer los lanzadores."""
        with self._games_lock:
            self._games_cache = None

    def refresh(self) -> list[Game]:
        """Vuelve a leer los lanzadores ahora, sin esperar a que caduque la lista guardada."""
        self.invalidate()
        return self.games()

    def get(self, game_id: str) -> Game:
        for game in self.games():
            if game.id == game_id:
                return game
        raise KeyError(game_id)

    def scanner(self, launcher: str):
        """El escáner de ese lanzador, o None si esta biblioteca no lo lleva."""
        return next((s for s in self.scanners if getattr(s, "launcher", None) == launcher), None)

    def cover(self, game: Game, landscape: bool = False) -> Path | None:
        for scanner in self.scanners:
            if scanner.launcher == game.launcher:
                if landscape and isinstance(scanner, SteamScanner):
                    return scanner.cover(game.app_id, landscape=True)
                return scanner.cover(game.app_id)
        return None

    def has_cover(self, game: Game) -> bool:
        """¿Hay portada? Sin descargar nada (la lista de juegos no espera a la red)."""
        for scanner in self.scanners:
            if scanner.launcher == game.launcher:
                check = getattr(scanner, "has_cover", None)
                return bool(check(game.app_id) if check else scanner.cover(game.app_id))
        return False

    def running(self) -> dict[str, list[dict]]:
        """Juegos abiertos: procesos cuyo ejecutable está en la carpeta del juego."""
        with self._running_lock:
            cached = self._running_cache
            if cached is None or time.monotonic() - cached[0] >= self._running_ttl:
                cached = (time.monotonic(), self._scan_running())
                self._running_cache = cached
            return {game_id: [dict(p) for p in procs] for game_id, procs in cached[1].items()}

    def _scan_running(self) -> dict[str, list[dict]]:
        games = self.games()
        result: dict[str, list[dict]] = {}
        for proc in self._processes():
            exe = (proc.get("exe") or "").lower()
            if not exe:
                continue
            for game in games:
                if exe.startswith(str(game.install_dir).lower() + os.sep):
                    if "memory_bytes" not in proc:        # la memoria solo se mira en los procesos del juego
                        proc = {**proc, "memory_bytes": _memory_of(proc.get("pid"))}
                    result.setdefault(game.id, []).append(proc)
        for procs in result.values():
            procs.sort(key=lambda p: p.get("memory_bytes") or 0, reverse=True)
        return result

    def launch(self, game: Game) -> None:
        """Abre el juego: por la dirección de su lanzador o, si lo que hay es un ejecutable, desde
        su carpeta y con sus argumentos (sin intérprete de órdenes)."""
        if game.launch_args or _is_executable_path(game.launch_uri):
            exe = Path(game.launch_uri)
            self._runner([str(exe), *game.launch_args], str(exe.parent))
        else:
            self._opener(game.launch_uri)
        self.invalidate()


RUNNING_TTL = 3.0      # segundos que vale la última lista de juegos abiertos
GAMES_TTL = 30.0       # segundos que vale la lista de juegos leída de los lanzadores


def _memory_of(pid) -> int | None:
    try:
        return psutil.Process(pid).memory_info().rss
    except (psutil.Error, TypeError, ValueError):
        return None


def _list_processes() -> list[dict]:
    """Procesos con su ejecutable. Sin memoria: pedirla para todos es lo que más cuesta."""
    rows = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        info = proc.info
        if info.get("exe"):
            rows.append({"pid": info["pid"], "name": info["name"], "exe": info["exe"]})
    return rows
