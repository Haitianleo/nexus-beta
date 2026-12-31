"""Escribir UN valor en un archivo de ajustes que no es de Unreal: INI, CFG, JSON, TOML y XML.

Se cambia solo el trozo de texto de ese valor. Todo lo demás queda byte a byte como estaba:
comentarios, orden, espacios, codificación, marca de inicio (BOM) y saltos de línea.

Reglas, sin excepciones:
- solo claves que YA existen en el archivo, y una sola vez (si está repetida no se sabe cuál manda);
- nunca se crea una clave ni una sección;
- el valor nuevo tiene que ser del mismo tipo que el que había (número, sí/no, texto);
- después de cambiarlo se vuelve a leer con el lector de siempre: tiene que haber cambiado esa
  entrada y ninguna otra. Si no, no se escribe.

Aquí no se toca el disco: `set_value` recibe bytes y devuelve bytes. La copia previa, el cierre del
juego y la relectura del archivo las hace quien llama (verifier.write_one).
"""

from __future__ import annotations

import json
import re

from . import annotated, formats, packed

FORMATS = ("ini", "cfg", "json", "yaml", "toml", "xml", "kv")
_BAD = re.compile(r"[\r\n\x00]")


class WriteError(Exception):
    """No se puede escribir ese valor con seguridad (con el motivo)."""


# ---------------------------------------------------------------- codificación

def _decode(raw: bytes) -> tuple[str, str, bytes]:
    """(texto, códec para volver a escribirlo, marca de inicio). El mismo criterio que formats.decode."""
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le"), "utf-16-le", b"\xff\xfe"
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be"), "utf-16-be", b"\xfe\xff"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8"), "utf-8", b"\xef\xbb\xbf"
    if b"\x00" in raw[:4096]:
        raise WriteError("contenido binario")
    try:
        return raw.decode("utf-8"), "utf-8", b""
    except UnicodeDecodeError:
        return raw.decode("latin-1"), "latin-1", b""


def _lines(text: str):
    """(inicio, línea sin su salto) de cada línea, con cualquier salto de línea."""
    for match in re.finditer(r"[^\r\n]*(?:\r\n|\r|\n|$)", text):
        if match.end() == match.start():
            break
        line = match.group().rstrip("\r\n")
        yield match.start(), line


def _trim(line: str, start: int, end: int) -> tuple[int, int]:
    """Quita los espacios de los bordes del tramo [start, end) de la línea."""
    while start < end and line[start] in " \t":
        start += 1
    while end > start and line[end - 1] in " \t":
        end -= 1
    return start, end


def _unquote(line: str, start: int, end: int) -> tuple[int, int, bool]:
    if end - start >= 2 and line[start] == '"' and line[end - 1] == '"':
        return start + 1, end - 1, True
    return start, end, False


# ---------------------------------------------------------------- dónde está el valor

def _find_ini(text: str, section: str, key: str) -> list[tuple[int, int, str]]:
    found, here = [], ""
    for offset, line in _lines(text):
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#", "//")):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            here = stripped[1:-1]
            continue
        name, sep, _ = line.partition("=")
        if not sep or here != section or name.strip().lstrip("+-!.") != key:
            continue
        start, end = _trim(line, len(name) + 1, len(line))
        found.append((offset + start, offset + end, "text"))
    return found


_CFG = re.compile(r'^(\s*(?:(?:seta|setu|sets|set)\s+)*"?)([\w.\-:/]+)("?\s*[=:\s]\s*)(.*)$', re.I)


def _find_cfg(text: str, section: str, key: str) -> list[tuple[int, int, str]]:
    found = []
    for offset, line in _lines(text):
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#", "//", "[")):
            continue
        match = _CFG.match(line)
        if not match or match.group(2) != key or section:
            continue
        start, end = _trim(line, match.start(4), len(line))
        start, end, _ = _unquote(line, start, end)
        found.append((offset + start, offset + end, "text"))
    return found


class _Json:
    """Recorre un JSON guardando dónde empieza y acaba cada valor suelto (no reordena ni reescribe nada)."""

    def __init__(self, text: str) -> None:
        self.text, self.pos, self.found = text, 0, []      # found: (ruta, inicio, fin, tipo)

    def _space(self) -> None:
        while self.pos < len(self.text) and self.text[self.pos] in " \t\r\n":
            self.pos += 1

    def _string(self) -> str:
        start = self.pos
        self.pos += 1
        while self.text[self.pos] != '"':
            self.pos += 2 if self.text[self.pos] == "\\" else 1
        self.pos += 1
        return json.loads(self.text[start:self.pos])

    def value(self, path: str) -> None:
        self._space()
        char = self.text[self.pos]
        if char == "{":
            self.pos += 1
            self._space()
            while self.text[self.pos] != "}":
                name = self._string()
                self._space()
                self.pos += 1                                # los dos puntos
                self.value(f"{path}.{name}" if path else str(name))
                self._space()
                if self.text[self.pos] == ",":
                    self.pos += 1
                    self._space()
            self.pos += 1
        elif char == "[":
            self.pos += 1
            index = 0
            self._space()
            while self.text[self.pos] != "]":
                self.value(f"{path}[{index}]")
                index += 1
                self._space()
                if self.text[self.pos] == ",":
                    self.pos += 1
                    self._space()
            self.pos += 1
        elif char == '"':
            start = self.pos
            self._string()
            self.found.append((path, start, self.pos, "string"))
        else:
            match = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null").match(self.text, self.pos)
            if not match:
                raise WriteError("JSON que no se puede recorrer")
            kind = "bool" if match.group() in ("true", "false") else "null" if match.group() == "null" else "number"
            self.found.append((path, match.start(), match.end(), kind))
            self.pos = match.end()


