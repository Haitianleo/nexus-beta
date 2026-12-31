"""Lectores de formatos de configuración. Todos son de solo lectura.

Cada lector devuelve una lista plana de entradas {section, key, value}. Si un
archivo no se puede interpretar con seguridad, se dice por qué; nunca se
adivina su contenido. Los binarios (guardados .sav, cachés) solo se
identifican: no se interpretan.
"""

from __future__ import annotations

import json
import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

from . import annotated, keyvalues, packed, schema, presets

MAX_BYTES = 2_000_000
MAX_ENTRIES = 3000
TEXT_SUFFIXES = {".ini": "ini", ".cfg": "cfg", ".conf": "cfg", ".config": "xml", ".json": "json",
                 ".xml": "xml", ".toml": "toml", ".txt": "cfg", ".settings": "cfg", ".prefs": "cfg"}


class Unreadable(Exception):
    """El archivo no se puede leer como configuración (con el motivo)."""


def decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if b"\x00" in raw[:4096]:
        raise Unreadable("contenido binario")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
        if sum(ch < " " and ch not in "\r\n\t" for ch in text[:4096]) > 8:
            raise Unreadable("contenido binario")
        return text


def sniff(path: Path, raw: bytes | None = None) -> str:
    """Formato por contenido y extensión: ini, cfg, json, xml, toml o binary."""
    if raw is None:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
    if packed.kind(raw):
        if not packed.candidate(path):
            return "binary"
        try:
            data = packed.unpack(raw)
            text = decode(data).lstrip()
        except (ValueError, Unreadable):
            return "binary"
        if text.startswith(("{", "[")):
            return "json"
        if text.startswith("<"):
            return "xml"
        return "binary"
    if path.suffix.lower() == ".gz":
        return "binary"
    try:
        head = decode(raw[:4096]).lstrip()
    except Unreadable:
        return "binary"
    suffix = path.suffix.lower()
    if suffix in (".yaml", ".yml"):
        return "yaml"
    if suffix in (".json", ".jsonc") and head.startswith(("//", "/*")):
        return "json"
    if suffix == ".jsonc":
        return "json"
    if head.startswith("{") or head.startswith("["):
        if head.startswith("{") or suffix == ".json" or re.match(r"^\[\s*\{", head):
            return "json"
    if head.startswith("<"):
        return "xml"
    if suffix in (".vdf", ".vcfg") or (suffix in (".txt", ".cfg") and keyvalues.looks_like(head)):
        return "kv"
    if suffix == ".toml":
        return "toml"
    if re.search(r"^\s*\[[^\]\r\n]+\]\s*$", head, re.MULTILINE) or suffix == ".ini":
        return "ini"
    return TEXT_SUFFIXES.get(suffix, "cfg")


def _entry(section: str, key: str, value) -> dict:
    return {"section": section, "key": key, "value": value if isinstance(value, str) else json.dumps(value)}


def read_ini(text: str) -> list[dict]:
    """INI con secciones. Admite claves repetidas y prefijos de Unreal (+Clave=, -Clave=)."""
    entries, section = [], ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#", "//")):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1]
            continue
        key, sep, value = stripped.partition("=")
        if sep:
            entries.append(_entry(section, key.strip().lstrip("+-!."), value.strip()))
    return schema.qualify_flat(entries)


def read_cfg(text: str) -> list[dict]:
    """Líneas «clave = valor», «clave valor» o «clave "valor"» (cfg de consola, prefs)."""
    entries = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#", "//", "[")):
            continue
        for prefix in ("seta ", "set ", "setu ", "sets "):
            if stripped.lower().startswith(prefix):
                stripped = stripped[len(prefix):].strip()
        match = re.match(r'^"?([\w.\-:/]+)"?\s*[=:\s]\s*(.*)$', stripped)   # también "clave" "valor" (Source)
        if match:
            entries.append(_entry("", match.group(1), match.group(2).strip().strip('"')))
    return entries


