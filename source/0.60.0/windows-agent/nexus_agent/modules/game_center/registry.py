"""Lector mínimo del registro de Windows para los escáneres de lanzadores. Solo lee.

Los escáneres lo reciben en el constructor: en el PC real es `WindowsRegistry` (sobre `winreg`) y
en las pruebas `FakeRegistry` (un diccionario), así ninguna prueba toca el registro de verdad.

`view` elige la vista del registro: 64, 32 o None (la del proceso). En un Windows de 64 bits los
programas de 32 bits escriben en la vista de 32 (`SOFTWARE\\WOW6432Node\\…` vista desde fuera), y
muchos lanzadores son de 32 bits: por eso `both_views()` mira las dos.
"""

from __future__ import annotations

import sys

HKLM, HKCU = "HKLM", "HKCU"
VIEWS = (64, 32)


class WindowsRegistry:
    """El registro de verdad. Lo que no existe o no se puede leer sale vacío, nunca como error."""

    def _open(self, hive: str, path: str, view: int | None):
        import winreg

        root = {HKLM: winreg.HKEY_LOCAL_MACHINE, HKCU: winreg.HKEY_CURRENT_USER}[hive]
        flag = {64: winreg.KEY_WOW64_64KEY, 32: winreg.KEY_WOW64_32KEY}.get(view, 0)
        return winreg.OpenKey(root, path, 0, winreg.KEY_READ | flag)

    def exists(self, hive: str, path: str, view: int | None = None) -> bool:
        if sys.platform != "win32":
            return False
        try:
            with self._open(hive, path, view):
                return True
        except OSError:
            return False

    def subkeys(self, hive: str, path: str, view: int | None = None) -> list[str]:
        if sys.platform != "win32":
            return []
        import winreg

        names: list[str] = []
        try:
            with self._open(hive, path, view) as key:
                while len(names) < 5000:
                    try:
                        names.append(winreg.EnumKey(key, len(names)))
                    except OSError:
                        break
        except OSError:
            return []
        return names

    def values(self, hive: str, path: str, view: int | None = None) -> dict[str, object]:
        if sys.platform != "win32":
            return {}
        import winreg

        found: dict[str, object] = {}
        try:
            with self._open(hive, path, view) as key:
                index = 0
                while index < 5000:
                    try:
                        name, value, kind = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    if kind == winreg.REG_EXPAND_SZ and isinstance(value, str):
                        value = winreg.ExpandEnvironmentStrings(value)
                    found[name] = value
        except OSError:
            return {}
        return found

    def value(self, hive: str, path: str, name: str, view: int | None = None):
        return _pick(self.values(hive, path, view), name)


class FakeRegistry:
    """Registro de prueba: {"HKLM\\\\SOFTWARE\\\\…\\\\Clave": {"valor": dato}}.

    Las rutas se escriben como se ven en el Editor del Registro de un Windows de 64 bits: lo de la
    vista de 32 bits va bajo `SOFTWARE\\WOW6432Node`. Mayúsculas y minúsculas dan igual.
    """

    def __init__(self, keys: dict[str, dict] | None = None) -> None:
        self.keys = {self._norm(path): dict(values) for path, values in (keys or {}).items()}
        self.names = {self._norm(path): path for path in (keys or {})}

    @staticmethod
    def _norm(path: str) -> str:
        return path.strip("\\").lower()

    def _full(self, hive: str, path: str, view: int | None) -> str:
        path = path.strip("\\")
        low = path.lower()
        if view == 32 and hive == HKLM and (low == "software" or low.startswith("software\\")) \
                and not low.startswith("software\\wow6432node"):
            path = "SOFTWARE\\WOW6432Node" + path[len("software"):]
        return self._norm(f"{hive}\\{path}")

    def exists(self, hive: str, path: str, view: int | None = None) -> bool:
        full = self._full(hive, path, view)
        return full in self.keys or any(key.startswith(full + "\\") for key in self.keys)

    def subkeys(self, hive: str, path: str, view: int | None = None) -> list[str]:
        full = self._full(hive, path, view)
        found: dict[str, str] = {}
        for key, original in self.names.items():
            if key.startswith(full + "\\"):
                child = original.strip("\\")[len(full) + 1:].split("\\")[0]
                found.setdefault(child.lower(), child)
        return list(found.values())

    def values(self, hive: str, path: str, view: int | None = None) -> dict[str, object]:
        return dict(self.keys.get(self._full(hive, path, view), {}))

    def value(self, hive: str, path: str, name: str, view: int | None = None):
        return _pick(self.values(hive, path, view), name)


def _pick(values: dict, name: str):
    """El valor con ese nombre, sin distinguir mayúsculas (como hace el registro)."""
    wanted = name.lower()
    return next((value for key, value in values.items() if key.lower() == wanted), None)


def both_views(registry, hive: str, path: str) -> list[tuple[int, list[str]]]:
    """[(vista, subclaves)] de una ruta en las dos vistas del registro; las vacías no salen."""
    found = []
    seen: set[tuple[str, ...]] = set()
    for view in VIEWS:
        names = registry.subkeys(hive, path, view)
        marker = tuple(sorted(name.lower() for name in names))
        if names and marker not in seen:          # una clave compartida se ve igual en las dos vistas
            seen.add(marker)
            found.append((view, names))
    return found


def text(value) -> str:
    """Un valor del registro como texto limpio («» si no es texto)."""
    return value.strip().strip('"').strip() if isinstance(value, str) else ""
