"""GOG Galaxy y los instaladores sueltos de GOG.

HKLM\\SOFTWARE\\WOW6432Node\\GOG.com\\Games\\<gameID> (también la vista de 64 bits): `gameName`, `path`,
`exe`, `launchCommand`, `launchParam`, `workingDir`… Lo escriben también los instaladores sin Galaxy.
Con Galaxy instalado, el juego se abre por él (`GalaxyClient.exe /command=runGame /gameId=<id>
/path="<carpeta>"`), que así cuenta el tiempo de juego; sin Galaxy, por su ejecutable.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..library import Game, safe_id
from ..registry import HKLM, both_views, text
from .common import existing_dir, relative_inside, split_arguments

GAMES = r"SOFTWARE\GOG.com\Games"
GALAXY = r"SOFTWARE\GOG.com\GalaxyClient\paths"


class GogScanner:
    launcher = "gog"

    def __init__(self, registry) -> None:
        self.registry = registry

    def galaxy_client(self) -> Path | None:
        """GalaxyClient.exe, si GOG Galaxy está instalado."""
        for view in (32, 64):
            folder = existing_dir(self.registry.value(HKLM, GALAXY, "client", view))
            if folder is not None and (folder / "GalaxyClient.exe").is_file():
                return folder / "GalaxyClient.exe"
        return None

    def where(self) -> tuple[bool, str | None]:
        client = self.galaxy_client()
        detected = client is not None or any(names for _, names in both_views(self.registry, HKLM, GAMES))
        return detected, str(client) if client else None

    @staticmethod
    def _info_file(install: Path, game_id: str) -> dict:
        """goggame-<id>.info de la carpeta del juego (JSON con el nombre y las tareas de lanzamiento)."""
        try:
            data = json.loads((install / f"goggame-{game_id}.info").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def games(self) -> list[Game]:
        found: dict[str, Game] = {}
        client = self.galaxy_client()
        for view, ids in both_views(self.registry, HKLM, GAMES):
            for game_id in ids:
                values = {k.lower(): v for k, v in self.registry.values(HKLM, f"{GAMES}\\{game_id}", view).items()}
                install = existing_dir(values.get("path"))
                if install is None or text(values.get("dependson")):      # un DLC cuelga del juego base
                    continue
                info = self._info_file(install, game_id)
                name = text(values.get("gamename")) or str(info.get("name") or "").strip()
                if not name:
                    continue
                exe = text(values.get("exe"))
                hint = relative_inside(exe, install) if exe else None
                if hint is None:                                          # respaldo: la tarea principal del .info
                    task = next((t for t in info.get("playTasks") or [] if isinstance(t, dict) and t.get("isPrimary")
                                 and t.get("path")), None)
                    hint = str(task["path"]) if task else None
                    exe = str(install / hint) if hint else ""
                if client is not None:
                    uri, args = str(client), ("/command=runGame", f"/gameId={game_id}", f"/path={install}")
                elif exe and Path(exe).is_file():
                    uri, args = exe, split_arguments(values.get("launchparam"))
                else:
                    uri, args = "", ()
                found.setdefault(game_id, Game(f"gog-{safe_id(game_id)}", name, self.launcher, str(game_id), install,
                                               uri, exe_hints=(hint,) if hint else (), launch_args=args))
        return list(found.values())

    def cover(self, app_id: str) -> Path | None:
        return None                # Galaxy guarda las portadas en su base de datos: no se leen
