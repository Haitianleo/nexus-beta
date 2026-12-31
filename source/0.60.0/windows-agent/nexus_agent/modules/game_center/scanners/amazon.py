"""Amazon Games.

La app guarda sus juegos instalados en una base SQLite:
%LOCALAPPDATA%\\Amazon Games\\Data\\Games\\Sql\\GameInstallInfo.sqlite, tabla `DbSet`, columnas `Id`,
`ProductTitle`, `InstallDirectory` e `Installed`. Se abre solo para leer; si la app la tiene
bloqueada, se lee una copia temporal. Se abre con `amazon-games://play/<Id>`.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

from ..library import Game, safe_id
from .common import LOG, existing_dir

QUERY = "SELECT Id, ProductTitle, InstallDirectory FROM DbSet WHERE Installed = 1"


class AmazonScanner:
    launcher = "amazon"

    def __init__(self, database: Path | None = None) -> None:
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        self.database = Path(database) if database else (local / "Amazon Games" / "Data" / "Games" / "Sql"
                                                         / "GameInstallInfo.sqlite")

    def where(self) -> tuple[bool, str | None]:
        return self.database.is_file(), str(self.database) if self.database.is_file() else None

    @staticmethod
    def _rows(database: Path) -> list[tuple]:
        connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            return list(connection.execute(QUERY))
        finally:
            connection.close()

    def _read(self) -> list[tuple]:
        try:
            return self._rows(self.database)
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
        # La app de Amazon la tiene abierta en exclusiva: se lee una copia que se borra al terminar.
        with tempfile.TemporaryDirectory(prefix="nexus-amazon-") as folder:
            copy = Path(folder) / self.database.name
            shutil.copyfile(self.database, copy)
            return self._rows(copy)

    def games(self) -> list[Game]:
        if not self.database.is_file():
            return []
        try:
            rows = self._read()
        except (sqlite3.Error, OSError) as exc:
            LOG.warning("[capa 1] Amazon Games: no se pudo leer %s: %s", self.database, exc)
            return []
        found: dict[str, Game] = {}
        for game_id, title, directory in rows:
            install = existing_dir(directory)
            if not game_id or not title or install is None:
                continue
            found.setdefault(str(game_id), Game(f"amazon-{safe_id(game_id)}", str(title), self.launcher, str(game_id),
                                                install, f"amazon-games://play/{game_id}"))
        return list(found.values())

    def cover(self, app_id: str) -> Path | None:
        return None
