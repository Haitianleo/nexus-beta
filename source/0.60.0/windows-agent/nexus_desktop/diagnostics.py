"""«Exportar diagnóstico»: un .zip para mandar al autor cuando algo no va bien.

Lleva el registro del detector de configuración, la tabla de detección de los juegos y
datos básicos del PC (Windows, procesador, tarjeta gráfica, memoria, versión de NEXUS).
Todo anonimizado: sin nombre de usuario, sin nombre del PC y sin rutas completas. Lo
guarda la persona donde quiera; NEXUS no lo envía a ningún sitio.
"""

from __future__ import annotations

import io
import json
import os
import platform
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

MAX_LOG_BYTES = 2_000_000          # del registro, lo último (lo más útil para el problema de ahora)
# Ruta absoluta de Windows (C:\..., \\servidor\...). Las carpetas pueden tener espacios y paréntesis
# («Program Files (x86)»); la última parte acaba donde empieza el resto de la frase del registro.
_PATH = re.compile(r"(?:[A-Za-z]:\\|\\\\[^\\\s]+\\)(?:[^\\\r\n\"'<>|*?:]+\\)*[^\\\r\n\"'<>|*?:]*?"
                   r"(?=$|[\r\n\"'<>|]|: | \(|, | · | -> | → |\t)", re.MULTILINE)
_ANCHORS = (("steamapps\\common\\", "<Steam>\\"), ("steamapps\\", "<Steam>\\"), ("epic games\\", "<Epic>\\"),
            # Carpetas de los demás lanzadores (0.40): la ruta se queda en lo que va detrás.
            ("\\xboxgames\\", "<Xbox>\\"), ("\\windowsapps\\", "<WindowsApps>\\"), ("\\ea games\\", "<EA>\\"),
            ("\\ubisoft game launcher\\", "<Ubisoft>\\"), ("\\gog galaxy\\", "<GOG>\\"),
            ("\\riot games\\", "<Riot>\\"), ("\\amazon games\\", "<Amazon>\\"),
            ("\\appdata\\local\\", "%LOCALAPPDATA%\\"), ("\\appdata\\locallow\\", "%LOCALLOW%\\"),
            ("\\appdata\\roaming\\", "%APPDATA%\\"), ("\\saved games\\", "%SAVEDGAMES%\\"),
            # Documentos con la copia de seguridad de OneDrive: …\OneDrive\Documents o …\OneDrive\Documentos
            # (antes que «\documents\» para que la etiqueta salga igual esté donde esté).
            ("\\onedrive\\documents\\", "%DOCUMENTS%\\"), ("\\onedrive\\documentos\\", "%DOCUMENTS%\\"),
            ("\\documents\\", "%DOCUMENTS%\\"), ("\\documentos\\", "%DOCUMENTS%\\"),
            ("\\programdata\\", "%PROGRAMDATA%\\"))


def _who() -> list[str]:
    """Lo que identifica a la persona y a su PC: se quita de todo lo que entra en el .zip."""
    names = {os.environ.get("USERNAME"), os.environ.get("COMPUTERNAME"), platform.node()}
    home = os.path.basename(os.path.expanduser("~"))
    names.add(home)
    return sorted((n for n in names if n and len(n) >= 2), key=len, reverse=True)


def anonymize_path(path: str) -> str:
    """C:\\Users\\Ana\\AppData\\Local\\Juego\\x.ini -> %LOCALAPPDATA%\\Juego\\x.ini;
    lo que no cuelga de una carpeta conocida se queda en sus dos últimas partes."""
    low = path.lower()
    for anchor, label in _ANCHORS:
        at = low.find(anchor)
        if at >= 0:
            return label + path[at + len(anchor):]
    parts = PureWindowsPath(path).parts
    tail = "\\".join(parts[-2:]) if len(parts) > 2 else (parts[-1] if parts else "")
    return "<ruta>\\" + tail


# Identificadores de cuenta que aparecen en nombres de archivo de los juegos: SteamID64 (7656119…) y
# cualquier número largo, y los identificadores de cuenta de Epic (32 caracteres hexadecimales).
_ACCOUNT_IDS = re.compile(r"(?<![0-9A-Za-z])(?:7656119\d{10}|\d{12,}|[0-9a-f]{32})(?![0-9A-Za-z])")