def _json_at(text: str, path: str):
    """El trozo del JSON en esa ruta («a.b[2].c»), o None."""
    try:
        node = json.loads(text)
    except ValueError:
        return None
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", path):
        try:
            node = node[int(part[1:-1])] if part.startswith("[") else node[part]
        except (KeyError, IndexError, TypeError):
            return None
    return node


def _find_json(text: str, section: str, key: str) -> list[tuple[int, int, str]]:
    text = annotated.json_view(text)
    walker = _Json(text)
    try:
        walker.value("")
    except (IndexError, ValueError) as exc:
        raise WriteError(f"JSON que no se puede recorrer: {exc}") from exc
    wanted = f"{section}.{key}" if section else key
    # Lista de opciones «nombre / valor»: el ajuste es el «value» de la opción que se llama así.
    node = _json_at(text, section)
    names = formats.schema.options(node)
    if names:
        if key not in names:
            return []
        index, field = names[key]
        wanted = f"{section}[{index}].{field}"
    # Un valor dentro de una lista de valores sueltos se lee como una sola entrada: esa no se escribe.
    return [(start, end, kind) for path, start, end, kind in walker.found if path == wanted]


_TOML_TABLE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")
_TOML_PAIR = re.compile(r'^(\s*)([A-Za-z0-9_\-]+|"[^"]*")(\s*=\s*)(.*)$')


def _find_toml(text: str, section: str, key: str) -> list[tuple[int, int, str]]:
    found, here, in_array = [], "", False
    for offset, line in _lines(text):
        stripped = line.strip()
        if stripped.startswith("[["):
            in_array = True                                  # tablas repetidas: no se escribe ahí
            continue
        table = _TOML_TABLE.match(line)
        if table:
            here, in_array = ".".join(part.strip().strip('"') for part in table.group(1).split(".")), False
            continue
        match = _TOML_PAIR.match(line)
        if not match or in_array or here != section or match.group(2).strip('"') != key:
            continue
        rest, start = match.group(4), match.start(4)
        if rest.startswith('"') and not rest.startswith('"""'):
            close = re.match(r'"(?:[^"\\]|\\.)*"', rest)
            if not close:
                continue
            found.append((offset + start, offset + start + close.end(), "string"))
        else:
            value = re.match(r"[^#\s]+", rest)
            if not value or value.group()[0] in "[{'":
                continue                                     # listas, tablas en línea y textos literales: no
            kind = "bool" if value.group() in ("true", "false") else "number"
            found.append((offset + start, offset + start + value.end(), kind))
    return found


_XML_TOKEN = re.compile(r"<!--.*?-->|<\?.*?\?>|<!\[CDATA\[.*?\]\]>|<(/?)([\w:.\-]+)((?:\s+[\w:.\-]+\s*=\s*(?:\"[^\"]*\"|'[^']*'))*)"
                        r"\s*(/?)>", re.S)
_XML_ATTR = re.compile(r"([\w:.\-]+)\s*=\s*(\"[^\"]*\"|'[^']*')")


def _find_xml(text: str, section: str, key: str) -> list[tuple[int, int, str]]:
    """Los mismos tres sitios que lee formats.read_xml: <x name= value=>, un atributo, o el texto de una hoja."""
    found, stack = [], []                # stack: [ruta, nombre(name/key/id), fin de la etiqueta, tiene hijos]
    for token in _XML_TOKEN.finditer(text):
        if token.group(2) is None:
            continue
        tag = token.group(2).split(":")[-1]
        if token.group(1):                                   # etiqueta de cierre
            if not stack:
                raise WriteError("XML mal cerrado")
            here, name, body, children = stack.pop()
            inner = text[body:token.start()]
            if not children and inner.strip() and "<" not in inner:
                parent, _, leaf = here.rpartition(".")
                if parent == section and (name or leaf) == key:
                    lead = len(inner) - len(inner.lstrip())
                    found.append((body + lead, body + len(inner.rstrip()), "xml"))
            continue
        if stack:
            stack[-1][3] = True
        here = f"{stack[-1][0]}.{tag}" if stack else tag
        attrs = {m.group(1).split(":")[-1]: (token.start(3) + m.start(2) + 1, token.start(3) + m.end(2) - 1)
                 for m in _XML_ATTR.finditer(token.group(3) or "")}
        name_span = next((attrs[a] for a in ("name", "key", "id") if a in attrs), None)
        name = text[name_span[0]:name_span[1]] if name_span else None
        if name is not None and "value" in attrs:
            if here == section and name == key:
                found.append((*attrs["value"], "xml"))
        elif here == section and key in attrs:
            found.append((*attrs[key], "xml"))
        if not token.group(4):
            stack.append([here, name, token.end(), False])
    return found


