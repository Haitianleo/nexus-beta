"""Detector de los archivos de configuración de un juego. La ÚNICA forma de encontrarlos en NEXUS.

Solo lee y localiza: nunca escribe en el juego. Lo que se puede modificar lo siguen decidiendo
el catálogo, los antitrampas y los permisos; aquí cada archivo recibe su papel («role») por el
sitio donde está, con las mismas etiquetas de siempre.

Cadena determinística, por capas:

1. Carpeta de instalación: la dan los manifiestos de Steam y Epic (biblioteca de juegos).
2. Motor y nombre INTERNO del proyecto: Unreal por <instalación>/*/Binaries/Win64/*-Win64-Shipping.exe
   (o <Proyecto>/Content/Paks), Unity por <juego>_Data/app.info (empresa y producto).
3. Rutas candidatas según el motor y genéricas, con coincidencia de nombre normalizado. Entre unas y
   otras, las rutas de ajustes que da para ese juego el manifiesto de Ludusavi (ludusavi.py); lo que el
   manifiesto llama partida guardada no se ofrece nunca.
4. Si nada de lo anterior sirve: foto de fechas antes de jugar y comparación al cerrar el juego.
5. Validación: un archivo solo se acepta si contiene claves de ajustes gráficos; confianza alto/medio/bajo.
6. Caché por juego (revalidada en cada uso) y archivo elegido a mano, que manda sobre todo.

Cada paso queda en el registro config-detector.log con lo que se probó y por qué se aceptó o rechazó.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from nexus_agent.core import readonly

from . import discovery, engines, formats, ludusavi, schema, quality_tables

LOG = logging.getLogger("nexus.config_detector")
# Si cambia la forma de buscar o lo que se guarda, la caché antigua no vale y se busca de nuevo.
# 2: la caché guarda también los descartados (rejected_list).
# 3: la capa 4 solo acepta archivos en una carpeta del juego (rehace lo aprendido antes sin esa regla).
VERSION = 3

UE_PLATFORMS = ("Windows", "WindowsNoEditor", "WinGDK", "WindowsClient")
UE_TARGETS = ("GameUserSettings.ini", "Engine.ini", "Scalability.ini", "Game.ini")

# Papeles por ubicación (las mismas etiquetas que ya entienden el catálogo y la interfaz)
ROLE_PLAYER = "ajustes del jugador"
ROLE_SAVE = "guardado del juego"
ROLE_INSTALL = "guardado dentro de la instalación"
ROLE_CLOUD = "copia de la nube de Steam"
ROLE_OUTSIDE = "elegido a mano (fuera de las carpetas de usuario)"
READ_ONLY_PREFIX = "solo lectura"
# Partidas en la nube de la Xbox app (…\Packages\<familia>\SystemAppData\wgs): nunca se escriben.
ROLE_READONLY_XBOX_SAVES = "solo lectura (partidas en la nube de Xbox)"
XBOX_SAVES = re.compile(r"[\\/]systemappdata[\\/]wgs([\\/]|$)", re.I)
XBOX_DATA_ORIGIN = "carpeta de datos del juego (Xbox)"
ROLE_READONLY_MOD = "solo lectura (carpeta de mod)"
ROLE_READONLY_UNOFFICIAL = "solo lectura (fuera de las rutas oficiales del motor)"
OFFICIAL_ENGINES = ("Unreal Engine", "Unity")      # motores cuyas rutas oficiales conoce el detector
# Carpetas de mods y de sus cargadores: «mods», «~mods», «LogicMods», UE4SS, ReShade, BepInEx…
MOD_FOLDER = re.compile(r"(^|[^a-z0-9])~?mods?([^a-z0-9]|$)|logicmods|modloader|ue4ss|reshade|bepinex|"
                        r"melonloader|modorganizer|nexusmods|vortex|thunderstore|r2modman", re.I)

# Capas de las que sale un archivo
LAYER_ENGINE, LAYER_GENERIC, LAYER_CHANGES, LAYER_MANUAL = "engine", "generic", "changes", "manual"
LAYER_MANIFEST = "manifest"          # 0.43: la ruta la da el manifiesto de Ludusavi para ese juego
LAYER_LABEL = {LAYER_ENGINE: "3 · motor", LAYER_MANIFEST: "3 · manifiesto", LAYER_GENERIC: "3 · genérica",
               LAYER_CHANGES: "4 · cambios", LAYER_MANUAL: "manual"}
LAYER_PRIORITY = {LAYER_MANUAL: 5, LAYER_ENGINE: 4, LAYER_MANIFEST: 3, LAYER_GENERIC: 2, LAYER_CHANGES: 1}
MANIFEST_ORIGIN = "ruta de ajustes de este juego según el manifiesto de Ludusavi"
MANIFEST_DEPTH = 3
MANIFEST_SKIP = {".png", ".jpg", ".jpeg", ".bmp", ".dds", ".tga", ".log", ".dmp", ".exe", ".dll", ".pak", ".zip",
                 ".bik", ".mp4", ".webm", ".wav", ".ogg", ".mp3", ".vdf", ".bak", ".tmp", ".lnk"}
HIGH, MEDIUM, LOW = "alto", "medio", "bajo"
RANK = {HIGH: 3, MEDIUM: 2, LOW: 1}

# Validación: claves fuertes (Unreal) y palabras genéricas de ajustes gráficos
STRONG_KEYS = {"sg.shadowquality", "sg.viewdistancequality", "resolutionsizex", "frameratelimit", "busevsync"}
STRONG_SECTIONS = {"scalabilitygroups", "/script/engine.gameusersettings", "systemsettings"}
STRONG_PREFIX = ("sg.", "r.")
GENERIC_WORDS = re.compile(r"resolution|shadow|v.?sync|quality|fps|texture|dlss|fsr[234]?|xess|antialias|anisotrop|ray.?trac|"
                           r"ambient.?occlusion|volumetric|reflections?|motion.?blur|view.?distance|frame.?gen|ssao|msaa|render.?scale|screen.?percentage|shader.?quality|lod.?bias|anisotropic|csm.?quality|sombra|schatten|reflejos?|阴影|纹理", re.I)

# Capa 4: qué se fotografía y qué no
SNAPSHOT_SUFFIXES = {".ini", ".cfg", ".json", ".xml", ".sav", ".toml", ".prefs", ".settings", ".conf", ".config", ".vcfg", ".vdf", ".jsonc", ".yaml", ".yml", ".gz"}
SNAPSHOT_SKIP = discovery.SKIP_DIRS | {
    "microsoft", "packages", "temp", "tmp", "google", "mozilla", "nvidia", "nvidia corporation", "amd", "intel",
    "crashdumps", "d3dscache", "programs", "steam", "epicgameslauncher", "discord", "spotify", "code",
    "npm-cache", "pip", "node_modules", "history", "indexeddb", "service worker", "gpucache", "cache_data",
    "connecteddevicesplatform", "comms", "publishers", "virtualstore", "claude", "anthropic", "electron",
    ".nexus-ai", "nexus-ai", "nexus"}
SNAPSHOT_DEPTH = 5
SNAPSHOT_MAX_FILES = 80_000
SNAPSHOT_MAX_SECONDS = 20.0
BASELINE_MAX_AGE = 30 * 60        # la foto «antes de jugar» se renueva cada media hora con el juego cerrado
SESSION_MARGIN = 60               # segundos de margen alrededor de la partida al comparar fechas
MAX_CHANGED = 5                   # candidatos de la capa 4 que se validan por partida

_LOCK = threading.RLock()
_HANDLERS: set[str] = set()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def local_time(stamp: str | None) -> str:
    """Fecha y hora guardadas (ISO, UTC) en la hora local del PC: 21/11/2026 00:05:12."""
    try:
        return datetime.fromisoformat(str(stamp)).astimezone().strftime("%d/%m/%Y %H:%M:%S")
    except (TypeError, ValueError):
        return str(stamp or "")


def _slug(game_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", game_id)


def norm(text: str) -> str:
    return discovery._norm(text or "")


_SHARED = {"microsoft", "windows", "packages", "steam", "steamapps", "epicgames", "common",
           "mygames", "savedgames", "documents", "appdata", "roaming", "local", "locallow",
           "nvidia", "nvidiacorporation", "intel", "google", "programs", "temp", "launcher"}


def name_matches(folder_name: str, keys: set[str]) -> bool:
    """Coincidencia difusa: nombres normalizados iguales, o uno dentro del otro con 6 letras o más."""
    normalized = norm(folder_name)
    return bool(normalized) and normalized not in _SHARED and any(
        normalized == k or (min(len(normalized), len(k)) >= 6 and (normalized in k or k in normalized)) for k in keys)


def setup_log(data_dir: Path | None) -> None:
    """config-detector.log en <datos>/logs, rotando a 1 MB × 3. Un solo archivo a la vez: el de la
    última carpeta de datos (así lo de otra carpeta, p. ej. las pruebas, no acaba en el registro real)."""
    if data_dir is None:
        return
    path = Path(data_dir) / "logs" / "config-detector.log"
    key = str(path).lower()
    with _LOCK:
        if key in _HANDLERS:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        except OSError:
            return
        close_log()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        handler.addFilter(lambda record: not readonly.active())       # una lectura (GET) no escribe ni el registro
        LOG.addHandler(handler)
        LOG.setLevel(logging.INFO)
        _HANDLERS.add(key)


def close_log() -> None:
    """Cierra el registro del detector (lo usa también la limpieza de las pruebas)."""
    for old in [h for h in LOG.handlers if isinstance(h, RotatingFileHandler)]:
        LOG.removeHandler(old)
        old.close()
    _HANDLERS.clear()


class Trace:
    """Lo que hizo el detector con un juego, paso a paso. Va al registro al llamar a flush().

    Se escribe al final porque un análisis que sale igual desde la caché no se registra: la app
    pregunta el estado cada pocos segundos y llenaría el registro sin decir nada nuevo.
    """

    def __init__(self, game) -> None:
        self.game = f"{game.name} ({game.id})"
        self.lines: list[str] = []

    def __call__(self, layer: str, text: str) -> None:
        self.lines.append(f"[{layer}] {text}")

    def flush(self) -> None:
        for line in self.lines:
            LOG.info("%s %s", self.game, line)


# ---------------------------------------------------------------- validación

def keys_found(entries: list[dict]) -> tuple[list[str], list[str]]:
    """(claves fuertes, claves genéricas) presentes en las entradas leídas de un archivo."""
    strong, generic = [], []
    for entry in entries:
        key, section = str(entry.get("key", "")), str(entry.get("section", ""))
        lower, section_lower = key.lower(), section.lower().strip("[]")
        if lower in STRONG_KEYS or lower.startswith(STRONG_PREFIX):
            strong.append(key)
        elif section_lower in STRONG_SECTIONS:
            strong.append(f"[{section}] {key}")
        elif (schema.graphics_context(section, key) and not schema.private(section, key)
              and (entry.get("choices") or lower in ("preset", "qualitypreset", "level", "detail"))):
            generic.append(f"[{section}] {key}")
        elif entry.get("caption") and entry.get("choices"):
            from .catalog import categorize
            if categorize(entry["caption"]):
                generic.append(key)
        elif GENERIC_WORDS.search(key):
            generic.append(key)
    return sorted(set(strong)), sorted(set(generic))


def confidence(layer: str, strong: list[str], generic: list[str]) -> str | None:
    """alto / medio / bajo según la capa y las claves; None = rechazado."""
    if layer == LAYER_MANUAL:
        return HIGH if strong else MEDIUM if generic else LOW
    if layer in (LAYER_ENGINE, LAYER_MANIFEST):
        return HIGH if len(strong) >= 2 else MEDIUM if strong or generic else None
    if layer == LAYER_CHANGES:
        return MEDIUM if strong or generic else None
    return MEDIUM if strong else LOW if generic else None


def read_and_validate(item: dict, reader=formats.read_file) -> tuple[dict, str | None, str]:
    """Lee el archivo, lo valida y devuelve (archivo con su contenido, confianza o None, motivo)."""
    item = dict(item)
    item.update(reader(Path(item["path"])))
    if item.get("opaque") and item.get("format") == "gvas":
        item["opaque"] = False            # guardado de Unreal: se entiende
    elif (item.get("opaque") and item.get("format") in ("json", "xml")
          and not item.get("error") and Path(item["path"]).suffix.lower() in (".dat", ".bin")
          and re.search(r"settings?|graphics?|video|options?|prefs|config", Path(item["path"]).stem, re.I)
          and not re.search(r"save|progress|checkpoint|profile|inventory", Path(item["path"]).stem, re.I)
          and any(keys_found(item.get("entries") or []))):
        item["opaque"] = False  # Contenedor de ajustes que en realidad contiene texto estructurado.
    elif item.get("opaque"):
        # Un .sav que no se entiende (cifrado, comprimido, formato propio) lo dice tal cual: «No reconocido».
        known = item.get("error") if item.get("save_status") == "unrecognized" else None
        item.update(format="binario", entries=[],
                    error=known or "binario con formato propio: sin identificar todavía (ver investigación profunda)")
    strong, generic = keys_found(item.get("entries") or [])
    item["keys"] = (strong + generic)[:12]
    if item.get("opaque"):
        # Un binario con nombre de ajustes no se puede validar por dentro: se queda con confianza baja.
        level = LOW
        reason = "binario con nombre de ajustes: no se puede validar por dentro"
    else:
        level = confidence(item["layer"], strong, generic)
        if level is None:
            reason = item.get("error") or "sin claves de ajustes gráficos"
        else:
            reason = (f"{len(strong)} claves fuertes y {len(generic)} genéricas"
                      + (f" (p. ej. {', '.join((strong + generic)[:3])})" if strong or generic else ""))
    item["confidence"] = level
    return item, level, reason


# ---------------------------------------------------------------- capas 2 y 3: dónde mirar

class Plan:
    """Rutas candidatas de un juego: carpetas a recorrer y archivos exactos, con su capa y su origen."""

    def __init__(self) -> None:
        self.files: list[tuple[Path, str, str]] = []          # (archivo, capa, origen)
        self.folders: list[tuple[Path, str, str, int]] = []   # (carpeta, capa, origen, tope de archivos)
        self.saves: list[Path] = []                           # partidas guardadas según el manifiesto: no se ofrecen


def name_keys(game, engine: dict) -> set[str]:
    texts = {game.name, Path(game.install_dir).name, engine.get("project") or ""}
    if engine.get("shipping_exe"):
        texts.add(engine["shipping_exe"].split("-Win64-")[0])
    return {k for k in (norm(t) for t in texts) if len(k) >= 4 and k not in _SHARED}


def data_dirs_of(game) -> list[Path]:
    """Carpetas de datos propias del juego (Game.data_dirs) que existen. Hoy las dan los juegos de la
    Xbox app, PC Game Pass y Microsoft Store: %LOCALAPPDATA%\\Packages\\<familia>\\LocalState y parecidas."""
    found = []
    for folder in getattr(game, "data_dirs", ()) or ():
        folder = Path(folder)
        if folder.is_dir() and not XBOX_SAVES.search(str(folder)):
            found.append(folder)
    return found


def package_dir(game, locations) -> Path | None:
    """%LOCALAPPDATA%\\Packages\\<PackageFamilyName> de un juego de Xbox, si existe."""
    family = getattr(game, "package_family", None)
    if not family:
        return None
    folder = locations.local / "Packages" / str(family)
    return folder if folder.is_dir() else None


def unreal_saved_in(folder: Path, project: str | None) -> list[Path]:
    """Carpetas «Saved» con la estructura de Unreal (Saved\\Config) dentro de una carpeta de datos:
    <carpeta>\\Saved, <carpeta>\\<Proyecto>\\Saved o <carpeta>\\*\\Saved."""
    options = [folder / "Saved"] + ([folder / project / "Saved"] if project else [])
    options += [child / "Saved" for child in discovery._dirs(folder)[:40]]
    return list(dict.fromkeys(saved for saved in options if (saved / "Config").is_dir()))


def in_own_data(path: Path, game, locations) -> bool:
    """¿Está el archivo en una carpeta que es del juego por definición (su paquete de Xbox)?"""
    roots = data_dirs_of(game)
    package = package_dir(game, locations)
    if package is not None:
        roots.append(package)
    return any(_inside(path, root) is not None for root in roots)


def belongs_to_game(path: Path, keys: set[str], locations) -> bool:
    """¿Está el archivo en una carpeta con el nombre del juego, del proyecto o de la empresa?

    Es la condición de la capa 4: lo que cambia durante una partida también puede ser de otro
    programa (un navegador, la telemetría de otra app…) y tener por casualidad una clave «resolution».
    Solo se miran las carpetas por debajo de la del usuario.
    """
    parts = _inside(path, locations.home)
    if parts is None:
        parts = Path(str(path).lower()).parts[1:]
    return any(name_matches(part, keys) for part in parts[:-1])


def _app_id(game) -> str | None:
    app_id = getattr(game, "app_id", None)
    return str(app_id) if app_id and str(getattr(game, "launcher", "")).lower() == "steam" else None


def manifest_candidates(game, locations, plan: Plan, trace: Trace, manifest: Path | None = None) -> None:
    """Las rutas de ajustes que el manifiesto de Ludusavi da para este juego, si lo conoce."""
    known = ludusavi.find(game, manifest)
    if not known:
        trace("capa 3", "Ludusavi: el manifiesto no conoce este juego")
        return
    plan.saves = ludusavi.save_paths(game, known, locations)
    paths = ludusavi.config_paths(game, known, locations)
    trace("capa 3", f"Ludusavi: «{known.get('n')}» · {len(known.get('c') or [])} ruta(s) de ajustes, "
                    f"{len(paths)} en este PC · {len(plan.saves)} de partidas guardadas (no se tocan)")
    for path in paths:
        trace("capa 3", f"Ludusavi: {path} → existe")
        if path.is_dir():
            plan.folders.append((path, LAYER_MANIFEST, MANIFEST_ORIGIN, 60))
        else:
            plan.files.append((path, LAYER_MANIFEST, MANIFEST_ORIGIN))


def candidates(game, engine: dict, locations, trace: Trace, manifest: Path | None = None) -> Plan:
    plan = Plan()
    install = Path(game.install_dir)
    project = engine.get("project")
    name = engine.get("name")

    if name == "Unreal Engine" and project:
        project_dir = Path(engine.get("project_dir") or install / project)
        bases = [(locations.local / project / "Saved", "ubicación estándar de Unreal Engine")]
        for saved in my_games_saved(game, project, locations):
            bases.append((saved, "Mis juegos (My Games) de Unreal Engine"))
        bases.append((project_dir / "Saved", "carpeta Saved del juego"))
        for saved, origin in bases:
            for platform in UE_PLATFORMS:
                folder = saved / "Config" / platform
                exists = folder.is_dir()
                trace("capa 3", f"Unreal: {folder} → {'existe' if exists else 'no existe'}")
                if exists:
                    plan.files += [(folder / target, LAYER_ENGINE, origin) for target in UE_TARGETS]
            # Los guardados de ajustes (.sav) de la misma carpeta Saved
            if (saved / "SaveGames").is_dir():
                plan.folders.append((saved / "SaveGames", LAYER_ENGINE, origin, 12))
        if (project_dir / "Saved").is_dir():
            plan.folders.append((project_dir / "Saved", LAYER_ENGINE, "carpeta Saved del juego", 20))
    elif name == "Unreal Engine":
        trace("capa 3", "Unreal sin ProjectName: solo rutas genéricas")

    if name == "Unity":
        company, product = engine.get("company"), project
        if company and product:
            folder = locations.locallow / company / product
            trace("capa 3", f"Unity: {folder} → {'existe' if folder.is_dir() else 'no existe'}")
            if folder.is_dir():
                plan.folders.append((folder, LAYER_ENGINE, "ubicación estándar de Unity (LocalLow)", 60))
        elif product:
            trace("capa 3", f"Unity sin app.info: se busca «{product}» en cada empresa de LocalLow")
            for company_dir in discovery._dirs(locations.locallow):
                if (company_dir / product).is_dir():
                    trace("capa 3", f"Unity: {company_dir / product} → existe")
                    plan.folders.append((company_dir / product, LAYER_ENGINE,
                                         "ubicación estándar de Unity (LocalLow)", 60))

    # Carpetas de datos propias del juego (Xbox / Microsoft Store): capa del motor si dentro está la
    # estructura de Unreal (…\Saved\Config\WinGDK\GameUserSettings.ini); si no, genérica.
    for data_dir in data_dirs_of(game):
        saved_dirs = unreal_saved_in(data_dir, project) if name == "Unreal Engine" else []
        trace("capa 3", f"Xbox: {data_dir} → " + (f"{len(saved_dirs)} carpeta(s) Saved de Unreal" if saved_dirs
                                                  else "carpeta de datos del juego"))
        for saved in saved_dirs:
            for platform in UE_PLATFORMS:
                if (saved / "Config" / platform).is_dir():
                    plan.files += [(saved / "Config" / platform / target, LAYER_ENGINE, XBOX_DATA_ORIGIN)
                                   for target in UE_TARGETS]
            if (saved / "SaveGames").is_dir():
                plan.folders.append((saved / "SaveGames", LAYER_ENGINE, XBOX_DATA_ORIGIN, 12))
        plan.folders.append((data_dir, LAYER_GENERIC, XBOX_DATA_ORIGIN, 60))

    # Manifiesto de Ludusavi: después de las rutas del motor y antes de las genéricas.
    manifest_candidates(game, locations, plan, trace, manifest)

    # Genéricas: carpetas de usuario con el nombre del juego (tienda, ProjectName o carpeta de instalación)
    keys = name_keys(game, engine)
    trace("capa 3", "nombres buscados: " + ", ".join(sorted(keys)))
    for root in locations.generic_roots():
        matched = [f for f in discovery._dirs(root) if name_matches(f.name, keys) and not discovery.linked(f)]
        trace("capa 3", f"{root}: " + (", ".join(f.name for f in matched) if matched else "sin carpetas con ese nombre"))
        plan.folders += [(f, LAYER_GENERIC, f"carpeta de usuario con el nombre del juego ({root.name})", 60)
                         for f in matched]
    titles = {norm(game.name), norm(Path(game.install_dir).name), norm(engine.get("project") or "")}
    titles = {t for t in titles if len(t) >= 4 and t not in {"game", "install", "data", "content", "windows",
                                                           "client", "common", "launcher", "shipping", "settings"}}
    for folder in locations.publisher_dirs(titles - _SHARED):
        if not any(folder == existing[0] for existing in plan.folders):
            plan.folders.append((folder, LAYER_GENERIC, "carpeta del editor y título exacto", 60))
    steam_remote = steam_remote_dirs(game, locations)
    for remote in steam_remote:
        trace("capa 3", f"Steam userdata: {remote} → existe")
        plan.folders.append((remote, LAYER_GENERIC, "nube de Steam (userdata)", 60))
    if _app_id(game) and not steam_remote:
        trace("capa 3", "Steam userdata: sin carpeta remote para este juego")
    return plan


def my_games_saved(game, project: str, locations) -> list[Path]:
    """<Documentos>/My Games/<título>/Saved de un juego Unreal, con el nombre interno y el de la tienda.

    Documentos es el que usa Windows (con OneDrive, el redirigido) y, si existe aparte, el de siempre.
    """
    return [documents / "My Games" / title / "Saved"
            for documents in locations.documents_folders() for title in dict.fromkeys([project, game.name])]


def steam_remote_dirs(game, locations) -> list[Path]:
    app_id = _app_id(game)
    steam = locations.steam
    if not app_id or not steam:
        return []
    return [user / app_id / "remote" for user in discovery._dirs(Path(steam) / "userdata")
            if (user / app_id / "remote").is_dir()]


def _inside(path: Path, base: Path) -> tuple[str, ...] | None:
    """Partes de `path` por debajo de `base`, o None si no está dentro."""
    try:
        return Path(str(path).lower()).relative_to(Path(str(base).lower())).parts
    except ValueError:
        return None


def in_mod_folder(path: Path, game, locations) -> str | None:
    """Nombre de la carpeta de mod que contiene el archivo, o None.

    Solo se miran las carpetas por debajo de la instalación o de la carpeta del usuario, para que una
    biblioteca en «D:\\Mods\\Steam» no convierta todo en mod.
    """
    parts = _inside(path, Path(game.install_dir)) or _inside(path, locations.home)
    if parts is None:
        parts = Path(str(path).lower()).parts[1:]
    for part in parts[:-1]:
        if MOD_FOLDER.search(part):
            return part
    return None


def official_folders(game, engine: dict, locations) -> list[Path]:
    """Carpetas oficiales del motor para este juego (las de la capa 3 propias de Unreal o Unity)."""
    name, project = engine.get("name"), engine.get("project")
    folders: list[Path] = []
    if name == "Unreal Engine" and project:
        bases = [locations.local / project / "Saved"] + my_games_saved(game, project, locations)
        bases += [saved for data_dir in data_dirs_of(game) for saved in unreal_saved_in(data_dir, project)]
        for base in bases:
            folders += [base / "Config" / platform for platform in UE_PLATFORMS] + [base / "SaveGames"]
    if name == "Unity" and project:
        if engine.get("company"):
            folders.append(locations.locallow / engine["company"] / project)
        else:
            folders += [company / project for company in discovery._dirs(locations.locallow)]
    known = ludusavi.find(game)
    if known:                                   # lo que el manifiesto de Ludusavi da como ajustes de este juego
        folders += [p if p.is_dir() else p.parent for p in ludusavi.config_paths(game, known, locations)]
    return folders


def is_official(path: Path, game, engine: dict, locations) -> bool:
    return any(_inside(path, folder) is not None for folder in official_folders(game, engine, locations))


def role_for(path: Path, game, locations, layer: str | None = None, engine_name: str | None = None,
             official: bool | None = None) -> str:
    """Papel de un archivo por el sitio donde está (no por lo que contiene).

    Solo lectura: lo que está en una carpeta de mod, y, en juegos Unreal o Unity, lo que no está en las
    rutas oficiales del motor (lo encontrado por nombre o por cambios durante la partida). NEXUS lo lee,
    pero AUTO AI, la guía, los experimentos y Smart Graphics nunca lo escriben.
    """
    if XBOX_SAVES.search(str(path)):
        return ROLE_READONLY_XBOX_SAVES            # ni elegido a mano: las partidas en la nube no se escriben
    if in_mod_folder(path, game, locations):
        return ROLE_READONLY_MOD
    text = str(path).lower()
    install = str(game.install_dir).lower().rstrip("\\/")
    if text.startswith(install + os.sep) or text.startswith(install + "/"):
        return ROLE_INSTALL
    steam = locations.steam
    if steam and text.startswith(str(Path(steam) / "userdata").lower()):
        return ROLE_CLOUD
    if re.search(r"[\\/]saved[\\/]savegames[\\/]", text):
        return ROLE_SAVE
    if locations.is_user_path(path):
        if layer in (LAYER_GENERIC, LAYER_CHANGES) and engine_name in OFFICIAL_ENGINES:
            return ROLE_READONLY_UNOFFICIAL
        # Elegido a mano: también solo lectura si en un juego Unreal o Unity no está en una ruta oficial.
        if layer == LAYER_MANUAL and engine_name in OFFICIAL_ENGINES and official is False:
            return ROLE_READONLY_UNOFFICIAL
        return ROLE_PLAYER
    return ROLE_OUTSIDE


def is_read_only(role: str | None) -> bool:
    return str(role or "").startswith(READ_ONLY_PREFIX)


def registry_item(registry: dict) -> dict:
    """Las preferencias de Unity en el registro, con la misma forma que un archivo leído."""
    return {"path": registry["key"], "name": "registro de Windows", "size": 0, "modified": None,
            "role": ROLE_PLAYER, "origin": "preferencias de Unity en el registro", "layer": LAYER_ENGINE,
            "opaque": False, "format": "registro", "entries": registry["entries"], "error": ""}


def _file_item(path: Path, layer: str, origin: str, role: str) -> dict | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return {"path": str(path), "name": path.name, "size": stat.st_size, "modified": stat.st_mtime,
            "role": role, "origin": origin, "layer": layer,
            "opaque": path.suffix.lower() in discovery.OPAQUE_SUFFIXES}


def _scan_manifest(folder: Path, origin: str, out: list[dict], seen: set, limit: int, saves: list[Path]) -> None:
    """Archivos de una carpeta que el manifiesto da como de ajustes: todos (también sin extensión, como los
    de Frostbite), menos imágenes, registros y demás, y menos lo que el manifiesto llama partida guardada."""
    depth = len(folder.parts)
    count = 0
    for root, dirs, files in os.walk(folder):
        if len(Path(root).parts) - depth >= MANIFEST_DEPTH:
            dirs[:] = []
        dirs[:] = sorted(d for d in dirs if d.lower() not in discovery.SKIP_DIRS and "crash" not in d.lower()
                         and not ludusavi.is_inside(Path(root) / d, saves))
        for name in sorted(files):
            path = Path(root) / name
            suffix = path.suffix.lower()
            if suffix in MANIFEST_SKIP or str(path).lower() in seen or ludusavi.is_inside(path, saves):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if not 0 < stat.st_size <= formats.MAX_BYTES:
                continue
            seen.add(str(path).lower())
            out.append({"path": str(path), "name": name, "size": stat.st_size, "modified": stat.st_mtime,
                        "role": "", "origin": origin, "opaque": suffix in discovery.OPAQUE_SUFFIXES})
            count += 1
            if count >= limit:
                return


def gather(game, plan: Plan, locations, trace: Trace | None = None, engine_name: str | None = None) -> list[dict]:
    """Archivos que existen en las rutas candidatas, en orden y sin repetir."""
    found: list[dict] = []
    seen: set[str] = set()

    def exact(files) -> None:
        for path, layer, origin in files:
            if layer == LAYER_MANIFEST and ludusavi.is_inside(path, plan.saves):
                continue                              # el manifiesto lo da también como partida guardada
            if path.is_file() and str(path).lower() not in seen:
                item = _file_item(path, layer, origin, role_for(path, game, locations, layer, engine_name))
                if item:
                    seen.add(str(path).lower())
                    found.append(item)

    # Orden: lo del motor (archivos y carpetas), luego lo del manifiesto, luego lo genérico. Así un archivo
    # que ya daba el motor sigue saliendo como del motor, y el manifiesto solo añade.
    exact(f for f in plan.files if f[1] != LAYER_MANIFEST)
    from_manifest = [f for f in plan.files if f[1] == LAYER_MANIFEST]
    ordered = sorted(plan.folders, key=lambda folder: 0 if folder[1] == LAYER_ENGINE else 1)   # estable
    for folder, layer, origin, limit in ordered:
        if layer != LAYER_ENGINE and from_manifest:
            exact(from_manifest)
            from_manifest = []
        scanned: list[dict] = []
        if layer == LAYER_MANIFEST:
            _scan_manifest(folder, origin, scanned, seen, limit, plan.saves)
        else:
            discovery._scan(folder, "", origin, scanned, seen, limit)
            if layer != LAYER_ENGINE and plan.saves:      # por nombre tampoco entra una partida guardada
                scanned = [item for item in scanned if not ludusavi.is_inside(Path(item["path"]), plan.saves)]
        for item in scanned:
            item.update(layer=layer, role=role_for(Path(item["path"]), game, locations, layer, engine_name))
        if trace:
            trace("capa 3", f"{folder}: {len(scanned)} archivos nuevos con aspecto de ajustes"
                            + (f" (tope de {limit})" if len(scanned) >= limit else ""))
        found += scanned
    exact(from_manifest)
    return found


# ---------------------------------------------------------------- el detector

class Detector:
    def __init__(self, data_dir: Path | None, locations=None, registry=None, reader=formats.read_file,
                 manifest: Path | None = None) -> None:
        self.locations = locations or discovery.Locations()
        self._manifest = manifest               # otro manifiesto de Ludusavi (las pruebas); None = el que lleva NEXUS
        self.data_dir = Path(data_dir) if data_dir else None
        self.root = self.data_dir / "game_config" / "detector" if self.data_dir else None
        self._registry = registry if registry is not None else discovery.unity_registry
        self._reader = reader
        setup_log(self.data_dir)

    # ---- caché (un JSON local por PC)

    def _cache_path(self) -> Path | None:
        return self.root / "cache.json" if self.root else None

    def _load_cache(self) -> dict:
        path = self._cache_path()
        if not path:
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_entry(self, game_id: str, entry: dict | None) -> None:
        if readonly.active():             # una lectura (GET) busca en memoria y no guarda: lo guarda el bucle del agente
            return
        path = self._cache_path()
        if not path:
            return
        with _LOCK:
            cache = self._load_cache()
            if entry is None:
                cache.pop(game_id, None)
            else:
                cache[game_id] = entry
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(cache, indent=1, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)

    def cached(self, game_id: str) -> dict | None:
        return self._load_cache().get(game_id)

    def _save_trace(self, game_id: str, trace: Trace, full: bool = True) -> None:
        """Guarda la traza. La de la última búsqueda completa nunca se pierde: lo que viene después
        (un análisis desde la caché, una partida de la capa 4) se pone delante de ella."""
        if readonly.active():
            return
        if not self.root:
            return
        path = self.root / "traces" / (_slug(game_id) + ".json")
        now = _now()
        if full:
            data = {"at": now, "lines": trace.lines[-400:], "full_at": now, "full_lines": trace.lines[-400:]}
        else:
            previous = self.trace(game_id)
            full_lines = previous.get("full_lines") or []
            data = {"at": now, "full_at": previous.get("full_at"), "full_lines": full_lines,
                    "lines": trace.lines[-100:] + ([f"— Última búsqueda completa ({local_time(previous.get('full_at'))}) —"]
                                                   + full_lines if full_lines else [])}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def trace(self, game_id: str) -> dict:
        if not self.root:
            return {"at": None, "lines": []}
        try:
            return json.loads((self.root / "traces" / (_slug(game_id) + ".json")).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"at": None, "lines": []}

    # ---- detección

    def detect(self, game, rescan: bool = False) -> dict:
        """Archivos de ajustes del juego, ya leídos y validados.

        {'engine', 'files' (con su contenido), 'rejected', 'registry', 'source', 'manual', 'best'}.
        """
        trace = Trace(game)
        if rescan:
            self.locations._publisher_cache.clear()
        with _LOCK:
            entry = self.cached(game.id) or {}
        manual = entry.get("manual")
        engine = engines.detect_engine(Path(game.install_dir))
        # Lo aprendido en la capa 4 solo sigue valiendo si está en una carpeta del juego.
        keys = name_keys(game, engine)
        learned_changes = []
        for learned in entry.get("changes") or []:
            if in_own_data(Path(learned), game, self.locations) or belongs_to_game(Path(learned), keys, self.locations):
                learned_changes.append(learned)
            else:
                trace("capa 4", f"se olvida {learned}: no está en una carpeta con el nombre del juego")
        trace("capa 1", f"instalación: {game.install_dir} ({getattr(game, 'launcher', '')} "
                        f"{getattr(game, 'app_id', '') or game.id})")
        trace("capa 2", f"motor: {engine.get('name') or 'unknown'} · ProjectName: {engine.get('project') or '-'}"
                        + (f" · empresa: {engine['company']}" if engine.get("company") else "")
                        + f" · evidencia: {engine.get('evidence')}")

        files: list[dict] = []
        rejected: list[dict] = []
        source = "scan"
        reused = None if rescan else self._from_cache(game, entry, engine, trace)
        if reused is not None:
            files, source = reused, "cache"
            # Los descartados de la última búsqueda siguen a la vista aunque esta vez no se busque.
            rejected = [r for r in entry.get("rejected_list") or [] if isinstance(r, dict) and r.get("path")]
        else:
            if rescan:
                trace("caché", "búsqueda forzada: no se usa la caché")
            plan = candidates(game, engine, self.locations, trace, self._manifest)
            for item in gather(game, plan, self.locations, trace, engine.get("name")):
                checked, level, reason = read_and_validate(item, self._reader)
                if level:
                    trace("capa 5", f"ACEPTADO {item['path']} ({level}): {reason}"
                                    + (f" · {item['role']}" if is_read_only(item["role"]) else ""))
                    files.append(checked)
                else:
                    trace("capa 5", f"RECHAZADO {item['path']}: {reason}")
                    rejected.append({"path": item["path"], "reason": reason, "layer": item["layer"]})
            # Lo que se aprendió al jugar (capa 4) sigue valiendo mientras el archivo exista y se valide.
            for learned in learned_changes:
                if any(f["path"].lower() == learned.lower() for f in files):
                    continue
                checked = self._validate_path(game, Path(learned), LAYER_CHANGES, "cambió durante la partida", trace,
                                              engine.get("name"))
                if checked:
                    files.append(checked)

        if manual:
            checked = self._validate_path(game, Path(manual), LAYER_MANUAL, "elegido a mano", trace, engine.get("name"))
            if checked:
                files = [checked] + [f for f in files if f["path"].lower() != manual.lower()]
            else:
                trace("manual", f"el archivo elegido a mano ya no se puede leer: {manual}")

        registry = None
        if engine.get("name") == "Unity":
            company_product = (engine["company"], engine["project"]) if engine.get("company") else None
            registry = self._registry(company_product, engine.get("project") or game.name)
            trace("capa 3", "Unity: registro " + (f"{registry['key']} con {len(registry['entries'])} valores"
                                                  if registry else "sin preferencias en HKCU\\Software"))
        registry_ok = False
        if registry:
            # Las PlayerPrefs de Unity se validan como un archivo más de la ruta oficial del motor.
            item = registry_item(registry)
            strong, generic = keys_found(item["entries"])
            item["keys"] = (strong + generic)[:12]
            item["confidence"] = confidence(LAYER_ENGINE, strong, generic)
            if item["confidence"]:
                registry_ok = True
                files = [f for f in files if f.get("format") != "registro"] + [item]
                trace("capa 5", f"ACEPTADO {item['path']} ({item['confidence']}): "
                                f"{len(strong)} claves fuertes y {len(generic)} genéricas"
                                + (f" (p. ej. {', '.join(item['keys'][:3])})" if item["keys"] else ""))
            else:
                trace("capa 5", f"RECHAZADO {item['path']}: sin claves de ajustes gráficos")
                rejected.append({"path": item["path"], "reason": "sin claves de ajustes gráficos",
                                 "layer": LAYER_ENGINE})

        quality_tables.enrich(game.install_dir, files)
        if not files and not manual:
            trace("capa 4", "nada aceptado en las capas 1-3: se comparará lo que cambie en la próxima partida")
        # A igual confianza gana lo elegido a mano, luego la ruta oficial del motor, luego las genéricas.
        best = max(files, key=lambda f: (RANK[f["confidence"]], LAYER_PRIORITY.get(f["layer"], 0)), default=None)
        new_entry = {
            "version": VERSION, "title_scope": True, "install_dir": str(game.install_dir), "detected_at": entry.get("detected_at") or _now(),
            "engine": engine.get("name") or "unknown", "project": engine.get("project"),
            "company": engine.get("company"), "manual": manual, "changes": learned_changes,
            "searched": self._searched(game),
            "files": [{"path": f["path"], "modified": f.get("modified"), "confidence": f["confidence"],
                       "layer": f["layer"], "origin": f["origin"], "keys": f.get("keys", [])[:6]} for f in files
                      if f.get("format") != "registro"],
            "registry": registry["key"] if registry_ok else None,
            "rejected": len(rejected),
            "rejected_list": [{"path": r["path"], "reason": r["reason"], "layer": r.get("layer")} for r in rejected[:40]],
        }
        if source == "scan":
            new_entry["detected_at"] = _now()
        trace("resultado", f"{len(files)} archivos aceptados ({source}); mejor: "
                           + (f"{best['path']} · {best['confidence']} · {LAYER_LABEL[best['layer']]}" if best
                              else "ninguno"))
        # Desde la caché y sin ningún cambio: no se escribe nada (ni caché, ni traza, ni registro).
        if source == "scan" or new_entry != entry:
            self._save_entry(game.id, new_entry)
            self._save_trace(game.id, trace, full=source == "scan")
            trace.flush()
        return {"engine": engine, "files": files, "rejected": rejected, "registry": registry, "source": source,
                "manual": manual, "best": best, "trace": trace.lines}

    def _usual_folders(self) -> list[str]:
        """Lo que valía antes de la 0.40 para cualquier juego: Documentos y Partidas guardadas del perfil."""
        return sorted(str(p).lower() for p in (self.locations.home / "Documents", self.locations.home / "Saved Games"))

    def _searched(self, game) -> list[str]:
        """Carpetas del usuario y del juego en las que se busca: la caché solo vale mientras sean las mismas."""
        folders = self.locations.documents_folders() + self.locations.saved_games_folders() + data_dirs_of(game)
        searched = sorted(str(p).lower() for p in folders)
        # 0.43: si el manifiesto de Ludusavi conoce el juego, también cuenta (y de qué fecha es): una caché
        # anterior, o de otro manifiesto, se busca de nuevo una vez. Los demás juegos conservan su caché.
        if ludusavi.find(game, self._manifest):
            searched.append(f"ludusavi:{ludusavi.index(self._manifest).get('imported')}")
        return searched

    def _from_cache(self, game, entry: dict, engine: dict, trace: Trace) -> list[dict] | None:
        """Archivos de la caché si todos siguen existiendo y validándose; None = hay que buscar."""
        if not entry:
            trace("caché", "sin resultado guardado para este juego")
            return None
        if entry.get("version") != VERSION:
            trace("caché", f"la caché es de una versión anterior del detector ({entry.get('version')}): "
                           "se busca de nuevo")
            return None
        if entry.get("install_dir") != str(game.install_dir) or entry.get("project") != engine.get("project"):
            trace("caché", "la instalación o el ProjectName cambiaron: se busca de nuevo")
            return None
        if entry.get("searched", self._usual_folders()) != self._searched(game):
            trace("caché", "las carpetas donde se busca han cambiado (p. ej. Documentos en OneDrive): se busca de nuevo")
            return None
        cached = [f for f in entry.get("files") or [] if f.get("layer") != LAYER_MANUAL]
        if not entry.get("title_scope") and any(f.get("layer") in (LAYER_GENERIC, LAYER_CHANGES) for f in cached):
            return None
        if not cached and entry.get("registry"):
            trace("caché", "los ajustes están en el registro de Windows: se vuelven a leer de ahí")
            return []
        if not cached:
            trace("caché", "la última búsqueda no encontró nada: se busca de nuevo")
            return None
        files = []
        for saved in cached:
            path = Path(saved["path"])
            if not path.is_file():
                trace("caché", f"desapareció {path}: se busca de nuevo")
                return None
            item = _file_item(path, saved["layer"], saved.get("origin", ""), role_for(path, game, self.locations,
                                                                                  saved["layer"], engine.get("name")))
            checked, level, reason = read_and_validate(item, self._reader)
            if not level:
                trace("caché", f"{path} ya no tiene claves de ajustes ({reason}): se busca de nuevo")
                return None
            files.append(checked)
        trace("caché", f"{len(files)} archivos de la caché siguen siendo válidos")
        return files

    def _validate_path(self, game, path: Path, layer: str, origin: str, trace: Trace,
                       engine_name: str | None = None) -> dict | None:
        official = None
        if layer == LAYER_MANUAL:
            official = is_official(path, game, engines.detect_engine(Path(game.install_dir)), self.locations)
        role = role_for(path, game, self.locations, layer, engine_name, official)
        item = _file_item(path, layer, origin, role) if path.is_file() else None
        if item is None:
            trace(layer, f"no existe {path}")
            return None
        checked, level, reason = read_and_validate(item, self._reader)
        if not level:
            trace(layer, f"RECHAZADO {path}: {reason}")
            return None
        trace(layer, f"ACEPTADO {path} ({level}): {reason}" + (f" · {role}" if is_read_only(role) else ""))
        return checked

    # ---- override manual

    def set_manual(self, game, path: str) -> dict:
        """Elige a mano el archivo de ajustes del juego. Se comprueba que sea un archivo legible de ajustes."""
        target = Path(path)
        suffix = target.suffix.lower()
        if not target.is_file():
            raise ValueError("Ese archivo no existe.")
        if target.stat().st_size > formats.MAX_BYTES:
            raise ValueError("Archivo demasiado grande para ser de ajustes.")
        if suffix not in discovery.CONFIG_SUFFIXES | discovery.OPAQUE_SUFFIXES:
            # Sin extensión conocida (p. ej. los perfiles de Frostbite): vale si es texto con ajustes dentro.
            if suffix in MANIFEST_SKIP or formats.sniff(target) == "binary" or not formats.read_file(target)["entries"]:
                raise ValueError("Ese tipo de archivo no es de ajustes (.ini, .cfg, .json, .xml, .sav…).")
        engine = engines.detect_engine(Path(game.install_dir))
        item = _file_item(target, LAYER_MANUAL, "elegido a mano",
                          role_for(target, game, self.locations, LAYER_MANUAL, engine.get("name"),
                                   is_official(target, game, engine, self.locations)))
        checked, level, reason = read_and_validate(item, self._reader)
        with _LOCK:
            entry = self.cached(game.id) or {"version": VERSION, "install_dir": str(game.install_dir), "files": []}
            entry["manual"] = str(target)
            self._save_entry(game.id, entry)
        LOG.info("%s (%s) [manual] elegido a mano %s (%s): %s", game.name, game.id, target, level, reason)
        warning = "" if checked["keys"] else "El archivo no tiene claves de ajustes gráficos reconocibles."
        return {"path": str(target), "confidence": level, "role": checked["role"], "keys": checked["keys"],
                "warning": warning}

    def clear_manual(self, game) -> None:
        with _LOCK:
            entry = self.cached(game.id)
            if entry and entry.get("manual"):
                entry["manual"] = None
                self._save_entry(game.id, entry)
        LOG.info("%s (%s) [manual] elección a mano quitada", game.name, game.id)

    # ---- lo que usan otras partes de NEXUS

    def roots(self, game) -> list[tuple[Path, str]]:
        """Carpetas del juego (para la investigación profunda): rutas del motor y genéricas que existen."""
        engine = engines.detect_engine(Path(game.install_dir))
        trace = Trace(game)
        plan = candidates(game, engine, self.locations, trace, self._manifest)
        roots: list[tuple[Path, str]] = []
        project = engine.get("project")
        if engine.get("name") == "Unreal Engine" and project:
            project_dir = Path(engine.get("project_dir") or Path(game.install_dir) / project)
            roots.append((self.locations.local / project / "Saved", "carpeta de usuario estándar de Unreal Engine"))
            for saved in my_games_saved(game, project, self.locations):
                roots.append((saved, "Mis juegos (My Games) de Unreal Engine"))
            roots.append((project_dir / "Saved", "carpeta Saved dentro de la instalación"))
        for folder, layer, origin, _ in plan.folders:
            if layer == LAYER_ENGINE and "Unity" in origin:
                roots.append((folder, "carpeta de usuario estándar de Unity"))
            elif layer in (LAYER_GENERIC, LAYER_MANIFEST):
                roots.append((folder, origin))
        roots += [(folder, XBOX_DATA_ORIGIN) for folder in data_dirs_of(game)]
        manual = (self.cached(game.id) or {}).get("manual")
        if manual:
            roots.append((Path(manual).parent, "carpeta del archivo elegido a mano"))
        for learned in (self.cached(game.id) or {}).get("changes") or []:
            roots.append((Path(learned).parent, "carpeta de un archivo que cambió durante la partida"))
        # Si una carpeta está dentro de otra de la lista, se queda la de fuera: nada se mira dos veces.
        existing = sorted(((p, o) for p, o in roots if p.is_dir()), key=lambda pair: len(str(pair[0])))
        seen: list[str] = []
        unique: list[tuple[Path, str]] = []
        for path, origin in existing:
            key = str(path).lower()
            if key in seen or any(key.startswith(other + os.sep) for other in seen):
                continue
            seen.append(key)
            unique.append((path, origin))
        return unique

    @staticmethod
    def engine(game) -> str | None:
        """Nombre del motor del juego (Unity, Unreal Engine…) o None si no se reconoce.

        Para mostrarlo en Smart Graphics; que solo sepa editar el GameUserSettings.ini de Unreal lo
        decide unreal_user_settings(), no esto.
        """
        return engines.detect_engine(Path(game.install_dir)).get("name")

    def unreal_user_settings(self, game) -> Path | None:
        """GameUserSettings.ini del jugador (para Smart Graphics): el elegido a mano o el mejor encontrado."""
        # Smart Graphics solo sabe editar el GameUserSettings.ini de Unreal: el resto ni se busca.
        if engines.detect_engine(Path(game.install_dir)).get("name") != "Unreal Engine":
            return None
        result = self.detect(game)
        options = [f for f in result["files"]
                   if f["name"].lower() == "gameusersettings.ini" and f["role"] == ROLE_PLAYER]
        manual = [f for f in options if f["layer"] == LAYER_MANUAL]
        if manual:
            return Path(manual[0]["path"])
        # Mismo orden de siempre: carpeta estándar antes que My Games, y Windows antes que las demás plataformas.
        options.sort(key=lambda f: (-RANK[f["confidence"]], f["origin"] != "ubicación estándar de Unreal Engine",
                                    _platform_rank(f["path"])))
        return Path(options[0]["path"]) if options else None

    # ---- capa 4: cambios reales durante la partida

    def pending(self, games) -> list:
        """Juegos en los que las capas 1-3 no aceptaron nada (necesitan la capa 4)."""
        cache = self._load_cache()
        return [g for g in games if g.id in cache and not cache[g.id].get("files") and not cache[g.id].get("manual")
                and not cache[g.id].get("registry")]

    def _baseline_path(self) -> Path | None:
        return self.root / "snapshots" / "baseline.json" if self.root else None

    def snapshot_roots(self, games) -> list[Path]:
        roots = list(self.locations.generic_roots())
        for game in games:
            roots += [r.parent for r in steam_remote_dirs(game, self.locations)]
            # «Packages» no se fotografía entero (es de todas las apps de la tienda): de un juego de
            # Xbox, solo SU carpeta Packages\<PackageFamilyName>.
            package = package_dir(game, self.locations)
            if package is not None:
                roots.append(package)
        return list(dict.fromkeys(r for r in roots if r.is_dir()))

    def take_snapshot(self, games) -> dict:
        """Foto {ruta: fecha} de los archivos de ajustes en las raíces genéricas. Con tope de tamaño y tiempo."""
        files: dict[str, float] = {}
        started = time.monotonic()
        cut = ""
        for root in self.snapshot_roots(games):
            base_depth = len(root.parts)
            for folder, dirs, names in os.walk(root):
                depth = len(Path(folder).parts) - base_depth
                dirs[:] = [] if depth >= SNAPSHOT_DEPTH else [
                    d for d in dirs if d.lower() not in SNAPSHOT_SKIP and not d.startswith(".") and "crash" not in d.lower()]
                for name in names:
                    if os.path.splitext(name)[1].lower() in SNAPSHOT_SUFFIXES:
                        path = os.path.join(folder, name)
                        try:
                            files[path] = os.stat(path).st_mtime
                        except OSError:
                            continue
                if len(files) >= SNAPSHOT_MAX_FILES:
                    cut = f"tope de {SNAPSHOT_MAX_FILES} archivos"
                elif time.monotonic() - started > SNAPSHOT_MAX_SECONDS:
                    cut = f"tope de {SNAPSHOT_MAX_SECONDS:.0f} s"
                if cut:
                    break
            if cut:
                break
        LOG.info("[capa 4] foto de %d archivos en %.1f s%s", len(files), time.monotonic() - started,
                 f" (cortada: {cut})" if cut else "")
        return {"taken_at": time.time(), "files": files, "cut": cut}

    def ensure_baseline(self, games, open_ids: set) -> bool:
        """Con algún juego pendiente y cerrado, guarda la foto «antes de jugar» si falta o es vieja."""
        waiting = [g for g in self.pending(games) if g.id not in open_ids]
        path = self._baseline_path()
        if not waiting or not path or open_ids & {g.id for g in self.pending(games)}:
            return False
        try:
            if time.time() - path.stat().st_mtime < BASELINE_MAX_AGE:
                return False
        except OSError:
            pass
        snapshot = self.take_snapshot(waiting)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(snapshot), encoding="utf-8")
        tmp.replace(path)
        return True

    def session_started(self, game, at: float | None = None) -> None:
        """El juego se abrió: se congela la foto «antes de jugar» para esta partida."""
        if game.id not in {g.id for g in self.pending([game])}:
            return
        baseline = self._baseline_path()
        if not baseline or not baseline.is_file():
            LOG.info("%s (%s) [capa 4] se abrió sin foto previa: se compara la próxima vez", game.name, game.id)
            return
        target = self.root / "snapshots" / (_slug(game.id) + ".json")
        data = json.loads(baseline.read_text(encoding="utf-8"))
        data["session_start"] = at or time.time()
        target.write_text(json.dumps(data), encoding="utf-8")
        LOG.info("%s (%s) [capa 4] partida empezada: foto de %d archivos", game.name, game.id, len(data["files"]))

    def session_ended(self, game, at: float | None = None) -> list[str]:
        """El juego se cerró: los archivos que cambiaron durante la partida y se validan pasan a ser suyos."""
        if not self.root:
            return []
        source = self.root / "snapshots" / (_slug(game.id) + ".json")
        if not source.is_file():
            return []
        trace = Trace(game)
        before = json.loads(source.read_text(encoding="utf-8"))
        source.unlink(missing_ok=True)
        start, end = before.get("session_start", 0) - SESSION_MARGIN, (at or time.time()) + SESSION_MARGIN
        after = self.take_snapshot([game])["files"]
        changed = [(path, mtime) for path, mtime in after.items()
                   if start <= mtime <= end and before["files"].get(path) != mtime]
        trace("capa 4", f"{len(changed)} archivos cambiaron durante la partida")
        engine = engines.detect_engine(Path(game.install_dir))
        keys = name_keys(game, engine)
        # Solo cuenta lo que está en una carpeta con el nombre del juego, del proyecto o de la empresa.
        def mine(path: str) -> bool:
            return in_own_data(Path(path), game, self.locations) or belongs_to_game(Path(path), keys, self.locations)

        others = [path for path, _ in changed if not mine(path)]
        changed = [(path, mtime) for path, mtime in changed if mine(path)]
        if others:
            trace("capa 4", f"{len(others)} descartados por no estar en una carpeta del juego (p. ej. {others[0]})")
        changed.sort(key=lambda pm: -pm[1])                          # los más recientes primero
        accepted = []
        for path, _ in changed[:MAX_CHANGED * 4]:
            if len(accepted) >= MAX_CHANGED:
                break
            checked = self._validate_path(game, Path(path), LAYER_CHANGES, "cambió durante la partida", trace,
                                          engine.get("name"))
            if checked:
                accepted.append(path)
        if accepted:
            with _LOCK:
                entry = self.cached(game.id) or {"version": VERSION, "install_dir": str(game.install_dir), "files": []}
                entry["changes"] = list(dict.fromkeys((entry.get("changes") or []) + accepted))
                self._save_entry(game.id, entry)
        trace("capa 4", f"{len(accepted)} candidatos aceptados" + (": " + ", ".join(accepted) if accepted else ""))
        self._save_trace(game.id, trace, full=False)
        trace.flush()
        return accepted

    # ---- tabla de depuración

    def scan_all(self, games, rescan: bool = False) -> list[dict]:
        rows = []
        for game in games:
            try:
                result = self.detect(game, rescan=rescan)
            except Exception as exc:          # un juego roto no detiene la tabla
                LOG.exception("%s (%s) error del detector", game.name, game.id)
                rows.append({"game_id": game.id, "game": game.name, "engine": "error", "project": None,
                             "file": None, "confidence": None, "layer": None, "error": str(exc)})
                continue
            best = result["best"]
            rows.append({
                "game_id": game.id, "game": game.name, "engine": result["engine"].get("name") or "unknown",
                "project": result["engine"].get("project"), "file": best["path"] if best else None,
                "confidence": best["confidence"] if best else None,
                "layer": LAYER_LABEL[best["layer"]] if best else None,
                "files": len(result["files"]), "source": result["source"],
                "rejected": len(result["rejected"]),
                "registry": result["registry"]["key"] if result["registry"] else None,
            })
        return rows


def _platform_rank(path: str) -> int:
    parts = [p.lower() for p in Path(path).parts]
    for index, platform in enumerate(UE_PLATFORMS):
        if platform.lower() in parts:
            return index
    return len(UE_PLATFORMS)


def format_table(rows: list[dict]) -> str:
    """Tabla de texto: juego | motor | ProjectName | archivo encontrado | confianza | capa."""
    head = ("juego", "motor", "ProjectName", "archivo encontrado", "confianza", "capa")
    body = [(r["game"], r["engine"], r.get("project") or "-", r.get("file") or "(ninguno)",
             r.get("confidence") or "-", r.get("layer") or "-") for r in rows]
    widths = [max(len(str(x)) for x in col) for col in zip(head, *body)]
    line = lambda cells: " | ".join(str(c).ljust(w) for c, w in zip(cells, widths))  # noqa: E731
    return "\n".join([line(head), "-+-".join("-" * w for w in widths)] + [line(r) for r in body])
