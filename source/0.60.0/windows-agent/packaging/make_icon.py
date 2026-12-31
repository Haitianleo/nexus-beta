"""Genera el icono de NEXUS (nexus_desktop/nexus.ico) sin dependencias externas.

Dibuja un hexágono con la letra N en cian y azul eléctrico sobre negro, con
suavizado por supermuestreo, y lo guarda como .ico con tamaños 16, 32, 48 y 256.
Uso: python packaging/make_icon.py
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

BACKGROUND = (5, 7, 15)
CYAN = (0, 229, 255)
BLUE = (26, 115, 255)
SUPERSAMPLE = 4


def _mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _hexagon_distance(x: float, y: float) -> float:
    """Distancia normalizada al borde de un hexágono de vértice arriba (1 = borde)."""
    x, y = abs(x), abs(y)
    return max(x * math.cos(math.pi / 6) + y * math.sin(math.pi / 6), x) / math.cos(math.pi / 6)


def _segment_distance(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _sample(x: float, y: float) -> tuple[int, int, int, int]:
    """Color RGBA en el punto (x, y), con coordenadas en [-1, 1]."""
    gradient = _mix(CYAN, BLUE, (x + y + 2) / 4)
    hexagon = _hexagon_distance(x, y) / 0.94
    if hexagon > 1.0:
        return (0, 0, 0, 0)
    stroke = 0.105
    letter = min(
        _segment_distance(x, y, -0.34, 0.42, -0.34, -0.42),
        _segment_distance(x, y, -0.34, -0.42, 0.34, 0.42),
        _segment_distance(x, y, 0.34, 0.42, 0.34, -0.42),
    )
    if letter <= stroke or hexagon >= 0.86:
        return (*gradient, 255)
    return (*BACKGROUND, 255)


def render(size: int) -> list[list[tuple[int, int, int, int]]]:
    rows = []
    for py in range(size):
        row = []
        for px in range(size):
            total = [0, 0, 0, 0]
            for sy in range(SUPERSAMPLE):
                for sx in range(SUPERSAMPLE):
                    x = ((px + (sx + 0.5) / SUPERSAMPLE) / size) * 2 - 1
                    y = ((py + (sy + 0.5) / SUPERSAMPLE) / size) * 2 - 1
                    r, g, b, a = _sample(x, y)
                    total[0] += r * a
                    total[1] += g * a
                    total[2] += b * a
                    total[3] += a
            samples = SUPERSAMPLE * SUPERSAMPLE
            alpha = total[3] // samples
            if total[3]:
                row.append((total[0] // total[3], total[1] // total[3], total[2] // total[3], alpha))
            else:
                row.append((0, 0, 0, 0))
        rows.append(row)
    return rows


def png_bytes(pixels) -> bytes:
    size = len(pixels)
    raw = b"".join(b"\x00" + b"".join(bytes(p) for p in row) for row in pixels)

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def bmp_entry(pixels) -> bytes:
    """Imagen clásica de icono: BGRA de 32 bits, filas de abajo arriba, más máscara."""
    size = len(pixels)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    color = b"".join(bytes((b, g, r, a)) for row in reversed(pixels) for (r, g, b, a) in row)
    mask_row = b"\x00" * (((size + 31) // 32) * 4)
    return header + color + mask_row * size


def build_ico() -> bytes:
    images = [(16, bmp_entry(render(16))), (32, bmp_entry(render(32))),
              (48, bmp_entry(render(48))), (256, png_bytes(render(256)))]
    directory = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    body = b""
    for size, data in images:
        directory += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        body += data
    return directory + body


if __name__ == "__main__":
    target = Path(__file__).resolve().parent.parent / "nexus_desktop" / "nexus.ico"
    target.write_bytes(build_ico())
    print(f"{target} ({target.stat().st_size} bytes)")
