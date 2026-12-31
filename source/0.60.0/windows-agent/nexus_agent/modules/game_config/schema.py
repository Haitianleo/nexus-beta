"""Interpretación local de menús estructurados. No abre archivos ni ejecuta comandos."""
from __future__ import annotations

from decimal import Decimal
import json
import re
import unicodedata

_NAMES = ("name", "key", "id", "setting", "option", "parameter")
_VALUES = ("value", "currentvalue", "current", "selectedvalue", "selected")
CHOICE_FIELDS = ("allowedvalues", "possiblevalues", "validvalues", "choices", "options", "values", "enum")
_CONTEXT = re.compile(r"(?i)(?:^|[./:_ -])(?:shadows?|reflections?|ambientocclusion|lighting|"
                      r"globalillumination|textures?|antialiasing|foliage|particles?|geometry|effects?|"
                      r"volumetricfog|motionblur|bloom|viewdistance|raytracing|dlss|fsr|ssao|ssr|"
                      r"mesh|postprocess|anisotropicfiltering|renderquality)(?:quality|settings)?$")
_LEAF = re.compile(r"(?i)^(quality|detail|level|enabled|value|current(value)?|preset|qualitylevel|mode)$")
_PRIVATE = re.compile(r"(?i)password|secret|token|account|email|auth|credential|cookie|login|playername|"
                      r"serial|address|apikey|license|binding|savegame|username|profileid|user_?id|chat|audio|volume|streamer|network|server|cloudsync|controls|tutorial|"
                      r"locale|sprint|dialog|performance_info|privacy|telemetry|multiplayer|friend|_port$|requested")


def fold_label(label):
    """Comparar textos de menú sin distinguir tildes, preservando su escritura en disco."""
    return "".join(c for c in unicodedata.normalize("NFD", label) if not unicodedata.combining(c))


def scoped(section, key):
    return bool(_LEAF.fullmatch(key) and _CONTEXT.search(section) and not _PRIVATE.search(section))


def identity(path, section, key):
    return json.dumps([str(path).casefold(), section, key], ensure_ascii=False, separators=(",", ":"))


def graphics_context(section, key):
    return bool(re.search(r"(?i)(?:^|[./_ -])(?:gfx|graphics|graphicssettings|renderer|rendering|gstrender)"
                          r"(?:[./_ -]|$)", section + "." + key))


def private(section, key):
    return bool(_PRIVATE.search(section + "." + key))


def observable(section, key, value):
    if _PRIVATE.search(section + "." + key) or len(value) > 48:
        return False
    return bool(re.fullmatch(r'[\w .:+\-"]{1,48}', value) and not re.fullmatch(r"[a-fA-F0-9]{16,}", value))


def field(obj, names):
    for alias in names:
        hits = [k for k in obj if k.lower().replace("_", "") == alias]
        if hits:
            return hits[0] if len(hits) == 1 else None
    return None


def options(node):
    """Devuelve el nombre real y el campo de valor, incluso con mayúsculas o guiones bajos."""
    if not isinstance(node, list) or not node:
        return None
    rows = {}
    for i, obj in enumerate(node):
        if not isinstance(obj, dict):
            return None
        value = field(obj, _VALUES)
        name = next((obj[k] for alias in _NAMES if (k := field(obj, (alias,))) and
                     isinstance(obj[k], str) and obj[k]), None)
        if not name and (id_field := field(obj, ("id",))) and type(obj[id_field]) is int:
            name = str(obj[id_field])
        if not name or name in rows or not value or isinstance(obj[value], (list, dict)):
            return None
        rows[name] = (i, value)
    return rows


RANGE_FIELDS = (("min", "minimum", "minvalue"), ("max", "maximum", "maxvalue"),
                ("step", "increment", "stepsize"))
RANGE_KEYS = {name for group in RANGE_FIELDS for name in group}
_QUALITY = re.compile(r"(?:shadow|reflection|lighting|ambientocclusion|geometry|effect|texture|particle|"
                      r"mesh|foliage|volumetricfog|globalillumination|postprocess|antialiasing)s?(?:quality|detail)"
                      r"(?:level)?(?:currentvalue|current|value)?$")


