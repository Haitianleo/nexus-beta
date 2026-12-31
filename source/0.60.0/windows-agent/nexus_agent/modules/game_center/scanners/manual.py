"""Juegos añadidos a mano: la red de seguridad para lo que ningún escáner conoce (Battle.net,
emuladores, juegos sueltos…).

Se guardan en <datos>/library/manual.json. Cada juego es un .exe que existe en este PC; se abre
ese ejecutable desde su carpeta. Añadir un juego es, en la práctica, poder abrir un programa:
por eso las rutas de la API que lo hacen exigen el permiso `admin` (solo desde el propio PC).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path

from ..library import Game, is_inside

MAX_GAMES = 200
MAX_NAME = 120


class ManualError(ValueError):
    """El juego no se puede añadir o quitar (con el motivo, para la persona)."""


def manual_id(exe: Path) -> str:
    """manual-<12 primeros caracteres del SHA-1 de la ruta normalizada>."""
    normalized = os.path.normcase(os.path.normpath(str(exe)))
    return "manual-" + hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:12]


class ManualScanner:
    launcher = "manual"

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def where(self) -> tuple[bool, str | None]:
        return self.path.is_file(), str(self.path) if self.path.is_file() else None

    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []

    def _save(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _game(row: dict) -> Game | None:
        exe = Path(str(row.get("exe") or ""))
        install = Path(str(row.get("install_dir") or exe.parent))
        try:
            usable = exe.is_absolute() and exe.suffix.lower() == ".exe" and exe.is_file() and install.is_dir()
        except OSError:
            usable = False
        if not usable or not row.get("name"):
            return None                           # el ejecutable ya no está: el juego no sale, pero no se borra
        hint = str(exe)[len(str(install)):].lstrip("\\/") if is_inside(exe, install) else exe.name
        return Game(manual_id(exe), str(row["name"]), "manual", manual_id(exe)[len("manual-"):], install, str(exe),
                    exe_hints=(hint,))

    def games(self) -> list[Game]:
        return [game for game in (self._game(row) for row in self._load()) if game is not None]

    def add(self, name: str, exe: str, install_dir: str | None = None) -> Game:
        """Añade un juego. El ejecutable tiene que existir; la carpeta, si se da, tiene que contenerlo."""
        name = " ".join(str(name or "").split())[:MAX_NAME]
        if not name:
            raise ManualError("Escribe el nombre del juego.")
        path = Path(os.path.normpath(str(exe or "").strip().strip('"')))
        if not path.is_absolute() or path.suffix.lower() != ".exe" or not path.is_file():
            raise ManualError("Ese archivo no existe o no es un ejecutable (.exe).")
        install = Path(os.path.normpath(str(install_dir).strip().strip('"'))) if install_dir else path.parent
        if not install.is_dir() or not is_inside(path, install):
            raise ManualError("La carpeta del juego tiene que existir y contener su ejecutable.")
        with self._lock:
            rows = [row for row in self._load() if manual_id(Path(str(row.get("exe") or ""))) != manual_id(path)]
            if len(rows) >= MAX_GAMES:
                raise ManualError("Hay demasiados juegos añadidos a mano: quita alguno antes.")
            rows.append({"name": name, "exe": str(path), "install_dir": str(install)})
            self._save(rows)
        game = self._game(rows[-1])
        assert game is not None
        return game

    def remove(self, game_id: str) -> bool:
        with self._lock:
            rows = self._load()
            kept = [row for row in rows if manual_id(Path(str(row.get("exe") or ""))) != game_id]
            if len(kept) == len(rows):
                return False
            self._save(kept)
        return True

    def cover(self, app_id: str) -> Path | None:
        return None
