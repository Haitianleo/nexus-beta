"""Configuración interna de un juego de Unreal: se LEE de dentro de sus paquetes .pak.

Solo lectura. Nunca se escribe en un paquete. Si el índice del paquete está cifrado, el juego
queda como «cifrado»: NEXUS no busca claves ni descifra nada. Los bloques comprimidos con
Oodle se descomprimen con nexus-ooz (programa aparte, GPL v3, incluido con NEXUS).
"""

from __future__ import annotations

import os
import re
import struct
import subprocess
import sys
from pathlib import Path

MAGIC = 0x5A6F12E1
MAX_FILE = 4 << 20            # ningún .ini de configuración pasa de 4 MB
MAX_INDEX = 64 << 20
EXE_NAME = "nexus-ooz.exe"
# Los archivos que explican los gráficos del juego (lo demás del paquete no se toca ni se lee).
WANTED = re.compile(r"(^|/)(Default(Scalability|Engine|DeviceProfiles|GameUserSettings|Game)|"
                    r"Windows(Engine|DeviceProfiles|Game|GameUserSettings)|BaseScalability)\.ini$", re.I)

READ, ENCRYPTED, NO_PAKS, UNSUPPORTED = "LEIDO", "CIFRADO", "SIN_PAQUETES", "NO_SOPORTADO"


class PakError(Exception):
    pass


def find_ooz(data_dir: Path | None = None) -> Path | None:
    candidates = []
    override = os.environ.get("NEXUS_OOZ_DIR")
    if override:
        candidates.append(Path(override))
    if getattr(sys, "frozen", False):          # instalado: <NEXUS>\agent\nexus-agent.exe
        candidates.append(Path(sys.executable).resolve().parent.parent / "tools" / "ooz")
    if data_dir:
        candidates.append(Path(data_dir) / "tools" / "ooz")
    for directory in candidates:
        if (directory / EXE_NAME).is_file():
            return directory / EXE_NAME
    return None


def ooz_decoder(exe: Path):
    """Descompresor de bloques Oodle con el programa aparte. Devuelve una función (bloques) -> bytes."""
    def decode(blocks: list[tuple[bytes, int]]) -> bytes:
        request = b"".join(struct.pack("<II", len(data), usize) + data for data, usize in blocks)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run([str(exe)], input=request, capture_output=True, timeout=60, creationflags=flags).stdout
        result, pos = b"", 0
        for _, usize in blocks:
            if len(out) < pos + 4 or struct.unpack_from("<i", out, pos)[0] != usize:
                raise PakError("un bloque no se pudo descomprimir")
            result += out[pos + 4:pos + 4 + usize]
            pos += 4 + usize
        return result
    return decode


class _Reader:
    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.d, self.p = data, pos

    def u(self, fmt: str):
        try:
            values = struct.unpack_from("<" + fmt, self.d, self.p)
        except struct.error as exc:
            raise PakError("índice del paquete dañado") from exc
        self.p += struct.calcsize("<" + fmt)
        return values[0] if len(values) == 1 else values

    def text(self) -> str:
        n = self.u("i")
        if not -4096 <= n <= 4096:
            raise PakError("índice del paquete dañado")
        if n < 0:
            raw, self.p = self.d[self.p:self.p - 2 * n], self.p - 2 * n
            return raw.decode("utf-16-le", "replace").rstrip("\x00")
        raw, self.p = self.d[self.p:self.p + n], self.p + n
        return raw.decode("utf-8", "replace").rstrip("\x00")


def footer(path: Path) -> dict | None:
    """Pie del paquete: versión, dónde está el índice y si está cifrado. None si no es un .pak de Unreal."""
    size = path.stat().st_size
    with path.open("rb") as f:
        f.seek(max(0, size - 400))
        tail = f.read()
    pos = tail.rfind(struct.pack("<I", MAGIC))
    if pos < 1 or len(tail) < pos + 44:
        return None
    version, offset, index_size = struct.unpack_from("<IQQ", tail, pos + 4)
    names = [chunk.split(b"\x00")[0].decode("ascii", "replace")
             for chunk in (tail[pos + 44 + i * 32: pos + 44 + (i + 1) * 32] for i in range(5))]
    return {"version": version, "index_offset": offset, "index_size": index_size,
            "index_encrypted": bool(tail[pos - 1]), "compression": names}


