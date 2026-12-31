"""EA app.

El archivo de estado de la EA app (C:\\ProgramData\\EA Desktop\\…\\IS) va cifrado con una clave sacada
del hardware: NEXUS no lo abre ni lo descifra. Cada juego de EA trae en su carpeta
`__Installer\\installerdata.xml`, que no está protegido: de ahí salen el `contentID` (para abrirlo)
y el título. Las carpetas se encuentran por las entradas de desinstalación de Windows cuyo editor
es Electronic Arts y, de respaldo, en `%ProgramFiles%\\EA Games`.
Se abre con `origin2://game/launch?offerIds=<contentID>`, que atiende la EA app.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from ..library import Game, safe_id
from ..registry import HKLM, both_views, text
from .common import existing_dir, find_all, read_xml

UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
PUBLISHER = "electronic arts"
_REGISTRY_PREFIX = re.compile(r"^\[[^\]]*\]")          # «[HKEY_LOCAL_MACHINE\…\Install Dir]Juego.exe»
LOCALES = ("es_ES", "es_MX", "en_US", "en_GB")


def read_installer_data(install: Path) -> dict | None:
    """{content_ids, title, exe} de <juego>\\__Installer\\installerdata.xml, o None si no lo hay."""
    root = read_xml(install / "__Installer" / "installerdata.xml")
    if root is None:
        return None
    ids = [(node.text or "").strip() for node in find_all(root, "contentID")]
    titles = {str(node.attrib.get("locale") or ""): (node.text or "").strip() for node in find_all(root, "gameTitle")}
    for info in find_all(root, "localeInfo"):          # formato antiguo: <localeInfo locale="…"><title>…
        title = next(((node.text or "").strip() for node in find_all(info, "title")), "")
        titles.setdefault(str(info.attrib.get("locale") or ""), title)
    title = next((titles[key] for key in LOCALES if titles.get(key)), "") or next((t for t in titles.values() if t), "")
    exe = ""
    for launcher in find_all(root, "launcher"):
        path = next(((node.text or "").strip() for node in find_all(launcher, "filePath")), "")
        if path.lower().endswith(".exe"):
            exe = _REGISTRY_PREFIX.sub("", path).lstrip("\\/")
            break
    return {"content_ids": [i for i in ids if i], "title": title, "exe": exe}


class EaScanner:
    launcher = "ea"

    def __init__(self, registry, folders: list[Path] | None = None, app_data: Path | None = None) -> None:
        self.registry = registry
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        self.folders = [Path(f) for f in folders] if folders is not None else [Path(program_files) / "EA Games"]
        # Carpeta de datos de la EA app. Solo se mira si existe: su contenido (cifrado) no se abre.
        self.app_data = Path(app_data) if app_data else Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "EA Desktop"

    def where(self) -> tuple[bool, str | None]:
        existing = next((f for f in [*self.folders, self.app_data] if f.is_dir()), None)
        return existing is not None, str(existing) if existing else None

    def _candidates(self) -> list[tuple[Path, str]]:
        """[(carpeta, nombre de la entrada de desinstalación)] de lo que puede ser un juego de EA."""
        found: dict[str, tuple[Path, str]] = {}
        for view, names in both_views(self.registry, HKLM, UNINSTALL):
            for name in names:
                values = {k.lower(): v for k, v in self.registry.values(HKLM, f"{UNINSTALL}\\{name}", view).items()}
                if PUBLISHER not in text(values.get("publisher")).lower():
                    continue
                install = existing_dir(values.get("installlocation"))
                if install is not None:
                    found.setdefault(str(install).lower(), (install, text(values.get("displayname"))))
        for folder in self.folders:
            try:
                children = sorted(p for p in folder.iterdir() if p.is_dir())
            except OSError:
                continue
            for child in children:
                found.setdefault(str(child).lower(), (child, ""))
        return list(found.values())

    def games(self) -> list[Game]:
        found: dict[str, Game] = {}
        for install, display in self._candidates():
            data = read_installer_data(install)          # sin ese archivo no es un juego de la EA app
            if data is None or not data["content_ids"]:
                continue
            content_id = data["content_ids"][0]
            name = data["title"] or display or install.name
            hint = data["exe"] if data["exe"] and (install / data["exe"]).is_file() else ""
            found.setdefault(content_id, Game(
                f"ea-{safe_id(content_id)}", name, self.launcher, content_id, install,
                f"origin2://game/launch?offerIds={content_id}", exe_hints=(hint,) if hint else ()))
        return list(found.values())

    def cover(self, app_id: str) -> Path | None:
        return None
