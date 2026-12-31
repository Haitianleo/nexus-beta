"""Riot Client (VALORANT, League of Legends…).

- %ProgramData%\\Riot Games\\RiotClientInstalls.json: `rc_default` es la ruta de RiotClientServices.exe.
- %ProgramData%\\Riot Games\\Metadata\\<producto>.<patchline>\\<producto>.<patchline>.product_settings.yaml:
  `product_install_full_path` y `product_install_root`, claves de primer nivel (una expresión regular
  por línea basta: no hace falta una biblioteca YAML).
- Se abre con `RiotClientServices.exe --launch-product=<producto> --launch-patchline=<patchline>`.

VALORANT y League of Legends usan Riot Vanguard, un controlador del sistema que no se ve en la
carpeta del juego: se anota como antitrampas conocido, y con eso NEXUS solo toca controlador y Windows.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..library import Game, safe_id
from .common import LOG, existing_dir

VANGUARD = "Riot Vanguard"
VANGUARD_PRODUCTS = {"valorant", "league_of_legends"}
NAMES = {"valorant": "VALORANT", "league_of_legends": "League of Legends"}
_FOLDER = re.compile(r"^([a-z0-9_]+)\.([a-z0-9_]+)$", re.I)


def setting(text: str, key: str) -> str:
    """Valor de una clave de primer nivel de un YAML sencillo («» si no está)."""
    match = re.search(rf"^{re.escape(key)}:[ \t]*(.*?)[ \t]*$", text, re.M)
    return match.group(1).strip().strip("\"'") if match else ""


class RiotScanner:
    launcher = "riot"

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root else Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Riot Games"

    def client(self) -> Path | None:
        """RiotClientServices.exe, según RiotClientInstalls.json."""
        try:
            data = json.loads((self.root / "RiotClientInstalls.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        for key in ("rc_default", "rc_live"):
            path = Path(str(data.get(key) or "")) if isinstance(data, dict) else Path("")
            if path.name and path.is_file():
                return path
        return None

    def where(self) -> tuple[bool, str | None]:
        client = self.client()
        return client is not None or (self.root / "Metadata").is_dir(), str(client) if client else None

    def games(self) -> list[Game]:
        metadata = self.root / "Metadata"
        try:
            folders = sorted(p for p in metadata.iterdir() if p.is_dir())
        except OSError:
            return []
        client = self.client()
        found: list[Game] = []
        for folder in folders:
            match = _FOLDER.match(folder.name)
            if not match or match.group(1).lower() == "riot_client":
                continue
            product, patchline = match.group(1), match.group(2)
            try:
                text = (folder / f"{folder.name}.product_settings.yaml").read_text(encoding="utf-8-sig", errors="replace")
            except OSError as exc:
                LOG.info("[capa 1] Riot: %s sin ajustes de producto: %s", folder.name, exc)
                continue
            install = existing_dir(setting(text, "product_install_full_path")) \
                or existing_dir(setting(text, "product_install_root"))
            if install is None:
                continue
            shortcut = re.sub(r"\.lnk$", "", setting(text, "shortcut_name"), flags=re.I)
            name = NAMES.get(product.lower()) or shortcut or product.replace("_", " ").title()
            found.append(Game(
                f"riot-{safe_id(folder.name)}", name, self.launcher, folder.name, install,
                str(client) if client else "",
                anticheat_hint=VANGUARD if product.lower() in VANGUARD_PRODUCTS else None,
                launch_args=(f"--launch-product={product}", f"--launch-patchline={patchline}") if client else ()))
        return found

    def cover(self, app_id: str) -> Path | None:
        return None
