"""Piezas comunes para buscar los ajustes de un juego. Solo lectura.

Carpetas de usuario (inyectables en las pruebas), filtros de archivos y la lectura de las
preferencias de Unity en el registro. La búsqueda en sí, por capas y con validación, está en
detector.py: es la única forma de encontrar los archivos de configuración en NEXUS.
"""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

CONFIG_SUFFIXES = {".ini", ".cfg", ".conf", ".json", ".xml", ".toml", ".config", ".settings", ".prefs", ".txt", ".vdf", ".vcfg", ".jsonc", ".yaml", ".yml", ".gz"}
OPAQUE_SUFFIXES = {".sav", ".dat", ".bin", ".save"}
NAME_HINT = re.compile(r"setting|config|option|graphic|video|display|prefs|render|quality|user|cvars?|videoconfig|renderer|gamerprofile", re.I)
SKIP_DIRS = {"logs", "crashes", "cache", "shadercache", "webcache", "crashreportclient", "screenshots",
             "savegames_backup", "telemetry", "pipelinecaches", "derivedatacache", "analytics",
             "easyanticheat", "battleye", "localization", "licenses",
             # Xbox / Microsoft Store: partidas en la nube (SystemAppData\wgs, binario). Ni se miran ni se tocan.
             "systemappdata", "wgs"}
MAX_FILES_PER_ROOT = 60
_AUTO = object()


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _steam_path_from_registry() -> Path | None:
    """La carpeta real de Steam (la misma regla que la biblioteca de juegos: no se fía solo de SteamPath)."""
    from nexus_agent.modules.game_center.library import _steam_path_from_registry as real
    return real()


# Carpetas conocidas de Windows (KnownFolders.h del SDK de Windows). Con la copia de seguridad de OneDrive
# activada, Documentos deja de estar en %USERPROFILE%\Documents: solo Windows sabe dónde está.
FOLDERID_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"
FOLDERID_SAVED_GAMES = "{4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}"
KNOWN_FOLDERS = {"documents": FOLDERID_DOCUMENTS, "saved_games": FOLDERID_SAVED_GAMES}
# Respaldo: los mismos datos en el registro del usuario (valores REG_EXPAND_SZ).
SHELL_FOLDERS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
SHELL_FOLDER_VALUES = {"documents": "Personal", "saved_games": FOLDERID_SAVED_GAMES}


