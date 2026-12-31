"""Bounded, single-stream gzip/zlib envelopes for structured settings."""
from __future__ import annotations

import re
import struct
import zlib

LIMIT = 2_000_000


def kind(data):
    if data.startswith(b"\x1f\x8b\x08"):
        return "gzip"
    if data[:2] in (b"\x78\x01", b"\x78\x5e", b"\x78\x9c", b"\x78\xda"):
        return "zlib"
    return None


def candidate(path):
    return (path.suffix.lower() in (".gz", ".bin", ".dat", ".settings", ".prefs", ".config",
                                    ".json", ".xml", ".cfg")
            and re.search(r"setting|graphic|config|video|display|pref|cvar|option|render", path.name, re.I)
            and not re.search(r"save|progress|checkpoint|profile|inventory|backup", path.name, re.I))


def unpack(data):
    wrapper = kind(data)
    if not wrapper or len(data) > LIMIT:
        raise ValueError
    try:
        d = zlib.decompressobj(31 if wrapper == "gzip" else 15)
        raw = d.decompress(data, LIMIT + 1)
    except zlib.error as exc:
        raise ValueError from exc
    if not d.eof or d.unused_data or d.unconsumed_tail or len(raw) > LIMIT:
        raise ValueError
    return raw


def header(data):
    if kind(data) == "zlib":
        return data[:2]
    if len(data) < 18 or data[3] & ~0x1f:
        raise ValueError
    flags, pos = data[3], 10
    if flags & 4:
        pos += 2 + int.from_bytes(data[pos:pos + 2], "little")
    for flag in (8, 16):
        if flags & flag:
            pos = data.index(b"\0", pos) + 1
    if flags & 2:
        pos += 2
    if pos >= len(data) - 8:
        raise ValueError
    return data[:pos]


def repack(data, raw):
    prefix = header(data)
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    body = c.compress(raw) + c.flush()
    if kind(data) == "gzip":
        result = prefix + body + struct.pack("<II", zlib.crc32(raw), len(raw))
    else:
        result = prefix + body + struct.pack(">I", zlib.adler32(raw))
    if unpack(result) != raw:
        raise ValueError
    return result
