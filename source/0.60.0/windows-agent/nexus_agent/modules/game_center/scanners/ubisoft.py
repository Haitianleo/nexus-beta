"""Ubisoft Connect.

HKLM\\SOFTWARE\\WOW6432Node\\Ubisoft\\Launcher\\Installs\\<id>, valor `InstallDir`. El nombre sale del
`DisplayName` de su entrada de desinstalación («Uplay Install <id>») si existe; si no, de la carpeta.
Se abre con `uplay://launch/<id>/0`.
"""

from __future__ import annotations

from pathlib import Path

from ..library import Game, safe_id
from ..registry import HKLM, both_views, text
from .common import existing_dir

INSTALLS = r"SOFTWARE\Ubisoft\Launcher\Installs"
LAUNCHER = r"SOFTWARE\Ubisoft\Launcher"
UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Uplay Install "


class UbisoftScanner:
    launcher = "ubisoft"

    def __init__(self, registry) -> None:
        self.registry = registry

    def where(self) -> tuple[bool, str | None]:
        for view in (32, 64):
            folder = existing_dir(self.registry.value(HKLM, LAUNCHER, "InstallDir", view))
            if folder is not None:
                return True, str(folder)
        return any(names for _, names in both_views(self.registry, HKLM, INSTALLS)), None

    def _name(self, game_id: str, install: Path) -> str:
        for view in (32, 64):
            name = text(self.registry.value(HKLM, UNINSTALL + game_id, "DisplayName", view))
            if name:
                return name
        return install.name

    def games(self) -> list[Game]:
        found: dict[str, Game] = {}
        for view, ids in both_views(self.registry, HKLM, INSTALLS):
            for game_id in ids:
                install = existing_dir(self.registry.value(HKLM, f"{INSTALLS}\\{game_id}", "InstallDir", view))
                if install is None:
                    continue
                found.setdefault(game_id, Game(f"ubisoft-{safe_id(game_id)}", self._name(game_id, install),
                                               self.launcher, str(game_id), install, f"uplay://launch/{game_id}/0"))
        return list(found.values())

    def cover(self, app_id: str) -> Path | None:
        return None
