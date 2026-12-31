"""Ajustes de juegos de Unity en el registro de Windows (0.43): escribir UN valor, con copia y vuelta atrás.

Unity guarda sus preferencias (PlayerPrefs) en HKCU\\Software\\<empresa>\\<producto>. El camino es el mismo
que con los archivos:

- Copia antes: la primera vez se guardan TODOS los valores de esa clave en un archivo de NEXUS.
- Solo valores que ya existen, nunca se crea ni se borra ninguno, y con el mismo tipo que tenían.
- Se relee después de escribir: tiene que haber cambiado ese valor y ninguno más; si no, se deja como estaba.
- Restaurar devuelve cada valor guardado en la copia a lo que era, bit a bit.

Dos formas de ajuste:
- un número suelto (REG_DWORD de 4 bytes), sección «registro»;
- un ajuste dentro de un XML o JSON guardado entero en un valor binario (p. ej. Muck), sección
  «registro · <valor> · …»: se cambia solo ese trozo de texto con `writers.set_value`.

Los decimales de Unity (un REG_DWORD de 8 bytes) no se escriben. Nada fuera de HKCU\\Software.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from . import writers

PREFIX = "HKCU\\Software\\"
DWORD, BINARY, OTHER = "dword", "binary", "other"


class RegistryError(Exception):
    pass


def is_registry(path) -> bool:
    return str(path).upper().startswith(PREFIX.upper())


def _subkey(path) -> str:
    text = str(path)
    if not is_registry(text) or ".." in text or len(text.split("\\")) < 4:
        raise RegistryError("Esa clave no es de las preferencias de un juego en el registro del usuario.")
    return text[len("HKCU\\"):]


class WinregBackend:
    """El registro real de Windows. Las pruebas usan otro de mentira: nunca este."""

    def stamp(self, path):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _subkey(path), 0, winreg.KEY_QUERY_VALUE) as key:
            return winreg.QueryInfoKey(key)[2]

    def values(self, path) -> list[tuple[str, object, str]]:
        """(nombre, valor, tipo) de cada valor de la clave. Tipo: dword (4 bytes), binary u other."""
        import ctypes
        import winreg
        from ctypes import wintypes

        query = ctypes.windll.advapi32.RegQueryValueExW
        query.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
                          ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
        out = []
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _subkey(path)) as key:
                index = 0
                while index < 2000:
                    try:
                        name, value, kind = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    size = wintypes.DWORD(0)
                    query(int(key), name, None, None, None, ctypes.byref(size))
                    if kind == winreg.REG_DWORD and size.value == 4:
                        out.append((name, int(value), DWORD))
                    elif kind == winreg.REG_BINARY:
                        out.append((name, bytes(value or b""), BINARY))
                    else:
                        out.append((name, None, OTHER))       # p. ej. un decimal de Unity: no se toca
        except OSError as exc:
            raise RegistryError(f"No se pudo leer la clave del registro: {exc}")
        return out

    def set(self, path, name: str, value, kind: str) -> None:
        import winreg

        if kind not in (DWORD, BINARY):
            raise RegistryError("Tipo de valor no admitido.")
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _subkey(path), 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
                winreg.QueryValueEx(key, name)               # tiene que existir: nunca se crea
                winreg.SetValueEx(key, name, 0, winreg.REG_DWORD if kind == DWORD else winreg.REG_BINARY,
                                  int(value) if kind == DWORD else bytes(value))
        except OSError as exc:
            raise RegistryError(f"No se pudo escribir en el registro: {exc}")


BACKEND = WinregBackend() if sys.platform == "win32" else None


def _backend():
    if BACKEND is None:
        raise RegistryError("El registro de Windows no está disponible.")
    return BACKEND


def last_change(path):
    """FILETIME de la clave PlayerPrefs ya validada. No leer todos los valores en cada tick."""
    try:
        return _backend().stamp(path)
    except (OSError, RegistryError, AttributeError):
        return None


def player_entries(path):
    from . import discovery
    try:
        return discovery.registry_entries(_backend().values(path))
    except (OSError, RegistryError):
        return []


def _clean(name: str) -> str:
    return re.sub(r"_h\d+$", "", name)                       # Unity añade un sufijo _h<hash>


def _body(raw: bytes) -> tuple[bytes, bytes, str | None]:
    """(texto, ceros del final, formato) de un valor binario con un XML o JSON dentro."""
    body = raw.rstrip(b"\x00")
    stripped = body.decode("utf-8", "replace").lstrip("﻿ \r\n\t")
    fmt = "xml" if stripped.startswith("<") else "json" if stripped[:1] in ("{", "[") else None
    return body, raw[len(body):], fmt


def _locate(values, section: str, key: str):
    """El valor del registro donde vive ese ajuste: (nombre real, valor, tipo, sección dentro del texto)."""
    parts = section.split(" · ")
    if parts[0] != "registro":
        raise RegistryError("Ese ajuste no es del registro.")
    wanted = key if len(parts) == 1 else parts[1]
    found = [(name, value, kind) for name, value, kind in values if _clean(name) == wanted]
    if not found:
        raise RegistryError("El ajuste ya no está en el registro")
    if len(found) > 1:
        raise RegistryError("El ajuste está repetido en el registro: no se toca")
    name, value, kind = found[0]
    return name, value, kind, (None if len(parts) == 1 else " · ".join(parts[2:]))


def _read(values, section: str, key: str) -> str | None:
    name, value, kind, inner = _locate(values, section, key)
    if inner is None:
        if kind == DWORD:
            return str(value)
        if kind == BINARY:
            return bytes(value).rstrip(b"\x00").decode("utf-8", "replace")
        return None
    if kind != BINARY:
        return None
    body, _, fmt = _body(bytes(value))
    return writers.get_value(body, fmt, inner, key) if fmt else None


def read_value(path, section: str, key: str) -> str | None:
    try:
        return _read(_backend().values(path), section, key)
    except (RegistryError, writers.WriteError):
        return None


def _snapshot(values) -> list[dict]:
    return [{"name": name, "kind": kind, "value": value if kind == DWORD else bytes(value).hex()}
            for name, value, kind in values if kind in (DWORD, BINARY)]


def write_one(path, section: str, key: str, target: str, backup: Path | None) -> dict:
    """Cambia un solo ajuste. `backup`: archivo de NEXUS donde va la copia de la clave (solo la primera vez)."""
    backend = _backend()
    before_values = backend.values(path)
    name, value, kind, inner = _locate(before_values, section, key)
    target = str(target)
    if inner is None:
        if kind != DWORD:
            raise RegistryError("Ese valor del registro no es un número entero: no se escribe.")
        if not re.fullmatch(r"\d{1,10}", target) or int(target) > 0xFFFFFFFF:
            raise RegistryError("Ahí va un número entero.")
        before, new = str(value), int(target)
    else:
        if kind != BINARY:
            raise RegistryError("Ese valor del registro no guarda texto: no se escribe.")
        body, tail, fmt = _body(bytes(value))
        if fmt is None:
            raise RegistryError("Ese valor del registro no es un XML ni un JSON: no se escribe.")
        try:
            changed, before = writers.set_value(body, fmt, inner, key, target)
        except writers.WriteError as exc:
            raise RegistryError(str(exc))
        new = changed + tail
    if backup is not None and Path(backup).is_absolute() and not Path(backup).is_file():
        Path(backup).parent.mkdir(parents=True, exist_ok=True)      # solo el original: no se pisa después
        Path(backup).write_text(json.dumps({"registry": str(path), "values": _snapshot(before_values)}),
                                encoding="utf-8")
    backend.set(path, name, new, kind)
    after = backend.values(path)
    expected = [(n, new if n == name else v, k) for n, v, k in before_values]
    if after != expected or _read(after, section, key) != target:
        backend.set(path, name, value, kind)                 # algo no cuadra: se deja como estaba
        raise RegistryError("El registro no quedó como se esperaba; se ha dejado como estaba")
    return {"before": before}


def restore(backup: Path, path) -> list[str]:
    """Devuelve cada valor de la copia a lo que era. Lo que el juego haya añadido después no se toca.
    Devuelve los nombres que hubo que cambiar; lanza RegistryError si algo no quedó exacto."""
    try:
        saved = json.loads(Path(backup).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RegistryError(f"La copia del registro no se puede leer: {exc}")
    if str(saved.get("registry")).lower() != str(path).lower():
        raise RegistryError("La copia no es de esa clave del registro.")
    backend = _backend()
    current = {name: (value, kind) for name, value, kind in backend.values(path)}
    changed = []
    for item in saved["values"]:
        value = item["value"] if item["kind"] == DWORD else bytes.fromhex(item["value"])
        if item["name"] not in current:
            continue                                         # el juego lo borró: NEXUS no crea valores
        if current[item["name"]] != (value, item["kind"]):
            backend.set(path, item["name"], value, item["kind"])
            changed.append(item["name"])
    now = {name: (value, kind) for name, value, kind in backend.values(path)}
    for item in saved["values"]:
        value = item["value"] if item["kind"] == DWORD else bytes.fromhex(item["value"])
        if item["name"] in now and now[item["name"]] != (value, item["kind"]):
            raise RegistryError("El registro no quedó como en la copia.")
    return changed


def is_backup(backup: Path) -> bool:
    try:
        head = Path(backup).read_bytes()[:16]
    except OSError:
        return False
    return head.startswith(b'{"registry":')
