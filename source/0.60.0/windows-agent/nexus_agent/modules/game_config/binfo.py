"""Lectura de archivos binarios sin interpretarlos del todo: versión de un ejecutable, firmas de contenedores
y si unos datos parecen cifrados. Solo lectura. Viene del analizador de archivos de juegos (26-11-2026).
"""

from __future__ import annotations

import math
import re
import struct
from collections import Counter
from pathlib import Path

VERSION_KEYS = ("FileVersion", "ProductVersion", "ProductName", "CompanyName", "FileDescription")


def entropy(data: bytes) -> float:
    if not data:
        return 0.0
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in Counter(data).values())


def sample(path: Path, pieces: int = 4, piece: int = 16384) -> bytes:
    size = path.stat().st_size
    if size <= pieces * piece:
        return path.read_bytes()
    out = bytearray()
    with path.open("rb") as f:
        for i in range(pieces):
            f.seek(int((size - piece) * i / (pieces - 1)))
            out += f.read(piece)
    return bytes(out)


COMPRESSED_HEADS = (b"\x1f\x8b", b"\x28\xb5\x2f\xfd", b"\x04\x22\x4d\x18", b"\xfd7zXZ", b"PK\x03\x04")


def content_kind(data: bytes) -> str:
    """«texto», «binario legible», «comprimido» o «cifrado (probable)». La entropía sola no distingue
    comprimido de cifrado: lo que no tiene cabecera de compresión conocida se da como cifrado probable."""
    if not data:
        return "vacío"
    printable = sum(1 for b in data[:4096] if 32 <= b < 127 or b in (9, 10, 13))
    if printable / min(len(data), 4096) > 0.9 or data[:3] == b"\xef\xbb\xbf" or data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "texto"
    value = entropy(data)
    if value < 7.2:
        return "binario legible"
    if data.startswith(COMPRESSED_HEADS) or (data[:1] == b"\x78" and len(data) > 1 and (data[0] * 256 + data[1]) % 31 == 0):
        return "comprimido"
    return "cifrado (probable)"


def _find_block(f, marker: bytes, length: int, chunk: int = 32 << 20) -> bytes:
    f.seek(0)
    base, prev = 0, b""
    while True:
        block = f.read(chunk)
        if not block:
            return b""
        data = prev + block
        at = data.find(marker)
        if at >= 0:
            f.seek(base - len(prev) + at)
            return f.read(length)
        prev = data[-len(marker):]
        base += len(block)


# Leer un ejecutable grande cuesta (Phantom Blade Zero: 0,6 s). Se recuerda por archivo, tamaño y fecha: si el
# juego se actualiza, cambian y se vuelve a leer. Solo resultados pequeños; como mucho 256 entradas.
_CACHE: dict[tuple, object] = {}


def _stamp(path: Path) -> tuple | None:
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return (str(path).lower(), st.st_size, st.st_mtime_ns)


def _cached(kind: str, path: Path, extra, compute):
    stamp = _stamp(path)
    if stamp is None:
        return compute()
    key = (kind, stamp, extra)
    if key not in _CACHE:
        if len(_CACHE) >= 256:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = compute()
    value = _CACHE[key]
    return dict(value) if isinstance(value, dict) else list(value)


def pe_version(path: Path) -> dict:
    """Textos de versión del ejecutable (FileVersion, ProductName…). Vacío si no los tiene."""
    return _cached("pe", path, None, lambda: _pe_version(path))


def _pe_version(path: Path) -> dict:
    out: dict[str, str] = {}
    try:
        f = Path(path).open("rb")
    except OSError:
        return out
    with f:
        head = f.read(4096)
        if head[:2] != b"MZ" or len(head) < 64:
            return out
        pe, = struct.unpack_from("<I", head, 0x3C)
        if head[pe:pe + 4] != b"PE\x00\x00":
            return out
        count, = struct.unpack_from("<H", head, pe + 6)
        opt_size, = struct.unpack_from("<H", head, pe + 20)
        table = pe + 24 + opt_size
        marker = "VS_VERSION_INFO".encode("utf-16-le")
        block = b""
        for i in range(min(count, 96)):
            raw = head[table + 40 * i:table + 40 * i + 40]
            if raw[:5] == b".rsrc":
                _, _, rsize, rptr = struct.unpack_from("<IIII", raw, 8)
                f.seek(rptr)
                rsrc = f.read(min(rsize, 64 << 20))
                at = rsrc.find(marker)
                block = rsrc[at:at + 16384] if at >= 0 else b""
                break
        if not block:
            block = _find_block(f, marker, 16384)      # algunos protectores sacan los recursos de .rsrc
        for key in VERSION_KEYS:
            needle = key.encode("utf-16-le") + b"\x00\x00"
            at = block.find(needle)
            if at < 0 or at % 2:
                continue
            pos = at + len(needle)
            while pos < len(block) - 1 and block[pos:pos + 2] == b"\x00\x00":
                pos += 2
            end = block.find(b"\x00\x00", pos)
            while end != -1 and (end - pos) % 2:
                end = block.find(b"\x00\x00", end + 1)
            value = block[pos:end].decode("utf-16-le", "replace").strip()
            if value:
                out[key] = value[:120]
    return out


UE_RELEASE = (re.compile(rb"\+\+UE[45]\+Release-[0-9]+\.[0-9]+"),
              re.compile(rb"\+\x00\+\x00U\x00E\x00[45]\x00\+\x00R\x00e\x00l\x00e\x00a\x00s\x00e\x00-\x00[0-9]\x00\.\x00[0-9]\x00(?:[0-9]\x00)?"))
GODOT_VERSION = re.compile(rb"Godot Engine v[0-9]+\.[0-9]+(?:\.[0-9]+)?\.[a-z]+")


def scan(path: Path, patterns, limit: int = 1 << 30, chunk: int = 16 << 20) -> list[str]:
    """Primeras coincidencias de unas expresiones en un archivo grande (ASCII o UTF-16)."""
    key = (tuple(rx.pattern for rx in patterns), limit)
    return _cached("scan", path, key, lambda: _scan(path, patterns, limit, chunk))


def _scan(path: Path, patterns, limit: int, chunk: int) -> list[str]:
    found: list[str] = []
    try:
        f = Path(path).open("rb")
    except OSError:
        return found
    with f:
        prev, read = b"", 0
        while read < limit and len(found) < 5:
            block = f.read(chunk)
            if not block:
                break
            read += len(block)
            data = prev + block
            for rx in patterns:
                for m in rx.finditer(data):
                    text = m.group(0).decode("utf-16-le") if b"\x00" in m.group(0) else m.group(0).decode("latin-1")
                    if text not in found:
                        found.append(text)
            prev = data[-128:]
    return found


def utoc_header(path: Path) -> dict | None:
    """Versión y banderas de un .utoc de Unreal (IoStore)."""
    try:
        with Path(path).open("rb") as f:
            raw = f.read(144)
    except OSError:
        return None
    if raw[:16] != b"-==--==--==--==-" or len(raw) < 144:
        return None
    flags = raw[80]
    return {"version": raw[16], "compressed": bool(flags & 1), "encrypted": bool(flags & 2),
            "signed": bool(flags & 4), "indexed": bool(flags & 8)}