def _known_folder_from_shell(folder_id: str) -> Path | None:
    """SHGetKnownFolderPath: la carpeta tal como la tiene Windows ahora. None si Windows no la da."""
    import ctypes
    import uuid

    class Guid(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16),
                    ("d", ctypes.c_ubyte * 8)]

    guid = Guid.from_buffer_copy(uuid.UUID(folder_id).bytes_le)
    get = ctypes.WinDLL("shell32").SHGetKnownFolderPath
    get.argtypes = [ctypes.POINTER(Guid), ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    get.restype = ctypes.c_long
    free = ctypes.WinDLL("ole32").CoTaskMemFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = None
    pointer = ctypes.c_void_p()
    try:
        if get(ctypes.byref(guid), 0, None, ctypes.byref(pointer)) != 0 or not pointer.value:
            return None
        text = ctypes.wstring_at(pointer.value)
    finally:
        free(pointer)                      # lo reserva Windows: se libera siempre, también si falló
    return Path(text) if text else None


def _known_folder_from_registry(value_name: str) -> Path | None:
    """La misma carpeta leída de «User Shell Folders» (HKCU), con sus variables expandidas."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SHELL_FOLDERS_KEY) as key:
            raw, kind = winreg.QueryValueEx(key, value_name)
    except OSError:
        return None
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = winreg.ExpandEnvironmentStrings(raw) if kind == winreg.REG_EXPAND_SZ else raw
    return None if "%" in text else Path(text)       # una variable sin expandir no es una ruta


def windows_known_folders() -> dict[str, Path]:
    """{"documents": …, "saved_games": …} tal como los tiene Windows. Lo que no se sabe no sale.

    Primero se pregunta a Windows; si no contesta, al registro del usuario. Nunca lanza excepciones.
    """
    if sys.platform != "win32":
        return {}
    found: dict[str, Path] = {}
    for name, folder_id in KNOWN_FOLDERS.items():
        path = None
        for reader, argument in ((_known_folder_from_shell, folder_id),
                                 (_known_folder_from_registry, SHELL_FOLDER_VALUES[name])):
            try:
                path = reader(argument)
            except Exception:                 # sin shell32, valor con otro tipo…: se prueba lo siguiente
                path = None
            if path is not None and path.is_absolute():
                found[name] = path
                break
    return found


def _same_folder(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


class Locations:
    """Carpetas de usuario donde buscar (inyectables en las pruebas)."""

    def __init__(self, home: Path | None = None, env: dict | None = None, steam=_AUTO,
                 known_folders=_AUTO) -> None:
        real_pc = env is None and home is None
        # Steam (para userdata/<id>/<appid>/remote): del registro solo en el PC real, nunca en las pruebas.
        if steam is _AUTO:
            steam = _AUTO if real_pc else None
        self._steam = steam
        self._publisher_cache = {}
        # Documentos y Partidas guardadas: a Windows solo se le pregunta en el PC real. Las pruebas
        # pueden pasar su propio lector (una función que devuelve {"documents": …, "saved_games": …}).
        if known_folders is _AUTO:
            known_folders = windows_known_folders if real_pc else None
        env = env if env is not None else os.environ
        self.home = Path(home or Path.home())
        self.local = Path(env.get("LOCALAPPDATA") or self.home / "AppData" / "Local")
        self.roaming = Path(env.get("APPDATA") or self.home / "AppData" / "Roaming")
        self.locallow = self.local.parent / "LocalLow"
        known = self._known(known_folders)
        self.documents = known.get("documents") or self.home / "Documents"
        self.saved_games = known.get("saved_games") or self.home / "Saved Games"

    @staticmethod
    def _known(reader) -> dict[str, Path]:
        """Lo que dice el lector de carpetas conocidas; si falla o no hay, nada (se usa lo de siempre)."""
        if reader is None:
            return {}
        try:
            found = reader() or {}
        except Exception:
            return {}
        return {name: Path(path) for name, path in found.items() if path and Path(path).is_absolute()}

    @classmethod
    def for_local_appdata(cls, local: Path) -> "Locations":
        """Las carpetas de usuario que corresponden a un %LOCALAPPDATA% dado (…/AppData/Local)."""
        local = Path(local)
        is_standard = local.name.lower() == "local" and local.parent.name.lower() == "appdata"
        home = local.parent.parent if is_standard else local
        return cls(home=home, env={"LOCALAPPDATA": str(local), "APPDATA": str(local.parent / "Roaming")})

    @property
    def steam(self) -> Path | None:
        if self._steam is _AUTO:
            self._steam = _steam_path_from_registry()
        return self._steam

    def _with_profile_copy(self, real: Path, name: str) -> list[Path]:
        """La carpeta que usa Windows y, si es otra y existe, la de siempre en %USERPROFILE%."""
        usual = self.home / name
        if _same_folder(real, usual) or not usual.is_dir():
            return [real]
        return [real, usual]

    def documents_folders(self) -> list[Path]:
        """Documentos: el de Windows y, si es otro y existe, %USERPROFILE%\\Documents. Hay juegos que
        ignoran la redirección de OneDrive y siguen escribiendo en el de siempre."""
        return self._with_profile_copy(self.documents, "Documents")

    def saved_games_folders(self) -> list[Path]:
        return self._with_profile_copy(self.saved_games, "Saved Games")

    def _documents_roots(self) -> list[Path]:
        return [root for folder in self.documents_folders() for root in (folder, folder / "My Games")]

    def user_roots(self) -> list[Path]:
        return [self.local, self.roaming, *self._documents_roots(), *self.saved_games_folders()]

    def generic_roots(self) -> list[Path]:
        """Raíces genéricas (cualquier motor): Saved Games, Documents, My Games, %APPDATA% y %LOCALAPPDATA%."""
        return [*self.saved_games_folders(), *self._documents_roots(), self.roaming, self.local]

    def is_user_path(self, path: Path) -> bool:
        roots = (self.local.parent, self.local, self.locallow, self.roaming,
                 *self.documents_folders(), *self.saved_games_folders())
        try:
            resolved = path.resolve()
            return any(resolved.is_relative_to(root.resolve()) for root in roots)
        except (OSError, RuntimeError):
            return False

    def publisher_dirs(self, titles: set[str]) -> list[Path]:
        """Índice de un solo nivel de editor. Solo se abren archivos bajo títulos exactos."""
        result = set()
        for root in dict.fromkeys([*self.generic_roots(), self.locallow]):
            now = time.monotonic()
            stamp, index = self._publisher_cache.get(root, (-1000, {}))
            if now - stamp >= 60:
                index = {}
                for parent in _dirs(root):
                    if (parent.name.lower() in SKIP_DIRS | {"microsoft", "steam", "packages", "temp",
                            "google", "mozilla", "programs", "windows", "node_modules", "my games"}
                            or parent.name.startswith(".") or linked(parent)):
                        continue
                    for child in _dirs(parent):
                        if child.name.startswith(".") or child.name.lower() in SKIP_DIRS or linked(child):
                            continue
                        index.setdefault(_norm(child.name), []).append(child)
                self._publisher_cache[root] = (now, index)
            for title in titles:
                result.update(index.get(title, ()))
        return sorted(p for p in result if self.is_user_path(p) and not linked(p) and not linked(p.parent))


def linked(path: Path) -> bool:
    try:
        return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)
    except OSError:
        return True


def _dirs(path: Path) -> list[Path]:
    try:
        return sorted(p for p in path.iterdir() if p.is_dir())
    except OSError:
        return []


def _scan(folder: Path, role: str, origin: str, out: list[dict], seen: set, limit: int = MAX_FILES_PER_ROOT) -> None:
    count = 0
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".")
                         and "crash" not in d.lower() and not linked(Path(root) / d))
        for name in sorted(files):
            path = Path(root) / name
            suffix = path.suffix.lower()
            relevant = (suffix in CONFIG_SUFFIXES and (suffix in (".ini", ".cfg", ".toml") or NAME_HINT.search(name))) \
                or (suffix in OPAQUE_SUFFIXES and re.search(r"setting|config|option|graphic|prefs", name, re.I))
            if suffix in {".gz", ".vdf", ".vcfg", ".jsonc", ".yaml", ".yml"} and re.search(r"save|checkpoint|progress|profile|inventory", name, re.I):
                continue
            if not relevant or str(path).lower() in seen or linked(path):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            seen.add(str(path).lower())
            out.append({"path": str(path), "name": name, "size": stat.st_size, "modified": stat.st_mtime,
                        "role": role, "origin": origin,
                        "opaque": suffix in OPAQUE_SUFFIXES})
            count += 1
            if count >= limit:
                return


def find_config_files(name: str, install_dir: Path, engine: dict, locations: Locations) -> list[dict]:
    """Compatibilidad: los archivos que el detector acepta para un juego (sin caché ni registro)."""
    from types import SimpleNamespace

    from . import detector

    game = SimpleNamespace(id="sin-id", name=name, install_dir=Path(install_dir), launcher="", app_id=None)
    found = detector.Detector(None, locations).detect(game)["files"]
    return [{k: v for k, v in item.items() if k not in ("format", "entries", "error")} for item in found]


REGISTRY_TEXT_MAX = 65_536      # un valor de PlayerPrefs con un XML o JSON de ajustes cabe de sobra


def registry_entries(values) -> list[dict]:
    """Entradas de PlayerPrefs de Unity a partir de (nombre, valor, tipo), tipo «dword» o «binary».

    DWORD: número. Binario corto: texto. Binario con un XML o JSON dentro (muchos juegos guardan así
    todos sus ajustes en un solo valor, p. ej. Muck): se interpreta con el lector de ese formato y
    cada ajuste sale como una entrada propia, con la sección «registro · <valor>».
    """
    from . import formats

    entries = []
    for value_name, value, kind in values:
        clean = re.sub(r"_h\d+$", "", value_name)  # Unity añade un sufijo _h<hash>
        if kind == "dword":
            entries.append({"section": "registro", "key": clean, "value": str(value)})
            continue
        if kind != "binary" or len(value) > REGISTRY_TEXT_MAX:
            continue
        text = bytes(value).rstrip(b"\x00").decode("utf-8", "replace")
        stripped = text.lstrip("﻿ \r\n\t")
        kind_of_text = "xml" if stripped.startswith("<") else "json" if stripped[:1] in ("{", "[") else None
        if kind_of_text:
            try:
                parsed = formats.READERS[kind_of_text](stripped)
            except formats.Unreadable:
                parsed = []
            entries += [{**e, "section": f"registro · {clean}" + (f" · {e['section']}" if e["section"] else ""),
                         "key": e["key"], "value": e["value"]} for e in parsed]
        elif len(value) <= 256 and text.isprintable():
            entries.append({"section": "registro", "key": clean, "value": text})
    return entries[:formats.MAX_ENTRIES]


def _registry_values(key) -> list[dict]:
    """PlayerPrefs de Unity de una clave del registro (ver registry_entries)."""
    import winreg

    values = []
    position = 0
    while position < 500:
        try:
            value_name, value, kind = winreg.EnumValue(key, position)
        except OSError:
            break
        position += 1
        if kind == winreg.REG_DWORD:
            values.append((value_name, value, "dword"))
        elif kind == winreg.REG_BINARY:
            values.append((value_name, value, "binary"))
    return registry_entries(values)


def unity_registry(company_product: tuple[str, str] | None, name: str) -> dict | None:
    """Preferencias de Unity en el registro (HKCU\\Software\\<empresa>\\<producto>). Solo lectura.

    Con empresa y producto (de app.info) se abre esa clave exacta; si no, se busca el producto por nombre.
    """
    if sys.platform != "win32":
        return None
    import winreg

    if company_product and company_product[0] and company_product[1]:
        company, product = company_product
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"Software\\{company}\\{product}") as key:
                return {"key": f"HKCU\\Software\\{company}\\{product}", "entries": _registry_values(key)}
        except OSError:
            pass
    target = _norm(company_product[1] if company_product else name)
    if len(target) < 4:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software") as software:
            index = 0
            while True:
                try:
                    company = winreg.EnumKey(software, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(software, company) as company_key:
                        sub = 0
                        while True:
                            try:
                                product = winreg.EnumKey(company_key, sub)
                            except OSError:
                                break
                            sub += 1
                            if _norm(product) != target:
                                continue
                            with winreg.OpenKey(company_key, product) as key:
                                entries = _registry_values(key)
                            return {"key": f"HKCU\\Software\\{company}\\{product}", "entries": entries}
                except OSError:
                    continue
    except OSError:
        return None
    return None
