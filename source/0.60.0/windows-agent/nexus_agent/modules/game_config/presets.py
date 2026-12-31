"""Learn actual per-option encodings from repeatable changes of a graphics preset."""
from __future__ import annotations

import json
import re
from pathlib import PureWindowsPath

from . import schema

_PRESET = re.compile(r"(?i)^(?:gfx|video|graphics?|render|overall|global)(?:quality)?(?:preset|profile|quality|level)$")
_LEVELS = ("lowest", "verylow", "low", "medium", "high", "veryhigh", "ultra", "extreme")
_ALIASES = {"bajo": "low", "baja": "low", "medio": "medium", "media": "medium", "normal": "medium",
            "alto": "high", "alta": "high", "muyalto": "veryhigh", "muyalta": "veryhigh", "epic": "ultra"}
_GRAPHICS = re.compile(r"(?i)(?:^|[./_ -])(?:gfx|graphics|renderer|rendering|video|display|gstrender)(?:[./_ -]|$)")


def _level(value):
    if not isinstance(value, str) or len(value) > 48:
        return None
    token = re.sub(r'[\s_"-]', "", value).casefold()
    token = _ALIASES.get(token, token)
    return _LEVELS.index(token) if token in _LEVELS else None


def is_selector(section, key):
    return bool(_PRESET.fullmatch(re.sub(r"[._ -]", "", key))
                or (key.lower() in ("preset", "qualitypreset") and _GRAPHICS.search(section)))


def selector_labels(section, key, choices):
    if not choices or not is_selector(section, key):
        return {}
    labels = {code: label for code, label in choices if _level(label) is not None}
    ranks = {_level(label) for label in labels.values()}
    if len(dict(choices)) != len(choices) or len(labels) != len(ranks) or len(ranks) < 3:
        return {}
    return labels


def update(memory, changes):
    """Each observation is a transition, not two independent votes for the same level."""
    groups = {}
    for ident, pair in changes.items():
        path, section, key = json.loads(ident)
        groups.setdefault((path, section), {})[key] = pair
    by_folder = {}
    for (path, section), group in groups.items():
        for key, pair in group.items():
            if is_selector(section, key):
                folder = PureWindowsPath(path).parent
                by_folder.setdefault(folder, []).append((schema.identity(path, section, key), pair))
    for (path, section), group in groups.items():
        selectors = [k for k in group if is_selector(section, k)]
        if len(selectors) == 1:
            selector = selectors[0]
            values = group[selector]
        else:
            folder = PureWindowsPath(path).parent
            matches = by_folder.get(folder, [])
            if selectors or not folder.is_absolute() or len(matches) != 1 or not _GRAPHICS.search(section):
                continue
            selector, values = matches[0]
        before, after = map(_level, values)
        if before is None or after is None or before == after:
            continue
        for key, pair in group.items():
            if re.search(r"(?i)account|device|network|stream|save|server|adapter|driver|cache|mode|path|slot|"
                         r"window|screen|resolution|fullscreen|monitor|display|language|controls|input|output|"
                         r"api|shadercache|command|exec|debug|modification|build|multiplayer|valid|check", key):
                continue
            if selector.startswith("[") and not re.fullmatch(
                    r"(?i)(?:shadow|reflection|texture|lighting|effect|geometry|mesh|terrain|shader)s?(?:quality|detail|level)?", key):
                continue
            if key == selector or not all(re.fullmatch(r"[\w.-]{1,24}", v) for v in pair):
                continue
            if not (_GRAPHICS.search(section + "." + key) or re.search(r"(?i)quality|shadow|detail|lighting|reflection", key)):
                continue
            ident = schema.identity(path, section, key)
            events = memory.setdefault(ident, [])
            events.append([selector, before, pair[0], after, pair[1]])
            del events[:-10]


def inferred(events, current):
    """Require a return to a previously seen level and three distinct unambiguous pairs."""
    if len(events) < 3:
        return None
    mapping, returned = {}, False
    for selector, before, old, after, new in events:
        if selector != events[0][0]:
            return None
        returned |= after in mapping
        for level, value in ((before, old), (after, new)):
            if mapping.setdefault(level, value) != value:
                return None
    if not returned or len(mapping) < 3 or len(set(mapping.values())) != len(mapping):
        return None
    return [mapping[k] for k in sorted(mapping)] if current in mapping.values() else None
