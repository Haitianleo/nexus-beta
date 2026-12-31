"""Lector de guardados de Unreal Engine (formato GVAS), solo lectura.

Muchos juegos de Unreal no guardan sus ajustes reales en GameUserSettings.ini
sino en un objeto «SaveGame» serializado (.sav con cabecera GVAS). El formato es
el de serialización de propiedades del motor, público en su código fuente.

Este lector no recorre el archivo confiando en que todo encaje: busca cada
etiqueta de propiedad por su forma (nombre + tipo «…Property»), la interpreta
con los dos diseños de etiqueta conocidos (UE 5.4+ y el anterior) y solo acepta
el resultado si el tamaño declarado coincide exactamente con lo leído. Lo que
no valida se descarta: nunca se adivina un valor.

De cada valor se guarda su posición y longitud en el archivo, que es lo que
hará falta para poder escribirlo algún día sin tocar nada más.
"""

from __future__ import annotations

import re
import struct

MAGIC = b"GVAS"
_TAG = re.compile(rb"([\x01-\xff]\x00\x00\x00)([\x20-\x7e]{1,96})\x00([\x05-\x40]\x00\x00\x00)([A-Za-z0-9]{2,40}Property)\x00")
SCALARS = {"BoolProperty", "FloatProperty", "DoubleProperty", "IntProperty", "UInt32Property", "Int64Property",
           "UInt64Property", "ByteProperty", "StrProperty", "NameProperty", "EnumProperty", "Int8Property",
           "Int16Property", "UInt16Property"}
MAX_ENTRIES = 4096


class _Reader:
    def __init__(self, raw: bytes, pos: int) -> None:
        self.raw, self.pos = raw, pos

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > len(self.raw):
            raise ValueError("fuera del archivo")
        data = self.raw[self.pos:self.pos + count]
        self.pos += count
        return data

    def i32(self) -> int:
        return struct.unpack("<i", self.take(4))[0]

    def u8(self) -> int:
        return self.take(1)[0]

    def string(self) -> str:
        length = self.i32()
        if length == 0:
            return ""
        if length < 0:                       # UTF-16
            data = self.take(-length * 2)
            return data[:-2].decode("utf-16-le")
        if length > 4096:
            raise ValueError("cadena demasiado larga")
        data = self.take(length)
        if data[-1:] != b"\x00":
            raise ValueError("cadena sin terminar")
        return data[:-1].decode("utf-8", "replace")


def _value(reader: _Reader, kind: str, in_container: bool = True) -> tuple[str, int, int]:
    """(texto, posición, longitud) de un valor del tipo dado."""
    start = reader.pos
    if kind == "BoolProperty":
        text = "True" if reader.u8() else "False"
    elif kind in ("ByteProperty", "Int8Property"):
        text = str(reader.u8())
    elif kind in ("Int16Property", "UInt16Property"):
        text = str(struct.unpack("<h" if kind[0] == "I" else "<H", reader.take(2))[0])
    elif kind in ("IntProperty", "UInt32Property"):
        text = str(struct.unpack("<i" if kind[0] == "I" else "<I", reader.take(4))[0])
    elif kind in ("Int64Property", "UInt64Property"):
        text = str(struct.unpack("<q" if kind[0] == "I" else "<Q", reader.take(8))[0])
    elif kind == "FloatProperty":
        text = f"{struct.unpack('<f', reader.take(4))[0]:.6g}"
    elif kind == "DoubleProperty":
        text = f"{struct.unpack('<d', reader.take(8))[0]:.10g}"
    elif kind in ("StrProperty", "NameProperty", "EnumProperty"):
        text = reader.string()
    else:
        raise ValueError(f"tipo no admitido: {kind}")
    return text, start, reader.pos - start


