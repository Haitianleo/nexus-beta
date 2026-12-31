"""Lo que Steam guarda en este PC sobre cada juego (steam/appcache/appinfo.vdf, binario).

Se usa para lo que el propio juego declara en su ficha de Steam: si es para un jugador o multijugador
(categorías), su ejecutable oficial y dónde guarda sus archivos en la nube. Solo lectura; no se consulta
ningún servicio en línea. Formatos admitidos: v27, v28 y v29 (claves en una tabla al final desde la v29).
"""

from __future__ import annotations

import struct
import threading
from pathlib import Path

MAGICS = {0x07564427: 27, 0x07564428: 28, 0x07564429: 29}
# Categorías de la tienda de Steam que dicen algo del modo de juego.
SINGLE = {"2": "Un jugador"}
MULTI = {"1": "Multijugador", "9": "Cooperativo", "20": "MMO", "27": "Multijugador multiplataforma",
         "36": "JcJ en línea", "37": "JcJ a pantalla compartida", "38": "Cooperativo en línea",
         "47": "JcJ en LAN", "48": "Cooperativo en LAN", "49": "JcJ"}
COMPETITIVE = {"20", "27", "36", "47", "49", "37"}

_CACHE: dict[str, tuple[float, dict]] = {}
_LOCK = threading.Lock()


class _Reader:
    def __init__(self, raw: bytes, strings: list[str] | None) -> None:
        self.raw, self.strings = raw, strings

    def cstr(self, p: int) -> tuple[str, int]:
        e = self.raw.index(b"\0", p)
        return self.raw[p:e].decode("utf-8", "replace"), e + 1

    def kv(self, p: int, depth: int = 0) -> tuple[dict, int]:
        out: dict = {}
        raw = self.raw
        while True:
            t = raw[p]
            p += 1
            if t == 8:
                return out, p
            if self.strings is not None:
                (i,) = struct.unpack_from("<i", raw, p)
                key, p = self.strings[i], p + 4
            else:
                key, p = self.cstr(p)
            if t == 0:
                if depth > 32:
                    raise ValueError("anidación imposible")
                out[key], p = self.kv(p, depth + 1)
            elif t == 1:
                out[key], p = self.cstr(p)
            elif t == 2:
                out[key], p = struct.unpack_from("<i", raw, p)[0], p + 4
            elif t == 7:
                out[key], p = struct.unpack_from("<Q", raw, p)[0], p + 8
            else:
                raise ValueError(f"tipo {t} desconocido")


def parse(raw: bytes, wanted: set[str] | None = None) -> dict[str, dict]:
    """{appid: appinfo} de los juegos pedidos (o de todos)."""
    magic, _universe = struct.unpack_from("<II", raw, 0)
    version = MAGICS.get(magic)
    if version is None:
        raise ValueError("appinfo.vdf con un formato que NEXUS no conoce")
    pos, strings = 8, None
    if version >= 29:
        (table,) = struct.unpack_from("<q", raw, pos)
        pos += 8
        (count,) = struct.unpack_from("<I", raw, table)
        p, strings = table + 4, []
        for _ in range(count):
            e = raw.index(b"\0", p)
            strings.append(raw[p:e].decode("utf-8", "replace"))
            p = e + 1
    reader = _Reader(raw, strings)
    head = 4 + 4 + 8 + 20 + 4 + (20 if version >= 28 else 0)
    out: dict[str, dict] = {}
    while pos + 8 <= len(raw):
        appid, size = struct.unpack_from("<II", raw, pos)
        if appid == 0:
            break
        body = pos + 8
        if wanted is None or str(appid) in wanted:
            try:
                data, _ = reader.kv(body + head)
                out[str(appid)] = data.get("appinfo", data)
            except (ValueError, IndexError, struct.error):
                pass
        pos = body + size
    return out


def load(steam_dir: Path | None, appid: str) -> dict | None:
    """Ficha de un juego (con caché mientras el archivo no cambie)."""
    if not steam_dir:
        return None
    path = Path(steam_dir) / "appcache" / "appinfo.vdf"
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return None
    with _LOCK:
        cached = _CACHE.get(str(path))
        if cached is None or cached[0] != stamp:
            try:
                cached = (stamp, parse(path.read_bytes()))
            except (OSError, ValueError, struct.error):
                cached = (stamp, {})
            _CACHE[str(path)] = cached
    return cached[1].get(str(appid))


def play_modes(info: dict | None) -> dict:
    """Modo de juego según la ficha de Steam: {'known', 'single', 'multiplayer', 'competitive', 'labels'}."""
    if not info:
        return {"known": False, "single": None, "multiplayer": None, "competitive": None, "labels": []}
    cats = (info.get("common") or {}).get("category") or {}
    ids = {k.removeprefix("category_") for k, v in cats.items() if str(v) == "1"}
    labels = [SINGLE[i] for i in ids if i in SINGLE] + [MULTI[i] for i in sorted(ids, key=int) if i in MULTI]
    return {"known": bool(ids), "single": "2" in ids, "multiplayer": bool(ids & set(MULTI)),
            "competitive": bool(ids & COMPETITIVE), "labels": labels}
