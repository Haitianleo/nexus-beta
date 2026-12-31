"""Read preset tables as evidence, never as the player's active settings."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

from . import discovery, formats, presets, schema

_TABLE = re.compile(r"(?i)^(?:(?:graphics|video|render|gfx)[._ -]?)?(?:quality[._ -]?)?presets?$"
                    r"|^(?:graphics|video|render|gfx)[._ -]?profiles?$", re.I)
_FILE = re.compile(r"(?i)^(?:graphics|video|render|gfx|quality)[._ -]?(?:quality[._ -]?)?"
                   r"(?:presets|profiles)\.(?:json|jsonc|ini|toml|cfg|xml|yaml|yml|vdf|vcfg)$")
_KEY = re.compile(r"(?i)^(?:gfx[._]|gstrender[.])?(?:(?:local|sun|dynamic|soft|contact)?shadows?|"
                  r"lighting|ambientocclusion|reflections?|effects|geometry|textures?|materials?|"
                  r"foliage|particles?|postprocess|mesh|terrain|shaders?|viewdistance|volumetricfog)"
                  r"(?:[._ -]?(?:quality|level|detail|qualitylevel))?$")
_ACTIVE = re.compile(r"(?i)^(?:|graphics|video|graphicssettings|gfx|render|renderer|rendering|display|scalabilitygroups)$")
_LEVEL_NAME = {1: "VeryLow", 2: "Low", 3: "Medium", 4: "High", 5: "VeryHigh", 6: "Ultra", 7: "Extreme"}


def _table_section(section, dedicated):
    parts = section.split(".")
    if dedicated and len(parts) == 1 and presets._level(section) is not None:
        return True
    return any(_TABLE.fullmatch(re.sub(r"\[\d+\]$", "", part)) for part in parts)


def _sources(root):
    """Only small, explicitly named config files in known folders of this installation."""
    if not root.is_absolute() or root == root.parent or discovery.linked(root):
        return
    remaining = 4 * 1024 * 1024
    for folder in (root, root / "Config", root / "Settings", root / "Data" / "Config"):
        try:
            if folder != root and (discovery.linked(folder.parent) or discovery.linked(folder)):
                continue
            for i, path in enumerate(folder.iterdir()):
                if i >= 512:
                    break
                if not _FILE.fullmatch(path.name) or discovery.linked(path) or not path.is_file():
                    continue
                size = path.stat().st_size
                if not 0 < size <= min(remaining, 1024 * 1024):
                    continue
                remaining -= size
                data = formats.read_file(path)
                if not data.get("error") and 0 < len(data["entries"]) < formats.MAX_ENTRIES:
                    yield path, data["entries"]
        except (OSError, ValueError, RecursionError):
            continue


_INDEX = re.compile(r"^(.*?)(\[\d+\])(?:\.(?:settings|graphics|video|values))?$", re.I)
_LABEL = re.compile(r"(?i)^(?:name|label|displayname|presetname|levelname|title)$")


def _levels(entries, dedicated):
    """Resolve profile labels only within their own array element or XML branch."""
    names = defaultdict(list)
    for row in entries:
        if _LABEL.fullmatch(row["key"]):
            names[row["section"]].append(row["value"])
    for row in entries:
        section = row["section"]
        indexed = _INDEX.fullmatch(section)
        if indexed:
            base, index = indexed.groups()
            if not ((not base and dedicated) or _table_section(base, dedicated)):
                continue
            labels = names[base + index]
            rank = presets._level(labels[0]) if len(labels) == 1 else None
        elif _table_section(section, dedicated):
            parts = section.split(".")
            if "profile_label" in row:
                rank = presets._level(row["profile_label"])
            else:
                rank = presets._level(parts[-1])
                prefix = parts[:-1]
                if prefix and not (_TABLE.fullmatch(prefix[-1]) and
                                   all(_ACTIVE.fullmatch(p) or _TABLE.fullmatch(p) for p in prefix[:-1])):
                    rank = None
        else:
            continue
        yield row, rank


def _read(entries, dedicated):
    by_key = defaultdict(dict)
    invalid = set()
    for row, rank in _levels(entries, dedicated):
        section = row["section"]
        key = row["key"].casefold()
        if not _KEY.fullmatch(key) or schema.private(section, key):
            continue
        if (rank not in _LEVEL_NAME
                or rank in by_key[key] or not re.fullmatch(r"[\w.-]{1,24}", row["value"])):
            invalid.add(key)
            continue
        by_key[key][rank] = row["value"]
    for key in by_key.keys() | invalid:
        values = by_key[key]
        pairs = []
        for rank, value in sorted(values.items()):
            if not pairs or pairs[-1][0] != value:
                pairs.append((value, _LEVEL_NAME[rank]))
        if (key in invalid or not {2, 3, 4} <= values.keys() or len(pairs) < 2
                or len({value for value, _ in pairs}) != len(pairs)):
            pairs = []
        yield key, pairs


def active(item):
    dedicated = bool(_FILE.fullmatch(Path(item["path"]).name))
    if dedicated:
        return []
    return [r for r in item["entries"] if r.get("selector") or not _table_section(r["section"], False)]


def _active_key(row):
    section = row["section"]
    key = row["key"].casefold()
    if row.get("physical_key", "").casefold() in ("value", "current", "currentvalue"):
        section, _, key = section.rpartition(".")
        key = key.casefold()
    if _ACTIVE.fullmatch(section) or re.fullmatch(
            r"(?i)(?:settings|config|graphics|video|options)(?:\.(?:graphics|video))?(?:\.(?:setting|option))?", section):
        return key
    return None


def enrich(root, files):
    """Bind a single agreed scale to a single active key. Preserve explicit option lists."""
    players = [f for f in files if f.get("role") == "ajustes del jugador" and not f.get("error")
               and f.get("format") in ("json", "ini", "cfg", "toml", "xml", "yaml", "kv")]
    if not players:
        return
    sources = list(_sources(Path(root))) if root else []
    for item in players:
        path = Path(item["path"])
        dedicated = bool(_FILE.fullmatch(path.name))
        if dedicated or any(_table_section(r["section"], False) for r in item["entries"]):
            sources.append((path, item["entries"]))
            item["entries"] = active(item)
    if not sources:
        return
    tables = defaultdict(list)
    for path, entries in sources:
        for key, pairs in _read(entries, bool(_FILE.fullmatch(path.name))):
            tables[key].append((path.name, pairs))
    counts = Counter(_active_key(r) or r["key"].casefold() for f in players for r in f["entries"])
    for item in players:
        for row in item["entries"]:
            key = _active_key(row)
            if key not in tables or "choices" in row:
                continue
            source, choices = tables[key][0]
            if counts[key] != 1 or any(other != choices for _, other in tables[key]):
                choices = []
            row["choices"] = choices
            row["preset_source"] = source
