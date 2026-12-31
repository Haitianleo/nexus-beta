"""Battle.net (Blizzard y Activision): World of Warcraft, Overwatch, Diablo, Call of Duty…

- %ProgramData%\\Battle.net\\Agent\\product.db: lista de productos instalados en formato protobuf. Cada
  producto (campo 1) lleva su identificador (1), su código (2) y sus ajustes (3), con la carpeta de
  instalación en el campo 1 de los ajustes. Se lee con un decodificador protobuf mínimo (sin esquema).
- Se abre por el protocolo del cliente: `battlenet://<código>`.

Sin verificar con un Battle.net real (no hay ninguno en el PC de desarrollo): ver docs/CHECKLIST.md.
"""

from __future__ import annotations

import os
from pathlib import Path

from ..library import Game, safe_id
from .common import LOG, existing_dir

# Lo que no son juegos: el propio cliente y sus piezas.
NOT_GAMES = {"agent", "battle.net", "bna", "bts", "battle_net"}
NAMES = {"wow": "World of Warcraft", "wow_classic": "World of Warcraft Classic", "wow_classic_era": "World of Warcraft Classic",
         "prometheus": "Overwatch 2", "pro": "Overwatch 2", "fenris": "Diablo IV", "fen": "Diablo IV",
         "osi": "Diablo II: Resurrected", "diablo3": "Diablo III", "d3": "Diablo III", "hs_beta": "Hearthstone",
         "hsb": "Hearthstone", "s2": "StarCraft II", "s1": "StarCraft: Remastered", "w3": "Warcraft III: Reforged",
         "heroes": "Heroes of the Storm", "hero": "Heroes of the Storm"}


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    value, shift = 0, 0
    while pos < len(data):
        b = data[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if not b & 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            break
    raise ValueError("varint dañado")


def fields(data: bytes) -> list[tuple[int, int, object]]:
    """[(número de campo, tipo, valor)] de un mensaje protobuf. Los mensajes anidados quedan como bytes."""
    out, pos = [], 0
    while pos < len(data):
        key, pos = _varint(data, pos)
        number, kind = key >> 3, key & 7
        if kind == 0:
            value, pos = _varint(data, pos)
        elif kind == 1:
            value, pos = data[pos:pos + 8], pos + 8
        elif kind == 2:
            length, pos = _varint(data, pos)
            value, pos = data[pos:pos + length], pos + length
        elif kind == 5:
            value, pos = data[pos:pos + 4], pos + 4
        else:
            raise ValueError(f"tipo de campo {kind} no admitido")
        out.append((number, kind, value))
    return out


def _text(value) -> str:
    try:
        return value.decode("utf-8") if isinstance(value, bytes) else ""
    except UnicodeDecodeError:
        return ""


def products(raw: bytes) -> list[dict]:
    """[{'uid', 'code', 'install'}] de product.db."""
    found = []
    for number, kind, value in fields(raw):
        if number != 1 or kind != 2:
            continue
        item = {"uid": "", "code": "", "install": ""}
        try:
            for n, k, v in fields(value):
                if n == 1 and k == 2:
                    item["uid"] = _text(v)
                elif n == 2 and k == 2:
                    item["code"] = _text(v)
                elif n == 3 and k == 2:
                    item["install"] = next((_text(sv) for sn, sk, sv in fields(v) if sn == 1 and sk == 2), "")
        except ValueError:
            continue
        found.append(item)
    return found


class BattleNetScanner:
    launcher = "battlenet"

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root else Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Battle.net"

    def where(self) -> tuple[bool, str | None]:
        db = self.root / "Agent" / "product.db"
        return db.is_file(), str(db) if db.is_file() else None

    def games(self) -> list[Game]:
        try:
            raw = (self.root / "Agent" / "product.db").read_bytes()
        except OSError:
            return []
        try:
            items = products(raw)
        except ValueError as exc:
            LOG.info("[capa 1] Battle.net: product.db no se pudo leer: %s", exc)
            return []
        found: list[Game] = []
        for item in items:
            uid, code = item["uid"].lower(), item["code"]
            if not uid or uid in NOT_GAMES or code.lower() in NOT_GAMES:
                continue
            install = existing_dir(item["install"])
            if install is None:
                continue
            name = NAMES.get(uid) or NAMES.get(code.lower()) or install.name
            found.append(Game(f"battlenet-{safe_id(uid)}", name, self.launcher, code or uid, install,
                              f"battlenet://{code or uid}"))
        return found

    def cover(self, app_id: str) -> Path | None:
        return None