def _entries(reader: _Reader, name: str, kind: str, inner: list[str], size: int) -> list[dict]:
    """Valores de una propiedad cuyos datos empiezan en reader.pos y ocupan `size` bytes."""
    begin = reader.pos
    out: list[dict] = []
    if kind == "MapProperty":
        if len(inner) != 2 or inner[0] not in ("NameProperty", "StrProperty", "IntProperty", "EnumProperty") \
                or inner[1] not in SCALARS:
            raise ValueError("mapa de tipos no admitidos")
        if reader.i32() != 0:                 # claves a eliminar: en un guardado completo siempre 0
            raise ValueError("mapa parcial")
        count = reader.i32()
        if not 0 <= count <= MAX_ENTRIES:
            raise ValueError("recuento imposible")
        for _ in range(count):
            key, _, _ = _value(reader, inner[0])
            text, pos, length = _value(reader, inner[1])
            out.append({"section": name, "key": key, "value": text, "type": inner[1], "offset": pos, "length": length})
    elif kind in SCALARS:
        text, pos, length = _value(reader, kind, in_container=False)
        out.append({"section": "", "key": name, "value": text, "type": kind, "offset": pos, "length": length})
    else:
        raise ValueError("tipo no admitido")
    if reader.pos - begin != size:
        raise ValueError("el tamaño declarado no coincide")
    return out


def _parse_new(raw: bytes, pos: int, name: str, kind: str) -> list[dict]:
    """Etiqueta de UE 5.4 en adelante: tipo con sus parámetros, tamaño, marcas."""
    reader = _Reader(raw, pos)

    def type_params() -> list[str]:
        count = reader.i32()
        if not 0 <= count <= 4:
            raise ValueError("parámetros imposibles")
        names = []
        for _ in range(count):
            names.append(reader.string())
            type_params()                     # parámetros anidados: se saltan
        return names

    inner = type_params()
    size = reader.i32()
    flags = reader.u8()
    if size < 0 or size > len(raw) or flags > 0x1F:
        raise ValueError("cabecera imposible")
    if kind == "BoolProperty":                # el valor va en las marcas, sin datos
        if size != 0:
            raise ValueError("booleano con datos")
        return [{"section": "", "key": name, "value": "True" if flags & 0x10 else "False", "type": kind,
                 "offset": reader.pos - 1, "length": 1}]
    return _entries(reader, name, kind, inner, size)


def _parse_old(raw: bytes, pos: int, name: str, kind: str) -> list[dict]:
    """Etiqueta anterior a UE 5.4: tamaño, índice, tipos internos y un byte de GUID."""
    reader = _Reader(raw, pos)
    size = reader.i32()
    index = reader.i32()
    if size < 0 or size > len(raw) or index != 0:
        raise ValueError("cabecera imposible")
    if kind == "BoolProperty":
        value = reader.u8()
        if reader.u8() != 0 or size != 0:
            raise ValueError("booleano imposible")
        return [{"section": "", "key": name, "value": "True" if value else "False", "type": kind,
                 "offset": reader.pos - 2, "length": 1}]
    inner: list[str] = []
    if kind == "MapProperty":
        inner = [reader.string(), reader.string()]
    elif kind in ("ByteProperty", "EnumProperty"):
        reader.string()                       # nombre del enumerado
    if reader.u8() != 0:                      # con GUID de propiedad: no se interpreta
        raise ValueError("propiedad con GUID")
    if kind == "ByteProperty" and size != 1:
        kind = "EnumProperty"                 # byte que en realidad guarda el nombre del valor
    return _entries(reader, name, kind, inner, size)


def read(raw: bytes) -> dict:
    """{'entries', 'engine', 'save_class', 'skipped'} de un guardado GVAS."""
    if not raw.startswith(MAGIC):
        raise ValueError("no es un guardado de Unreal")
    engine = re.search(rb"UE[45]\x00", raw[:64])
    save_class = re.search(rb"/Script/[\x20-\x7e]{3,120}", raw)
    entries: list[dict] = []
    skipped: list[str] = []
    covered = 0
    for match in _TAG.finditer(raw):
        if match.start() < covered:           # dentro de los datos de una propiedad ya leída
            continue
        name_len, type_len = struct.unpack("<i", match.group(1))[0], struct.unpack("<i", match.group(3))[0]
        name, kind = match.group(2).decode("ascii"), match.group(4).decode("ascii")
        if name_len != len(name) + 1 or type_len != len(kind) + 1:
            continue
        found = None
        for parser in (_parse_new, _parse_old):
            try:
                found = parser(raw, match.end(), name, kind)
                break
            except (ValueError, struct.error, UnicodeDecodeError):
                continue
        if found is None:
            skipped.append(f"{name} ({kind})")
            continue
        entries.extend(found)
        if found:
            covered = max(covered, max(e["offset"] + e["length"] for e in found))
    return {
        "entries": entries,
        "engine": engine.group(0)[:-1].decode() if engine else None,
        "save_class": save_class.group(0).decode("ascii", "replace") if save_class else None,
        "skipped": skipped,
    }


