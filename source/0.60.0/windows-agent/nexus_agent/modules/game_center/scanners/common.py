"""Piezas que comparten los escáneres: XML seguro, rutas y partir una línea de órdenes."""

from __future__ import annotations

import logging
import os
import shlex
import xml.etree.ElementTree as ET
from pathlib import Path

LOG = logging.getLogger("nexus.config_detector")
MAX_MANIFEST_BYTES = 2_000_000


def read_xml(path: Path) -> ET.Element | None:
    """Raíz de un XML pequeño del lanzador, o None si no se puede leer con seguridad.

    Con las mismas precauciones que formats.read_xml: nada de definiciones externas.
    """
    try:
        if path.stat().st_size > MAX_MANIFEST_BYTES:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", "replace")
    else:
        text = raw.decode("utf-8-sig", "replace")
    low = text.lower()
    if "<!doctype" in low or "<!entity" in low:
        return None
    try:
        return ET.fromstring(text)          # con texto, el analizador ignora la codificación declarada
    except (ET.ParseError, ValueError):
        return None


def tag(node: ET.Element) -> str:
    """Nombre de la etiqueta sin su espacio de nombres."""
    return node.tag.split("}")[-1] if isinstance(node.tag, str) else ""


def find_all(root: ET.Element, name: str) -> list[ET.Element]:
    """Todos los elementos con ese nombre, tengan el espacio de nombres que tengan."""
    wanted = name.lower()
    return [node for node in root.iter() if tag(node).lower() == wanted]


def attribute(node: ET.Element | None, name: str) -> str:
    """Un atributo sin distinguir mayúsculas («» si no está)."""
    if node is None:
        return ""
    wanted = name.lower()
    return next((str(value).strip() for key, value in node.attrib.items()
                 if key.split("}")[-1].lower() == wanted), "")


def existing_dir(value) -> Path | None:
    """La carpeta, si el texto es una ruta completa a una carpeta que existe."""
    text = str(value or "").strip().strip('"').strip()
    if not text:
        return None
    path = Path(os.path.normpath(text))
    try:
        return path if path.is_absolute() and path.is_dir() else None
    except OSError:
        return None


def relative_inside(path, folder) -> str | None:
    """La ruta relativa de `path` respecto a `folder`, o None si no está dentro."""
    child = os.path.normcase(os.path.normpath(str(path)))
    parent = os.path.normcase(os.path.normpath(str(folder))).rstrip("\\/")
    if not child.startswith(parent + os.sep):
        return None
    return os.path.normpath(str(path))[len(parent) + 1:]


def split_arguments(text) -> tuple[str, ...]:
    """Los argumentos de una línea de órdenes de Windows, sin sus comillas."""
    raw = str(text or "").strip()
    if not raw:
        return ()
    try:
        parts = shlex.split(raw, posix=False)
    except ValueError:
        parts = raw.split()
    return tuple(part.strip('"') for part in parts if part.strip('"'))