def anonymize(text: str, who: list[str] | None = None) -> str:
    text = _PATH.sub(lambda m: anonymize_path(m.group(0)), text)
    text = _ACCOUNT_IDS.sub("<id>", text)
    for name in who if who is not None else _who():
        # como palabra suelta: «Ana» no debe estropear «Ventana»
        text = re.sub(r"(?<![^\W_])" + re.escape(name) + r"(?![^\W_])", "<usuario>", text, flags=re.IGNORECASE)
    return text


def _clean(value, who):
    if isinstance(value, str):
        return anonymize(value, who)
    if isinstance(value, list):
        return [_clean(v, who) for v in value]
    if isinstance(value, dict):
        return {k: _clean(v, who) for k, v in value.items()}
    return value


def games_by_launcher(games) -> dict | None:
    """Cuántos juegos ve NEXUS de cada lanzador (solo el número: ni nombres ni carpetas)."""
    if not isinstance(games, list):
        return None
    counts: dict[str, int] = {}
    for game in games:
        if isinstance(game, dict):
            launcher = str(game.get("launcher") or "?")
            counts[launcher] = counts.get(launcher, 0) + 1
    return counts


def pc_summary(status: dict | None, version: str, edition: str, language: str, games=None) -> dict:
    """Solo lo que sirve para entender un fallo: nada de nombres, direcciones ni números de serie."""
    status = status or {}
    cpu, memory = status.get("cpu") or {}, status.get("memory") or {}
    gpu = status.get("gpu") or {}
    return {
        "games_by_launcher": games_by_launcher(games),
        "nexus": {"version": version, "edition": edition, "language": language},
        "windows": {"release": platform.release(), "version": platform.version(), "machine": platform.machine()},
        "cpu": {"name": cpu.get("name"), "cores": cpu.get("physical_cores"), "threads": cpu.get("logical_cores")},
        "memory_gb": round((memory.get("total_bytes") or 0) / 2**30, 1) or None,
        "gpu": {"driver": gpu.get("driver_version"),
                "cards": [{"name": g.get("name"), "vendor": g.get("vendor"),
                           "vram_gb": round((g.get("vram_total_bytes") or 0) / 2**30, 1) or None}
                          for g in gpu.get("gpus") or []]},
        "motherboard": (status.get("cooling") or {}).get("motherboard"),
    }


def detection_table(scan: dict | None) -> str:
    rows = (scan or {}).get("rows") or []
    lines = ["juego\tmotor\tproyecto\tarchivo\tconfianza\tcapa"]
    for r in rows:
        lines.append("\t".join(str(r.get(k) or "-") for k in ("game", "engine", "project", "file", "confidence", "layer")))
    return "\n".join(lines) + "\n"


def read_log(path: Path) -> str:
    """El registro del detector (y el anterior, si el actual es corto), lo último primero en importancia."""
    text = ""
    for candidate in (path.with_name(path.name + ".1"), path):
        try:
            text += candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return text[-MAX_LOG_BYTES:] if text else "(sin registro todavía)\n"


def build_zip(log_text: str, scan: dict | None, pc: dict, now: datetime | None = None,
              driver: dict | None = None) -> bytes:
    who = _who()
    now = now or datetime.now(timezone.utc)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("LEEME.txt", anonymize(
            "Diagnóstico de NEXUS\n"
            f"Creado: {now.isoformat(timespec='seconds')}\n\n"
            "config-detector.log  dónde buscó NEXUS los ajustes de cada juego y por qué aceptó o descartó cada archivo\n"
            "deteccion.tsv        qué archivo de ajustes encontró en cada juego\n"
            "pc.json              Windows, procesador, tarjeta gráfica y memoria\n"
            "controlador.json     qué controlador de la gráfica usa NEXUS, si ADLX (AMD) o IGCL (Intel) cargaron, "
            "lo que leyeron y lo que NEXUS escribió y restauró\n\n"
            "Sin nombre de usuario, sin nombre del PC y sin rutas completas.\n", who))
        archive.writestr("config-detector.log", anonymize(log_text, who))
        archive.writestr("deteccion.tsv", anonymize(detection_table(scan), who))
        archive.writestr("pc.json", json.dumps(_clean(pc, who), ensure_ascii=False, indent=2))
        # Para quien prueba con una Radeon o una Intel Arc que nadie del equipo tiene: sin nombres de juegos.
        archive.writestr("controlador.json", json.dumps(
            _clean(driver if isinstance(driver, dict) else {"error": "El agente no dio este dato."}, who),
            ensure_ascii=False, indent=2))
    return buffer.getvalue()


def default_name(now: datetime | None = None) -> str:
    return f"NEXUS-diagnostico-{(now or datetime.now()).strftime('%Y%m%d-%H%M')}.zip"