# ---------------------------------------------------------------- escritura en el sitio


class WriteError(ValueError):
    """El valor no se puede escribir sin tocar el resto del archivo."""


def encode(kind: str, text: str, length: int) -> bytes:
    """Bytes de un valor nuevo que ocupan EXACTAMENTE lo mismo que el anterior."""
    try:
        if kind == "BoolProperty":
            if text not in ("True", "False"):
                raise WriteError("un interruptor solo admite True o False")
            data = b"\x01" if text == "True" else b"\x00"
        elif kind == "FloatProperty":
            data = struct.pack("<f", float(text))
        elif kind == "DoubleProperty":
            data = struct.pack("<d", float(text))
        elif kind == "IntProperty":
            data = struct.pack("<i", int(text))
        elif kind == "Int64Property":
            data = struct.pack("<q", int(text))
        elif kind in ("ByteProperty", "Int8Property"):
            data = struct.pack("<B", int(text))
        elif kind == "StrProperty":
            body = text.encode("ascii")
            if not body or any(not 32 <= b < 127 for b in body):
                raise WriteError("texto no admitido")
            data = struct.pack("<i", len(body) + 1) + body + b"\x00"
        else:
            raise WriteError(f"tipo que NEXUS no escribe: {kind}")
    except (ValueError, struct.error, UnicodeEncodeError) as exc:
        if isinstance(exc, WriteError):
            raise
        raise WriteError(f"valor no válido para {kind}") from exc
    if len(data) != length:
        raise WriteError("el valor nuevo no ocupa lo mismo que el actual: cambiaría la estructura del archivo")
    return data


def can_write(kind: str, current: str, text: str) -> bool:
    """¿Se puede poner `text` donde ahora está `current` sin cambiar el tamaño?"""
    try:
        length = len(encode(kind, current, len(encode_free(kind, current))))
        encode(kind, text, length)
    except WriteError:
        return False
    if kind == "StrProperty" and current.isdigit() != text.isdigit():
        return False                          # un número no se cambia por una palabra ni al revés
    return True


def encode_free(kind: str, text: str) -> bytes:
    if kind == "StrProperty":
        return struct.pack("<i", len(text) + 1) + text.encode("ascii", "replace") + b"\x00"
    sizes = {"BoolProperty": 1, "FloatProperty": 4, "DoubleProperty": 8, "IntProperty": 4, "Int64Property": 8,
             "ByteProperty": 1, "Int8Property": 1}
    if kind not in sizes:
        raise WriteError(f"tipo que NEXUS no escribe: {kind}")
    return b"\x00" * sizes[kind]


def set_value(raw: bytes, section: str, key: str, text: str) -> tuple[bytes, str]:
    """Copia del guardado con UN valor cambiado en el sitio; devuelve (bytes nuevos, valor anterior).

    Se comprueba releyendo que todo lo demás quedó idéntico. Si algo no cuadra, error y no se escribe.
    """
    before = read(raw)["entries"]
    matches = [e for e in before if e["section"] == section and e["key"] == key]
    if len(matches) != 1:
        raise WriteError("el ajuste no está en el guardado (o está repetido)")
    entry = matches[0]
    data = encode(entry["type"], text, entry["length"])
    changed = raw[:entry["offset"]] + data + raw[entry["offset"] + entry["length"]:]
    after = read(changed)["entries"]
    if len(changed) != len(raw) or len(after) != len(before):
        raise WriteError("el guardado no se relee igual tras el cambio")
    for old, new in zip(before, after):
        same_place = (old["section"], old["key"], old["offset"], old["length"]) == \
                     (new["section"], new["key"], new["offset"], new["length"])
        if not same_place or (old is not entry and old["value"] != new["value"]):
            raise WriteError("el cambio alteró otros valores del guardado")
    return changed, entry["value"]


def get_value(raw: bytes, section: str, key: str) -> str | None:
    for entry in read(raw)["entries"]:
        if entry["section"] == section and entry["key"] == key:
            return entry["value"]
    return None
