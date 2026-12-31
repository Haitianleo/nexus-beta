"""Juegos que no son de Steam añadidos a Steam («Añadir un juego que no es de Steam»).

<Steam>\\userdata\\<id>\\config\\shortcuts.vdf es KeyValues BINARIO de Valve: cada dato empieza por un
byte de tipo (0x00 bloque, 0x01 texto terminado en 0, 0x02 entero de 32 bits little-endian) y un
nombre terminado en 0; 0x08 cierra el bloque. La raíz es `shortcuts` y cada entrada lleva `appid`,
`AppName` (en archivos antiguos `appname`), `Exe` (entre comillas), `StartDir` y `LaunchOptions`.

Se abren por Steam con `steam://rungameid/<(appid sin signo << 32) | 0x02000000>`; si la entrada
no trae `appid`, por su ejecutable desde su carpeta.
"""

from __future__ import annotations

from pathlib import Path

from ..library import Game, is_inside
from .common import LOG, split_arguments

MAX_BYTES = 5_000_000
MAX_DEPTH = 8
BLOCK, TEXT, INT32, END = 0x00, 0x01, 0x02, 0x08
# Ejecutables de otros lanzadores: añadidos a Steam son un acceso al lanzador, no un juego.
KNOWN_LAUNCHERS = {"epicgameslauncher.exe", "eadesktop.exe", "ealauncher.exe", "origin.exe", "ubisoftconnect.exe",
                   "upc.exe", "galaxyclient.exe", "battle.net.exe", "battle.net launcher.exe",
                   "riotclientservices.exe", "amazon games.exe", "steam.exe"}


def parse_binary_vdf(data: bytes) -> dict:
    """El KeyValues binario como diccionarios anidados. ValueError si no tiene esa forma."""
    if len(data) > MAX_BYTES:
        raise ValueError("archivo demasiado grande")
    position = 0

    def text() -> str:
        nonlocal position
        end = data.find(b"\x00", position)
        if end < 0:
            raise ValueError("texto sin terminar")
        value = data[position:end].decode("utf-8", "replace")
        position = end + 1
        return value

    def block(depth: int) -> dict:
        nonlocal position
        if depth > MAX_DEPTH:
            raise ValueError("demasiados niveles")
        out: dict = {}
        while position < len(data):
            kind = data[position]
            position += 1
            if kind == END:
                return out
            name = text()
            if kind == BLOCK:
                out[name] = block(depth + 1)
            elif kind == TEXT:
                out[name] = text()
            elif kind == INT32:
                if position + 4 > len(data):
                    raise ValueError("entero cortado")
                out[name] = int.from_bytes(data[position:position + 4], "little", signed=True)
                position += 4
            else:
                raise ValueError(f"tipo de dato desconocido: 0x{kind:02x}")
        return out

    return block(0)


def run_game_id(app_id: int) -> int:
    """El identificador con el que Steam abre un acceso: (appid sin signo << 32) | 0x02000000."""
    return ((int(app_id) & 0xFFFFFFFF) << 32) | 0x02000000


class SteamShortcutsScanner:
    launcher = "steamsc"

    def __init__(self, steam_path: Path | None) -> None:
        self.steam_path = Path(steam_path) if steam_path else None

    def _files(self) -> list[Path]:
        if not self.steam_path:
            return []
        try:
            return sorted((self.steam_path / "userdata").glob("*/config/shortcuts.vdf"))
        except OSError:
            return []

    def where(self) -> tuple[bool, str | None]:
        files = self._files()
        return bool(files), str(files[0]) if files else None

    def games(self) -> list[Game]:
        found: dict[str, Game] = {}
        for path in self._files():
            try:
                data = parse_binary_vdf(path.read_bytes())
            except (OSError, ValueError) as exc:           # un archivo ilegible no esconde los de otra cuenta
                LOG.warning("[capa 1] Steam: no se pudo leer %s: %s", path, exc)
                continue
            root = next((value for key, value in data.items() if key.lower() == "shortcuts"), None)
            for entry in (root or {}).values():
                game = self._game(entry) if isinstance(entry, dict) else None
                if game is not None:
                    found.setdefault(game.id, game)
        return list(found.values())

    def _game(self, entry: dict) -> Game | None:
        values = {str(key).lower(): value for key, value in entry.items()}
        name = str(values.get("appname") or "").strip()
        exe_text = str(values.get("exe") or "").strip().strip('"').strip()
        if not name or not exe_text.lower().endswith(".exe"):
            return None
        exe = Path(exe_text)
        if exe.name.lower() in KNOWN_LAUNCHERS or not exe.is_absolute() or not exe.is_file():
            return None
        start = Path(str(values.get("startdir") or "").strip().strip('"').strip() or exe.parent)
        # La carpeta del juego es StartDir si el ejecutable está dentro; si no, la del ejecutable.
        install = start if start.is_dir() and is_inside(exe, start) else exe.parent
        hint = str(exe)[len(str(install)):].lstrip("\\/")
        app_id = values.get("appid")
        if isinstance(app_id, int) and app_id != 0:
            unsigned = app_id & 0xFFFFFFFF
            return Game(f"steamsc-{unsigned}", name, self.launcher, str(unsigned), install,
                        f"steam://rungameid/{run_game_id(app_id)}", exe_hints=(hint,))
        # Sin appid (archivos antiguos): por su ejecutable, desde su carpeta y con sus opciones.
        import hashlib

        digest = hashlib.sha1(str(exe).lower().encode("utf-8")).hexdigest()[:12]
        return Game(f"steamsc-x{digest}", name, self.launcher, f"x{digest}", install, str(exe), exe_hints=(hint,),
                    launch_args=split_arguments(values.get("launchoptions")))

    def cover(self, app_id: str) -> Path | None:
        return None