def metadata(entry, obj, current, name):
    """Only infer numeric direction for explicit quality controls with a complete grid."""
    choices = declared(obj, current)
    if choices is not None:
        entry["choices"] = choices
        return
    fields = [[k for k in obj if k.lower().replace("_", "") in group] for group in RANGE_FIELDS]
    if not any(fields):
        return
    entry["choices"] = []  # partial or conflicting bounds must block fallback guesses
    if not all(len(keys) == 1 for keys in fields):
        return
    key = re.sub(r"[._ -]", "", name.lower())
    if not _QUALITY.search(key) or re.search("invert|reverse|disable|bias|offset|reduce|negative|fallback", key):
        return
    if any(k.lower().replace("_", "") in ("inverted", "reverse", "reversed", "readonly", "locked",
                                          "logarithmic", "disabled", "invert") for k in obj):
        return
    raw = [obj[keys[0]] for keys in fields] + [current]
    if any(type(x) not in (str, int, float) or not re.fullmatch(r"(?:0|[1-9]\d{0,5})(?:\.\d{1,6})?", str(x))
           for x in raw):
        return
    lo, hi, step, now = (Decimal(str(x)) for x in raw)
    if not (lo <= now <= hi and lo < hi and step > 0) or (hi - lo) % step or (now - lo) % step:
        return
    if type(current) is int and any(x != int(x) for x in (lo, hi, step)):
        return
    count, at = int((hi - lo) / step), int((now - lo) / step)
    # Recompute neighbours on each scan. Do not expand unbounded slider ranges.
    indices = range(count + 1) if count < 32 else range(max(0, at - 1), min(count, at + 1) + 1)
    def render(x):
        if x == now:
            return entry["value"]
        if type(current) is float:
            return str(float(x))
        if type(current) is int:
            return str(int(x))
        return format(x, "f")
    values = [render(lo + i * step) for i in indices]
    if any("e" in v for v in values):
        return
    entry["slider"] = values
    entry["choices"] = [(v, v) for v in values]


def declared(obj, current):
    """No completar huecos ni suponer que el orden de presentación es el de calidad."""
    lookup = field(obj, CHOICE_FIELDS)
    if not lookup:
        return None
    choices = obj[lookup]
    if isinstance(choices, dict) and 2 <= len(choices) <= 32:
        if type(current) is int and all(re.fullmatch(r"-?[0-9]{1,8}", k) for k in choices):
            choices = [{"value": int(k), "label": v} for k, v in choices.items()]
        elif type(current) is str and current in choices:
            choices = [{"value": k, "label": v} for k, v in choices.items()]
        else:
            choices = [{"value": v, "label": k} for k, v in choices.items()]
    if not isinstance(choices, list) or not 2 <= len(choices) <= 32:
        return []
    pairs = []
    for choice in choices:
        label = None
        if isinstance(choice, dict):
            label = choice.get(field(choice, ("label", "name", "displayname", "text")))
            choice = choice.get(field(choice, ("value", "id", "key")))
        if type(choice) is not type(current) or type(choice) not in (str, int, float, bool):
            return []
        raw = choice if isinstance(choice, str) else json.dumps(choice)
        if not re.fullmatch(r"[\w .:+\-]{1,48}", raw):
            return []
        pairs.append((raw, label if isinstance(label, str) else raw))
    return pairs


def qualify_flat(entries):
    """Group flat formats by exact section. Never borrow bounds from a nearby control."""
    sections = {}
    for row in entries:
        sections.setdefault(row["section"], []).append(row)
    for section, rows in sections.items():
        fields = {r["key"]: r["value"] for r in rows}
        if not any(k.lower().replace("_", "") in RANGE_KEYS for k in fields):
            continue
        targets = [r for r in rows if scoped(section, r["key"])]
        for row in targets:
            if len(targets) != 1 or len(fields) != len(rows):
                row["choices"] = []
            else:
                metadata(row, fields, row["value"], section + "." + row["key"])
    return qualify(entries)


def qualify(entries):
    for row in entries:
        if scoped(row["section"], row["key"]):
            row["physical_key"] = row["key"]
            row["key"] = row["section"] + "." + row["key"]
    return entries