def named_options(node) -> list[str] | None:
    """Los nombres de una lista de opciones «nombre / valor» (p. ej. Cyberpunk 2077 guarda así sus ajustes:
    [{"name": "TextureQuality", "value": "High", ...}, ...]) o None si la lista no es de ese tipo.
    Hace falta que TODOS los elementos tengan un nombre de texto y un valor suelto, y que no se repita ninguno."""
    rows = schema.options(node)
    return list(rows) if rows else None


def _flatten(prefix: str, node, out: list[dict]) -> None:
    if len(out) >= MAX_ENTRIES:
        return
    if isinstance(node, dict):
        # Árbol de opciones, por ejemplo Graphics.Shadows.{currentValue,options}.
        active = schema.field(node, ("value", "currentvalue", "current"))
        section, _, key = prefix.rpartition(".")
        if (active and presets.is_selector(section, key) and schema.field(node, schema.CHOICE_FIELDS)
                and not isinstance(node[active], (dict, list))):
            entry = _entry(prefix, active, node[active])
            entry["selector"] = key
            entry["choices"] = schema.declared(node, node[active]) or []
            out.append(entry)
            return
        if active and schema.scoped(prefix, active) and not isinstance(node[active], (dict, list)):
            entry = _entry(prefix, active, node[active])
            schema.metadata(entry, node, node[active], prefix)
            out.append(entry)
            for key, value in node.items():
                if key != active and key.lower().replace("_", "") not in ("name", "type", "label", "default", "defaultvalue",
                                                         *schema.RANGE_KEYS, *schema.CHOICE_FIELDS):
                    _flatten(f"{prefix}.{key}", value, out)
            return
        for key, value in node.items():
            _flatten(f"{prefix}.{key}" if prefix else str(key), value, out)
    elif isinstance(node, list):
        options = schema.options(node)
        if options:
            for name, (index, field) in options.items():
                if len(out) >= MAX_ENTRIES:
                    break
                item = node[index]
                entry = _entry(prefix, name, item[field])
                caption = item.get(schema.field(item, ("displayname", "label", "title")))
                if isinstance(caption, str) and 1 <= len(caption) <= 100 and caption.isprintable():
                    entry["caption"] = caption
                schema.metadata(entry, item, item[field], name)
                out.append(entry)
        elif all(not isinstance(item, (dict, list)) for item in node):
            section, _, key = prefix.rpartition(".")
            out.append(_entry(section, key, node))
        else:
            for index, item in enumerate(node[:MAX_ENTRIES]):
                _flatten(f"{prefix}[{index}]", item, out)
    else:
        section, _, key = prefix.rpartition(".")
        out.append(_entry(section, key, node if isinstance(node, str) else json.dumps(node)))


def read_json(text: str) -> list[dict]:
    try:
        data = json.loads(text)
    except ValueError:
        try:
            data = json.loads(annotated.json_view(text), object_pairs_hook=annotated.unique)
        except ValueError as exc:
            raise Unreadable(f"JSON no válido: {exc}") from exc
    except RecursionError as exc:
        raise Unreadable(f"JSON no válido: {exc}") from exc
    out: list[dict] = []
    _flatten("", data, out)
    return schema.qualify(out)


def read_toml(text: str) -> list[dict]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise Unreadable(f"TOML no válido: {exc}") from exc
    out: list[dict] = []
    _flatten("", data, out)
    return schema.qualify(out)


