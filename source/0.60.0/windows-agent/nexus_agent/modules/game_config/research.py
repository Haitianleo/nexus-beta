"""Investigación profunda de un juego. Solo lee los archivos del juego.

Va más despacio y más lejos que el análisis normal:

- INVENTARIO completo: todos los archivos de todas las carpetas relacionadas con
  el juego, no solo los que suenan a «ajustes». Cada uno queda clasificado como
  ANALIZADO (se entiende su contenido), OPACO (binario que aún no se entiende) o
  IGNORADO (registros, cachés…, con el motivo).
- APRENDER UNA OPCIÓN: NEXUS hace una foto de todo, la persona cambia UNA opción
  en el menú del juego y lo cierra, y NEXUS compara. Lo que cambió es el
  parámetro de esa opción. Sirve también para archivos opacos: ahí se guarda
  qué bytes cambiaron.
- CUADERNO: todo lo descubierto se guarda por juego y la investigación continúa
  en la siguiente sesión. No se declara completa mientras quede algo sin
  entender.

Nada de aquí escribe en el juego: es lectura y comparación.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
from datetime import datetime, timezone
from pathlib import Path

from . import formats, ue_save

MAX_FILE = 5_000_000          # por encima no es un archivo de ajustes
MAX_OPAQUE_KEEP = 262_144     # bytes de un archivo opaco que se guardan para comparar
MAX_FILES = 1500
IGNORED_DIRS = {"logs": "registros", "crashes": "informes de fallos", "crashreportclient": "informes de fallos",
                "webcache": "caché web", "cache": "caché", "shadercache": "caché de sombreadores",
                "pipelinecaches": "caché de sombreadores", "telemetry": "telemetría", "analytics": "telemetría",
                "screenshots": "capturas", "derivedatacache": "caché", "psohotfix": "caché de sombreadores",
                "krash": "informes de fallos", "pbzcrashes": "informes de fallos"}
IGNORED_SUFFIXES = {".log": "registro", ".dmp": "volcado de fallo", ".upipelinecache": "caché de sombreadores",
                    ".png": "imagen", ".jpg": "imagen", ".bmp": "imagen", ".mp4": "vídeo", ".bk2": "vídeo",
                    ".tmp": "temporal", ".bak": "copia", ".ushaderprecache": "caché de sombreadores"}
# Claves que cambian solas en cada partida: no son la opción que se está aprendiendo.
NOISE = re.compile(r"(?i)time|tick|date|session|playtime|last|count|guid|uuid|hash|seed|timestamp|version|"
                   r"benchmark|verify|streak|nonce")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug(game_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", game_id)


def roots_for(name: str, install_dir: Path, engine: dict, locations) -> list[tuple[Path, str]]:
    """Carpetas que pertenecen al juego y de dónde sale cada pista. Las decide el detector."""
    from types import SimpleNamespace

    from . import detector

    game = SimpleNamespace(id="sin-id", name=name, install_dir=Path(install_dir), launcher="", app_id=None)
    return detector.Detector(None, locations).roots(game)


def classify(path: Path) -> dict:
    """Qué es un archivo y, si se entiende, sus valores. Nunca adivina."""
    try:
        size = path.stat().st_size
    except OSError as exc:
        return {"status": "IGNORADO", "reason": f"no se pudo abrir: {exc}", "size": 0}
    suffix = path.suffix.lower()
    if suffix in IGNORED_SUFFIXES:
        return {"status": "IGNORADO", "reason": IGNORED_SUFFIXES[suffix], "size": size}
    if size > MAX_FILE:
        return {"status": "IGNORADO", "reason": "demasiado grande para ser de ajustes", "size": size}
    if size == 0:
        return {"status": "IGNORADO", "reason": "vacío", "size": 0}
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return {"status": "IGNORADO", "reason": f"no se pudo leer: {exc}", "size": size}
    digest = hashlib.sha256(raw).hexdigest()
    if raw.startswith(ue_save.MAGIC):
        try:
            parsed = ue_save.read(raw)
        except ValueError as exc:
            return {"status": "OPACO", "reason": f"guardado de Unreal que no se pudo interpretar: {exc}",
                    "size": size, "sha256": digest, "magic": "GVAS", "raw": raw}
        if not parsed["entries"]:
            return {"status": "OPACO", "reason": "guardado de Unreal sin valores reconocibles", "size": size,
                    "sha256": digest, "magic": "GVAS", "raw": raw}
        return {"status": "ANALIZADO", "format": "guardado de Unreal (GVAS)", "size": size, "sha256": digest,
                "entries": parsed["entries"], "skipped": parsed["skipped"], "raw": raw}
    kind = formats.sniff(path, raw)
    if kind == "binary":
        return {"status": "OPACO", "reason": "binario con formato propio, sin identificar", "size": size,
                "sha256": digest, "magic": raw[:4].hex(), "printable": _printable_ratio(raw), "raw": raw}
    result = formats.read_file(path)
    if result["error"]:
        return {"status": "OPACO", "reason": result["error"], "size": size, "sha256": digest, "raw": raw}
    return {"status": "ANALIZADO", "format": result["format"], "size": size, "sha256": digest,
            "entries": result["entries"], "raw": raw}


def _printable_ratio(raw: bytes) -> float:
    sample = raw[:4096]
    return round(sum(32 <= b < 127 for b in sample) / max(1, len(sample)), 2)


def inventory(name: str, install_dir: Path, engine: dict, locations, keep_raw: bool = False,
              roots: list[tuple[Path, str]] | None = None) -> dict:
    """Todos los archivos del juego, clasificados. Es la base de cada foto.

    `roots`: las carpetas del juego que da el detector; si faltan, se le piden aquí.
    """
    files, scanned_roots, truncated = [], [], False
    for root, origin in (roots if roots is not None else roots_for(name, install_dir, engine, locations)):
        scanned_roots.append({"path": str(root), "origin": origin})
        for folder, dirs, names in os.walk(root):
            keep = []
            for directory in dirs:
                reason = IGNORED_DIRS.get(directory.lower())
                if reason or directory.startswith("."):
                    files.append({"path": str(Path(folder) / directory), "status": "IGNORADO",
                                  "reason": f"carpeta de {reason or 'uso interno'}", "size": 0, "folder": True})
                else:
                    keep.append(directory)
            dirs[:] = keep
            for file_name in names:
                if len(files) >= MAX_FILES:
                    truncated = True
                    break
                path = Path(folder) / file_name
                info = classify(path)
                raw = info.pop("raw", None)
                if keep_raw and raw is not None and info["status"] == "OPACO" and len(raw) <= MAX_OPAQUE_KEEP:
                    info["raw_b64"] = base64.b64encode(raw).decode()
                info["path"] = str(path)
                files.append(info)
    counts = {status: sum(1 for f in files if f["status"] == status) for status in ("ANALIZADO", "OPACO", "IGNORADO")}
    pending = [f"{Path(f['path']).name}: {f['reason']}" for f in files if f["status"] == "OPACO"]
    if truncated:
        pending.append(f"Quedaron archivos sin mirar: se alcanzó el límite de {MAX_FILES}")
    if not scanned_roots:
        pending.append("No se encontró ninguna carpeta de este juego: falta localizar dónde guarda sus datos")
    return {"taken_at": _now(), "roots": scanned_roots, "files": files, "counts": counts, "pending": pending,
            "complete": not pending}


# ---------------------------------------------------------------- comparar dos fotos


def _values(file: dict) -> dict:
    return {(e.get("section", ""), e["key"]): e["value"] for e in file.get("entries", [])}


def _byte_changes(before: bytes, after: bytes, limit: int = 40) -> list[dict]:
    """Tramos de bytes que cambiaron entre dos versiones de un archivo opaco del mismo tamaño."""
    runs, start = [], None
    for index in range(min(len(before), len(after))):
        if before[index] != after[index]:
            start = index if start is None else start
        elif start is not None:
            runs.append((start, index))
            start = None
    if start is not None:
        runs.append((start, min(len(before), len(after))))
    merged: list[list[int]] = []
    for begin, end in runs:                       # tramos casi pegados son el mismo valor
        if merged and begin - merged[-1][1] <= 2:
            merged[-1][1] = end
        else:
            merged.append([begin, end])
    out = []
    for begin, end in merged[:limit]:
        old, new = before[begin:end], after[begin:end]
        item = {"offset": begin, "length": end - begin, "before_hex": old.hex(), "after_hex": new.hex()}
        aligned = begin - begin % 4
        if end - aligned <= 4 and aligned + 4 <= len(before):
            item["as_int"] = [struct.unpack("<i", before[aligned:aligned + 4])[0],
                              struct.unpack("<i", after[aligned:aligned + 4])[0]]
            floats = [struct.unpack("<f", before[aligned:aligned + 4])[0], struct.unpack("<f", after[aligned:aligned + 4])[0]]
            if all(abs(v) < 1e6 and (v == 0 or abs(v) > 1e-4) for v in floats):
                item["as_float"] = [round(v, 4) for v in floats]
        out.append(item)
    return out


def compare(before: dict, after: dict) -> dict:
    """Qué cambió entre dos fotos: valores legibles, bytes de archivos opacos, archivos nuevos o borrados."""
    old = {f["path"]: f for f in before["files"] if not f.get("folder")}
    new = {f["path"]: f for f in after["files"] if not f.get("folder")}
    changes, opaque, noise = [], [], []
    for path, now in new.items():
        was = old.get(path)
        if was is None:
            if now["status"] != "IGNORADO":
                opaque.append({"file": path, "kind": "archivo nuevo", "size": now["size"]})
            continue
        if was.get("sha256") == now.get("sha256"):
            continue
        if now["status"] == "ANALIZADO" and was["status"] == "ANALIZADO":
            a, b = _values(was), _values(now)
            for key in sorted(set(a) | set(b)):
                if a.get(key) != b.get(key):
                    item = {"file": path, "section": key[0], "key": key[1], "before": a.get(key), "after": b.get(key),
                            "format": now.get("format")}
                    (noise if NOISE.search(key[1]) else changes).append(item)
        elif now["status"] == "OPACO":
            item = {"file": path, "kind": "binario sin identificar", "size_before": was["size"], "size_after": now["size"]}
            if was.get("raw_b64") and now.get("raw_b64") and was["size"] == now["size"]:
                item["bytes"] = _byte_changes(base64.b64decode(was["raw_b64"]), base64.b64decode(now["raw_b64"]))
                item["changed_bytes"] = sum(b["length"] for b in item["bytes"])
            elif was["size"] != now["size"]:
                item["note"] = "cambió de tamaño: el valor no ocupa siempre lo mismo o el archivo va comprimido"
            opaque.append(item)
    removed = [path for path in old if path not in new and old[path]["status"] != "IGNORADO"]
    return {"changes": changes, "opaque": opaque, "noise": noise, "removed": removed}


# ---------------------------------------------------------------- cuaderno por juego


class Notebook:
    """Lo investigado de cada juego, guardado para continuar otro día."""

    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / "game_config" / "research"

    def _dir(self, game_id: str) -> Path:
        return self.root / _slug(game_id)

    def load(self, game_id: str) -> dict:
        try:
            return json.loads((self._dir(game_id) / "notebook.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"findings": [], "sessions": 0, "learning": None, "last_inventory": None, "noise_keys": []}

    def save(self, game_id: str, book: dict) -> None:
        folder = self._dir(game_id)
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / "notebook.json.tmp"
        tmp.write_text(json.dumps(book, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(folder / "notebook.json")

    def save_snapshot(self, game_id: str, snapshot: dict) -> str:
        folder = self._dir(game_id) / "snapshots"
        folder.mkdir(parents=True, exist_ok=True)
        name = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f") + ".json"
        (folder / name).write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        for old in sorted(folder.glob("*.json"))[:-12]:      # se conservan las últimas fotos
            old.unlink(missing_ok=True)
        return name

    def load_snapshot(self, game_id: str, name: str) -> dict:
        return json.loads((self._dir(game_id) / "snapshots" / name).read_text(encoding="utf-8"))


def summary(snapshot: dict) -> dict:
    """La foto sin los bytes guardados, para enseñarla."""
    files = []
    for item in snapshot["files"]:
        files.append({k: v for k, v in item.items() if k not in ("raw_b64", "entries")}
                     | {"entries": len(item.get("entries", []))})
    return {**{k: v for k, v in snapshot.items() if k != "files"}, "files": files}
