"""Offset-preserving readers for commented JSON and simple YAML option maps."""
import json
import re


def json_view(text):
    """Blank comments and final commas outside strings, keeping original offsets."""
    out = list(text)
    i, pending = 0, None
    while i < len(text):
        char = text[i]
        if char in " \t\r\n":
            i += 1
            continue
        if text.startswith("//", i) or text.startswith("/*", i):
            if text[i + 1] == "/":
                end = i + 2
                while end < len(text) and text[end] not in "\r\n":
                    end += 1
            else:
                end = text.find("*/", i + 2)
                if end < 0:
                    raise ValueError("JSON: /*")
                end += 2
            out[i:end] = " " * (end - i)
            i = end
            continue
        if pending is not None and char in "]}":
            prev = pending - 1
            while prev >= 0 and out[prev] in " \t\r\n":
                prev -= 1
            if prev < 0 or out[prev] in "[{,":
                raise ValueError("JSON: ,")
            out[pending] = " "
        pending = i if char == "," else None
        if char == '"':
            i += 1
            while i < len(text) and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        i += 1
    return "".join(out)


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("JSON: duplicate")
    return data


_PAIR = re.compile(r"""( *)([A-Za-z_][A-Za-z0-9_.-]{0,127}):(?: +(.*))?""")
_NUM = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*(?: +[A-Za-z0-9_.-]+)*")
_BOOLEAN = {"true", "false", "on", "off", "yes", "no"}


def scalar_kind(value):
    if value.casefold() in _BOOLEAN:
        return "switch"
    if _NUM.fullmatch(value):
        return "float" if "." in value else "int"
    if _WORD.fullmatch(value) and value.casefold() not in ("null", "y", "n"):
        return "word"
    return None


def yaml_pairs(text):
    """Single mapping document. No aliases, directives, tags, complex keys or sequences."""
    levels, seen = [(0, "")], set()
    pending = None
    offset = 0
    for raw in text.splitlines(keepends=True):
        line = raw.rstrip("\r\n")
        base, offset = offset, offset + len(raw)
        if len(line) > 8192 or "\t" in line or "\x00" in line:
            raise ValueError("YAML")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line == "---" and not seen:
            continue
        pair = _PAIR.fullmatch(line)
        if not pair:
            raise ValueError("YAML")
        indent = len(pair[1])
        if indent > levels[-1][0]:
            if pending is None or len(levels) >= 24:
                raise ValueError("YAML")
            levels.append((indent, pending))
        while indent < levels[-1][0]:
            levels.pop()
        if indent != levels[-1][0]:
            raise ValueError("YAML")
        section, key = levels[-1][1], pair[2]
        full = f"{section}.{key}" if section else key
        if full in seen or len(seen) >= 3000:
            raise ValueError("YAML")
        seen.add(full)
        value = (pair[3] or "").rstrip(" ")
        if not value or value.startswith("#"):
            pending = full
            continue
        pending = None
        start = base + pair.start(3)
        if value.startswith(("'", '"')):
            match = re.fullmatch(r"""(['"])([^'"\\\r\n]*)\1(?: +#.*)?""", value)
            if not match:
                raise ValueError("YAML")
            start += 1
            value, kind = match[2], "quoted"
        else:
            value = value.partition(" #")[0].rstrip()
            kind = scalar_kind(value)
            if not kind:
                raise ValueError("YAML")
        yield section, key, value, start, start + len(value), "yaml_" + kind


def valid_yaml(kind, target):
    if kind == "yaml_quoted":
        return bool(re.fullmatch(r"[\w. +:-]{1,48}", target))
    return kind == "yaml_" + str(scalar_kind(target))