def read_xml(text: str) -> list[dict]:
    if "<!ENTITY" in text or "<!DOCTYPE" in text:
        raise Unreadable("XML con definiciones externas: no se interpreta")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise Unreadable(f"XML no válido: {exc}") from exc
    out: list[dict] = []

    def walk(node, path: str, profile_label=None) -> None:
        if len(out) >= MAX_ENTRIES:
            return
        tag = node.tag.split("}")[-1]
        here = f"{path}.{tag}" if path else tag
        name = node.attrib.get("name") or node.attrib.get("key") or node.attrib.get("id")
        value = node.attrib.get("value")
        start = len(out)
        if (value is not None and 2 <= len(node) <= 32
                and all(c.tag.casefold() in ("choice", "option") and "value" in c.attrib
                        and not len(c) for c in node)):
            entry = _entry(here, name or "value", value)
            if not name and presets.is_selector(path, tag):
                entry["selector"] = tag
            choices = [{"value": c.attrib["value"], "label": c.attrib.get("label") or c.attrib.get("name")
                        or (c.text or "").strip()} for c in node]
            entry["choices"] = schema.declared({"choices": choices}, value) or []
            out.append(entry)
            return
        if tag.casefold() in ("preset", "graphicspreset", "videopreset", "qualitypreset"):
            profile_label = node.attrib.get("name") or node.attrib.get("label") or ""
        if name is not None and value is not None:        # <setting name="x" value="y"/>
            entry = _entry(here, name, value)
            schema.metadata(entry, node.attrib, value, name)
            out.append(entry)
        else:
            for attr, attr_value in node.attrib.items():
                entry = _entry(here, attr, attr_value)
                if schema.scoped(here, attr):
                    schema.metadata(entry, node.attrib, attr_value, tag + "." + attr)
                out.append(entry)
        text_value = (node.text or "").strip()
        if text_value and not len(node):
            section, _, key = here.rpartition(".")
            out.append(_entry(section, name or key, text_value))
        if profile_label is not None:
            for entry in out[start:]:
                entry["profile_label"] = profile_label
        for child in node:
            walk(child, here, profile_label)

    walk(root, "")
    return schema.qualify(out)


def read_kv(text: str) -> list[dict]:
    try:
        return schema.qualify_flat([_entry(section, key, value)
                               for section, key, value, *_ in keyvalues.parse(text)])
    except ValueError as exc:
        raise Unreadable("KeyValues no válido o con directivas externas") from exc


def read_yaml(text):
    try:
        return schema.qualify_flat([_entry(section, key, value) for section, key, value, *_ in annotated.yaml_pairs(text)])
    except ValueError as exc:
        raise Unreadable("YAML") from exc


READERS = {"yaml": read_yaml, "kv": read_kv, "ini": read_ini, "cfg": read_cfg, "json": read_json, "toml": read_toml, "xml": read_xml}


def read_file(path: Path) -> dict:
    """{'format', 'entries', 'error'}: lectura segura de un archivo de configuración."""
    try:
        size = path.stat().st_size
        if size > MAX_BYTES:
            return {"format": "desconocido", "entries": [], "error": "archivo demasiado grande para ser de ajustes"}
        raw = path.read_bytes()
    except OSError as exc:
        return {"format": "desconocido", "entries": [], "error": f"no se pudo abrir: {exc}"}
    if raw.startswith(b"GVAS"):
        from . import ue_save, ue_settings_save

        try:
            parsed = ue_save.read(raw)
        except ValueError as exc:
            return {"format": "binario", "entries": [], "error": f"guardado de Unreal que no se pudo interpretar: {exc}",
                    "save_status": "unrecognized"}
        if not parsed["entries"]:
            return {"format": "binario", "entries": [], "save_status": "unrecognized",
                    "error": "guardado de Unreal sin valores reconocibles: no se interpreta"}
        kind = ue_settings_save.classify(path.name, raw)
        return {"format": "gvas", "entries": [{"section": e["section"], "key": e["key"], "value": e["value"],
                                               "type": e["type"]} for e in parsed["entries"]], "error": "",
                "save_status": kind["status"], "save_reason": kind["reason"]}
    if path.suffix.lower() == ".sav":
        from . import ue_settings_save

        kind = ue_settings_save.classify(path.name, raw)
        return {"format": "binario", "entries": [], "save_status": kind["status"],
                "error": f"No reconocido: {kind['reason']}"}
    kind = sniff(path, raw)
    if kind == "binary":
        return {"format": "binario", "entries": [], "error": "formato binario propio del juego: no se interpreta"}
    try:
        entries = READERS[kind](decode(packed.unpack(raw) if packed.kind(raw) else raw))
    except (Unreadable, ValueError, RecursionError) as exc:
        return {"format": kind, "entries": [], "error": str(exc)}
    result = {"format": kind, "entries": entries[:MAX_ENTRIES], "error": ""}
    if packed.kind(raw):
        result["compression"] = packed.kind(raw)
    return result