def _find_kv(text, section, key):
    return [(a, b, kind) for group, name, _, a, b, kind in formats.keyvalues.parse(text)
            if group == section and name == key]


def _find_yaml(text, section, key):
    return [(start, end, kind) for group, name, _, start, end, kind in annotated.yaml_pairs(text)
            if group == section and name == key]


_FINDERS = {"yaml": _find_yaml, "kv": _find_kv, "ini": _find_ini, "cfg": _find_cfg, "json": _find_json, "toml": _find_toml, "xml": _find_xml}


# ---------------------------------------------------------------- el cambio

def _encode_value(kind: str, old: str, target: str) -> str:
    """El texto que se pone en el archivo: del mismo tipo que el que había."""
    if _BAD.search(target):
        raise WriteError("el valor nuevo tiene saltos de línea")
    if kind.startswith("yaml_") and not annotated.valid_yaml(kind, target):
        raise WriteError("Valor no admitido para este ajuste.")
    if kind in ("kvquoted", "kvbare") and not formats.keyvalues.valid_target(target, kind):
        raise WriteError("Valor no admitido para este ajuste.")
    if kind == "string":
        return json.dumps(target, ensure_ascii=False)
    if kind == "bool":
        if target not in ("true", "false"):
            raise WriteError("ahí va un sí/no (true o false)")
        return target
    if kind == "number":
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", target):
            raise WriteError("ahí va un número")
        if "." in target and "." not in old and not re.search(r"[eE]", old):
            raise WriteError("ahí va un número entero")
        return target
    if kind == "null":
        raise WriteError("el valor actual está vacío (null): no se sabe de qué tipo es")
    if kind == "xml" and re.search(r"[<>&\"']", target):
        raise WriteError("el valor nuevo tiene caracteres que XML no admite sin cambiar más cosas")
    return target


def _entries(fmt: str, text: str) -> list[dict]:
    try:
        return formats.READERS[fmt](text)
    except formats.Unreadable as exc:
        raise WriteError(str(exc)) from exc


def get_value(raw: bytes, fmt: str, section: str, key: str) -> str | None:
    """El valor tal como lo da el lector de siempre, o None si la clave no está (o está repetida)."""
    try:
        text = formats.decode(packed.unpack(raw) if packed.kind(raw) else raw)
        rows = [e for e in _entries(fmt, text) if e["section"] == section and e["key"] == key]
    except (formats.Unreadable, WriteError, ValueError, RecursionError):
        return None
    return rows[0]["value"] if len(rows) == 1 else None


def set_value(raw: bytes, fmt: str, section: str, key: str, target: str) -> tuple[bytes, str]:
    """(bytes nuevos, valor que había). Lanza WriteError si no se puede hacer con seguridad."""
    if fmt not in FORMATS:
        raise WriteError(f"NEXUS no escribe archivos de formato «{fmt}»")
    if packed.kind(raw):
        try:
            plain = packed.unpack(raw)
            if fmt not in ("json", "xml") or packed.kind(plain):
                raise ValueError
            edited, previous = set_value(plain, fmt, section, key, target)
            return packed.repack(raw, edited), previous
        except ValueError as exc:
            raise WriteError("No se pudo validar el archivo comprimido.") from exc
    text, codec, bom = _decode(raw)
    before_rows = _entries(fmt, text)
    mine = [i for i, e in enumerate(before_rows) if e["section"] == section and e["key"] == key]
    if not mine:
        raise WriteError("El ajuste ya no está en el archivo")
    if len(mine) > 1:
        raise WriteError("El ajuste está repetido en el archivo: no se sabe cuál manda")
    if (levels := before_rows[mine[0]].get("slider")) and target not in levels:
        raise WriteError("Valor no admitido para este ajuste.")
    physical = before_rows[mine[0]].get("physical_key", key)
    spans = _FINDERS[fmt](text, section, physical)
    if len(spans) != 1:
        raise WriteError("No se encontró un único sitio donde está escrito ese valor")
    start, end, kind = spans[0]
    new_text = text[:start] + _encode_value(kind, text[start:end], target) + text[end:]
    after_rows = _entries(fmt, new_text)
    index = mine[0]
    same_others = len(after_rows) == len(before_rows) and all(
        a == b for i, (a, b) in enumerate(zip(before_rows, after_rows)) if i != index)
    wanted = after_rows[index] if len(after_rows) > index else {}
    if not same_others or wanted.get("section") != section or wanted.get("key") != key or wanted.get("value") != target:
        raise WriteError("El cambio tocaría algo más que ese valor: no se escribe")
    try:
        return bom + new_text.encode(codec), before_rows[index]["value"]
    except UnicodeEncodeError as exc:
        raise WriteError("el valor nuevo no cabe en la codificación del archivo") from exc