def _entry(encoded: bytes, at: int) -> dict:
    r = _Reader(encoded, at)
    flags = r.u("I")
    method, blocks, encrypted = (flags >> 23) & 0x3F, (flags >> 6) & 0xFFFF, bool(flags & (1 << 22))
    block_size = r.u("I") if (flags & 0x3F) == 0x3F else (flags & 0x3F) << 11
    offset = r.u("I") if flags & (1 << 31) else r.u("Q")
    usize = r.u("I") if flags & (1 << 30) else r.u("Q")
    csize = usize
    if method:
        csize = r.u("I") if flags & (1 << 29) else r.u("Q")
    sizes = [csize] if blocks == 1 and not encrypted else [r.u("I") for _ in range(blocks)]
    return {"method": method, "blocks": blocks, "encrypted": encrypted, "offset": offset, "usize": usize,
            "block_size": block_size, "sizes": sizes}


def list_files(path: Path, foot: dict) -> tuple[bytes, dict[str, int]]:
    """Índice de un .pak v10+ sin cifrar: nombre de cada archivo y dónde está su entrada."""
    if foot["version"] < 10:
        raise PakError(f"versión de paquete {foot['version']} todavía no soportada")
    if foot["index_size"] > MAX_INDEX:
        raise PakError("índice demasiado grande")
    with path.open("rb") as f:
        f.seek(foot["index_offset"])
        r = _Reader(f.read(foot["index_size"]))
        r.text()                                  # punto de montaje
        r.u("i")
        r.u("Q")
        if r.u("i"):
            r.u("qq")
            r.p += 20
        if not r.u("i"):
            raise PakError("el paquete no trae índice de carpetas")
        full_offset, full_size = r.u("qq")
        r.p += 20
        encoded_size = r.u("i")
        encoded = r.d[r.p:r.p + encoded_size]
        if full_size > MAX_INDEX:
            raise PakError("índice demasiado grande")
        f.seek(full_offset)
        d = _Reader(f.read(full_size))
    files: dict[str, int] = {}
    for _ in range(d.u("i")):
        folder = d.text()
        for _ in range(d.u("i")):
            name = d.text()
            files[(folder + name).lstrip("/")] = d.u("i")
    return encoded, files


def read_entry(path: Path, foot: dict, encoded: bytes, at: int, decode=None) -> bytes:
    e = _entry(encoded, at)
    if e["encrypted"]:
        raise PakError("archivo cifrado")
    if e["usize"] > MAX_FILE:
        raise PakError("archivo demasiado grande")
    header = 48 + ((4 + e["blocks"] * 16) if e["method"] else 0) + 5
    with path.open("rb") as f:
        f.seek(e["offset"] + header)
        if e["method"] == 0:
            return f.read(e["usize"])
        name = foot["compression"][e["method"] - 1] if e["method"] <= 5 else ""
        if name != "Oodle":
            raise PakError(f"compresor {name or 'desconocido'} no soportado")
        if decode is None:
            raise PakError("falta el descompresor nexus-ooz")
        blocks, left = [], e["usize"]
        for csize in e["sizes"]:
            usize = min(e["block_size"] or left, left)
            left -= usize
            blocks.append((f.read(csize), usize))
    return decode(blocks)


def read_configs(install_dir: Path, decode=None) -> dict:
    """Lee los .ini de configuración gráfica de dentro de los paquetes del juego. No modifica nada."""
    paks = sorted((p for p in Path(install_dir).rglob("*.pak")
                   if "paks" in [part.lower() for part in p.parts] and "crashreportclient" not in str(p).lower()),
                  key=lambda p: -p.stat().st_size)
    result = {"status": NO_PAKS, "paks": 0, "encrypted": 0, "files": {}, "problems": [],
              "iostore": any(Path(install_dir).rglob("*.utoc"))}
    for pak in paks:
        try:
            foot = footer(pak)
        except OSError:
            continue
        if foot is None:
            continue
        result["paks"] += 1
        if foot["index_encrypted"]:
            result["encrypted"] += 1
            continue
        try:
            encoded, files = list_files(pak, foot)
        except (PakError, OSError) as exc:
            result["problems"].append(f"{pak.name}: {exc}")
            continue
        for name, at in files.items():
            if not WANTED.search(name) or "/Plugins/" in name or name in result["files"]:
                continue
            try:
                data = read_entry(pak, foot, encoded, at, decode)
                result["files"][name] = data.decode("utf-8-sig", "replace")
            except (PakError, OSError, subprocess.SubprocessError) as exc:
                result["problems"].append(f"{name}: {exc}")
    if result["files"]:
        result["status"] = READ
    elif result["paks"] and result["encrypted"] == result["paks"]:
        result["status"] = ENCRYPTED
    elif result["paks"]:
        result["status"] = ENCRYPTED if result["encrypted"] else UNSUPPORTED
    return result


