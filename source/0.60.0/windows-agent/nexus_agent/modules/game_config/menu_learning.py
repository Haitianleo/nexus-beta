"""Correlate confirmed menu readings with reversible, unambiguous local setting changes."""
from __future__ import annotations

import json
import re
from collections import Counter

from . import presets, schema, trial_history

ALLOWED = {"Sombras", "Reflejos", "Iluminación", "Oclusión ambiental", "Efectos",
           "Antialiasing", "Geometría y detalle", "Materiales", "Distancia de dibujado", "Pelo"}
_EXCLUDE = re.compile(r"(?i)profile|preset|path|user|device|adapter|driver|display|resolution|fullscreen|monitor|"
                      r"window|api|debug|command|exec|launch|save|progress|slot|cache|player|telemetry|^sg\.|^r\.")
_LEVELS = {"off": 0, "desactivado": 0, "desactivada": 0, "disabled": 0, "no": 0, "on": 1,
           "activado": 1, "activada": 1, "enabled": 1, "si": 1, "false": 0, "true": 1,
           "muybaja": 2, "muybajo": 2, "verylow": 2, "baja": 3, "bajo": 3, "low": 3, "media": 4,
           "medio": 4, "normal": 4, "medium": 4, "alta": 5, "alto": 5, "high": 5, "muyalta": 6,
           "muyalto": 6, "veryhigh": 6, "ultra": 7, "epic": 7, "epica": 7, "extreme": 8}


def normalized(value):
    return re.sub(r"[\s._-]+", "", schema.fold_label(value).casefold())


def snapshot(files, changes):
    from . import catalog, detector, research
    out = {}
    if changes.get("experiment") or changes.get("batch") or (changes.get("guide") or {}).get("current"):
        return out
    for item in files:
        if (item.get("role") != detector.ROLE_PLAYER or item.get("error")
                or item.get("format") not in catalog.WRITABLE_FORMATS):
            continue
        freq = Counter(e["key"].casefold() for e in item["entries"])
        for entry in item["entries"]:
            key, section, value = entry["key"], entry["section"], str(entry["value"])
            if (freq[key.casefold()] != 1 or trial_history.owned(changes, item["path"], section, key)
                    or not schema.observable(section, key, value)
                    or _EXCLUDE.search(key) or research.NOISE.search(key) or len(key) > 128 or len(section) > 180
                    or entry.get("choices") is not None or not re.fullmatch(r'[\w.-]{1,24}', value)):
                continue
            category = catalog.categorize(key)
            if category in ALLOWED or (not category and schema.graphics_context(section, key)):
                out[schema.identity(item["path"], section, key)] = value
            if len(out) >= 600:
                return out
    return out


def ordered(events, value):
    # Three transitions, three distinct levels and a consistent return. Binary settings
    # need two complete off/on cycles. No interpolation between observed encodings.
    if not events:
        return None
    ranks = {e[1] for e in events} | {e[3] for e in events}
    if ranks == {0, 1}:
        if len(events) < 4:
            return None
        mapping = {}
        for _, a, x, b, y in events:
            if mapping.setdefault(a, x) != x or mapping.setdefault(b, y) != y:
                return None
        if len(set(mapping.values())) == 2 and value in mapping.values():
            return [mapping[0], mapping[1]]
        return None
    return presets.inferred(events, value)


def observe(book, pairs, current):
    from . import catalog
    cards = book.setdefault("cards", {})
    candidates = book.setdefault("candidates", {})
    previous = book.get("previous", {})
    last = book.get("page", {})
    page = {normalized(k): v for k, v in pairs}
    for k, v in pairs:
        cards[normalized(k)] = {"name": k, "value": v}
    changed = [k for k in page if page[k] != last.get(k)]
    keys = [key for key in current if current[key] != previous.get(key)]
    # Only compare the same group of controls, against an unchanged file schema.
    if page.keys() == last.keys() and len(changed) == 1 and current.keys() == previous.keys():
        name = changed[0]
        category = catalog.categorize(cards[name]["name"])
        a, b = (_LEVELS.get(normalized(x)) for x in (last[name], page[name]))
        if category in ALLOWED and None not in (a, b) and a != b:
            if len(keys) == 1:
                ident = keys[0]
                key = json.loads(ident)[2]
                if catalog.categorize(key) in (None, category):
                    for old in list(candidates):
                        if old != ident and candidates[old]["name"] == name:
                            del candidates[old]
                    link = candidates.get(ident, {})
                    events = link.get("events", []) if link.get("name") == name else []
                    event = [name, a, previous[ident], b, current[ident]]
                    candidates[ident] = {"name": name, "category": category, "events": (events + [event])[-8:]}
            else:
                for old in list(candidates):
                    if candidates[old]["name"] == name:
                        del candidates[old]
    for ident in list(candidates):
        if ident not in current:
            del candidates[ident]
    book.update(previous=current, page=page)


def links(book):
    return {ident: dict(row, label=book["cards"][row["name"]]["name"])
            for ident, row in book.get("candidates", {}).items() if row["name"] in book.get("cards", {})}


def summary(book, actual):
    found = {}
    for ident, link in links(book).items():
        values = ordered(link["events"], actual.get(ident))
        found[link["name"]] = {"key": json.loads(ident)[2] if values else "",
                               "changes": len(link["events"]), "levels": values or []}
    return [dict(row, **found.get(name, {})) for name, row in book.get("cards", {}).items()]
