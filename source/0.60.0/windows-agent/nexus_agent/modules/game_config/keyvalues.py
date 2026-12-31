"""Text KeyValues with nested sections. Never follow includes or execute directives."""
from __future__ import annotations

import re

_TOKEN = re.compile(r'\s+|//[^\r\n]*|[{}]|"(?:[^"\\]|\\.)*"|[^\s{}"#\[\]]+')
_HEADER = re.compile(r'(?s)^\s*(?://[^\r\n]*[\r\n]+\s*)*(?:"[^"\r\n]+"|[\w.-]+)\s*\{')
_SAFE = re.compile(r"[\w. +:-]{1,128}")


def looks_like(text):
    return bool(_HEADER.match(text[:4096]))


def parse(text):
    """Return the identity and exact span for each scalar without altering trivia."""
    stack, result, pending, pos = [], [], None, 0
    for token in _TOKEN.finditer(text):
        if token.start() != pos:
            raise ValueError
        pos = token.end()
        raw = token.group()
        if raw.isspace() or raw.startswith("//"):
            continue
        if raw == "{":
            if not pending or len(stack) >= 40:
                raise ValueError
            stack.append(pending)
            pending = None
        elif raw == "}":
            if not stack or pending is not None:
                raise ValueError
            stack.pop()
        else:
            quoted = raw.startswith('"')
            value = raw[1:-1] if quoted else raw
            if pending is None:
                if not value or len(value) > 256:
                    raise ValueError
                pending = value
            else:
                if not stack or len(result) >= 3000:
                    raise ValueError
                result.append((".".join(stack), pending, value, token.start() + quoted,
                               token.end() - quoted, "kvquoted" if quoted else "kvbare"))
                pending = None
    if pos != len(text) or stack or pending is not None or not result:
        raise ValueError
    return result


def valid_target(value, kind):
    return bool(_SAFE.fullmatch(value) and (kind == "kvquoted" or " " not in value))