# ---- qué hace cada nivel de calidad

GROUPS = {"ShadowQuality": "Sombras", "TextureQuality": "Calidad de texturas", "EffectsQuality": "Efectos",
          "ReflectionQuality": "Reflejos", "GlobalIlluminationQuality": "Iluminación global",
          "ViewDistanceQuality": "Distancia de dibujado", "PostProcessQuality": "Posprocesado",
          "FoliageQuality": "Vegetación", "ShadingQuality": "Sombreado", "AntiAliasingQuality": "Antialiasing",
          "FogQuality": "Niebla", "ResolutionQuality": "Escala de resolución", "LandscapeQuality": "Terreno"}
LEVELS = {"0": "Bajo", "1": "Medio", "2": "Alto", "3": "Épico", "4": "Cine", "Cine": "Cine"}
KEY_CVARS = ("r.raytracing", "r.lumen.hardwareraytracing", "r.antialiasingmethod", "r.dynamicglobalilluminationmethod",
             "r.reflectionmethod", "r.shadow.virtual.enable", "r.nanite", "r.generatemeshdistancefields",
             "r.fidelityfx.fsr.enabled", "r.defaultfeature.antialiasing", "r.streaming.poolsize", "r.vsync")


def _sections(text: str) -> dict[str, dict[str, str | None]]:
    """Secciones del .ini. Un valor None significa «quitar lo heredado»."""
    sections: dict[str, dict[str, str | None]] = {}
    current = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1], {})
        elif current is not None and "=" in line and not line.startswith(";"):
            key, value = line.split("=", 1)
            key = key.strip()
            if key.startswith("-"):               # «-clave» quita un valor heredado del motor
                current[key[1:].lower()] = None
                continue
            current[key.lstrip("+.!").lower()] = value.strip()
    return sections


def scalability(files: dict[str, str]) -> list[dict]:
    """Por cada grupo de calidad, qué variables del motor cambia cada nivel EN ESTE JUEGO."""
    base = next((t for n, t in files.items() if n.lower().endswith("basescalability.ini")), "")
    own = next((t for n, t in files.items() if n.lower().endswith("defaultscalability.ini")), "")
    merged: dict[str, dict[str, str]] = {}
    own_sections = _sections(own)
    for source in (_sections(base), own_sections):
        for name, values in source.items():
            target = merged.setdefault(name, {})
            for key, value in values.items():
                if value is None:
                    target.pop(key, None)
                else:
                    target[key] = value
    groups = []
    for group, label in GROUPS.items():
        levels = []
        for level in ("0", "1", "2", "3", "Cine"):
            values = merged.get(f"{group}@{level}")
            if values is None:
                continue
            levels.append({"level": level, "name": LEVELS[level], "cvars": values,
                           "customized": f"{group}@{level}" in own_sections})
        if levels:
            groups.append({"group": group, "name": label, "key": "sg." + group, "levels": levels,
                           "customized": any(l["customized"] for l in levels)})
    return groups


def engine_defaults(files: dict[str, str]) -> dict[str, str]:
    """Valores de fábrica del juego para las variables que más pesan en el rendimiento."""
    found: dict[str, str] = {}
    for name in sorted(files, key=lambda n: ("windows" in n.lower(), n)):      # lo de Windows manda sobre lo general
        if not re.search(r"(DefaultEngine|WindowsEngine)\.ini$", name, re.I):
            continue
        for values in _sections(files[name]).values():
            for key, value in values.items():
                if key in KEY_CVARS and value is not None:
                    found[key] = value
    return found
