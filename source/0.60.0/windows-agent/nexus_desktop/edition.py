"""NEXUS public desktop edition. No administrator dashboard."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

BETA, DEV = "beta", "dev"
EDITIONS = (BETA, DEV)
# « (gq.ShadowQualityLevel=1)» o « (r.Shadow.Virtual.Enable=0)»: el nombre técnico entre paréntesis
# que el agente añade tras el nombre comprensible (ver game_config/ue_exe.described).
TECH_NAME = re.compile(r" \([A-Za-z_]\w*(?:\.\w+)+=[^()\s]*\)")
# Mensajes guardados por versiones anteriores, sin el nombre comprensible: «gq.LightingQualityLevel=1: …».
TECH_BARE = re.compile(r"(?<![\w.(])[A-Za-z_]\w*(?:\.\w+)+=[^\s,;:()]+")
# « (técnico: Engine.ini, sección [SystemSettings])»: un dato técnico que el agente añade aparte, ya traducido.
TECH_NOTE = re.compile(r" \((?:t.cnico|technical): [^()]*\)")
# Campos que la ventana devuelve tal cual al agente (no se ven en pantalla): no se tocan.
# Sin esto, «cvar:gq.lightingqualitylevel=1» volvía como «cvar:un ajuste gráfico» y el permiso no se guardaba.
IDENTIFIERS = frozenset({"id"})
# Datos técnicos que la ventana Beta no usa (variables del motor, recetas, mediciones variable a variable, huellas):
# el puente ni se los pasa, para que no puedan acabar en ninguna pantalla ni mensaje. La Dev los recibe todos.
BETA_HIDDEN = frozenset({"cvars", "cvar", "keys", "cvar_pattern", "before_measure", "after_measure", "resources",
                         "fingerprint", "engine_ini", "definition"})


def _file() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    folder = Path(base) / "nexus_desktop" if base else Path(__file__).resolve().parent
    return folder / "edition.json"


def _load() -> dict:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


_DATA = _load()


def name() -> str:
    return "beta"


def is_dev() -> bool:
    return name() == DEV


def app_name() -> str:
    """Nombre visible: la Dev se distingue a simple vista («NEXUS Dev»)."""
    return "NEXUS Dev" if is_dev() else "NEXUS"


GENERIC = "un ajuste gráfico"


def update_source() -> tuple[str, str] | None:
    """(API de versiones, prefijo de descargas) de una compilación de PRUEBA (edition.json «update_api»).
    Solo se acepta un servidor en este mismo PC (127.0.0.1): una compilación normal no lo lleva nunca."""
    api = _DATA.get("update_api")
    if not isinstance(api, str) or not api.startswith("http://127.0.0.1:"):
        return None
    base = api.rsplit("/", 1)[0]
    return api, base + "/download/"


def friendly(value, generic: str = GENERIC):
    """En la Beta, quita los nombres técnicos de variables de los textos del agente.
    `generic` es «un ajuste gráfico» en el idioma de la ventana (lo traduce el puente)."""
    if is_dev():
        return value
    return _clean(value, generic)


def _clean(value, generic: str):
    if isinstance(value, str):
        value = TECH_NOTE.sub("", TECH_NAME.sub("", value))
        return TECH_BARE.sub(lambda m: generic[:1].upper() + generic[1:] if m.start() == 0 else generic, value)
    if isinstance(value, list):
        return [_clean(v, generic) for v in value]
    if isinstance(value, dict):
        return {k: v if k in IDENTIFIERS else _clean(v, generic) for k, v in value.items() if k not in BETA_HIDDEN}
    return value
