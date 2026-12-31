"""Preferencias gráficas de Windows por aplicación. Solo lectura en esta fase.

Windows guarda, por ejecutable, lo que se elige en Configuración › Pantalla ›
Gráficos, en HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences: una cadena
«Clave=valor;Clave=valor;». No hace falta ser administrador para leerla.

Lo único que NEXUS escribe aquí son las claves de `WRITABLE`: `GpuPreference` (la
tarjeta gráfica por aplicación) y, desde la 0.40, las otras tres opciones que
Windows ofrece por juego en esa misma pantalla (`SwapEffectUpgradeEnable`,
`VRROptimizeEnable` y `AutoHDREnable`). El resto de la cadena se conserva tal
cual, y se guarda la cadena anterior para restaurarla.

Los ajustes globales (Modo de juego, programación de GPU por hardware) afectan
a todo el sistema: se muestran, pero NEXUS no los cambia.
"""

from __future__ import annotations

import sys

KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
MEANINGS = {
    "GpuPreference": ("Tarjeta gráfica preferida",
                      {"0": "La decide Windows", "1": "Ahorro de energía", "2": "Alto rendimiento"}),
    "AutoHDREnable": ("HDR automático", None),
    "SwapEffectUpgradeEnable": ("Optimizaciones para juegos en ventana", {"0": "No", "1": "Sí"}),
    "VRROptimizeEnable": ("Frecuencia de actualización variable", {"0": "No", "1": "Sí"}),
    "AppStatus": ("Estado interno de Windows para esta app", None),
}


def parse(value: str) -> dict[str, str]:
    result = {}
    for part in str(value).split(";"):
        name, sep, data = part.partition("=")
        if sep and name.strip():
            result[name.strip()] = data.strip()
    return result


def _read_values() -> dict[str, str] | None:
    if sys.platform != "win32":
        return None
    import winreg

    values: dict[str, str] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            index = 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                values[name] = str(value)
    except OSError:
        return {}
    return values


def _global_flags() -> list[dict]:
    if sys.platform != "win32":
        return []
    import winreg

    flags = []
    for root, sub, name, label, meanings in (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\GameBar", "AutoGameModeEnabled", "Modo de juego",
         {0: "Desactivado", 1: "Activado"}),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode",
         "Programación de GPU acelerada por hardware", {1: "Desactivada", 2: "Activada"}),
    ):
        try:
            with winreg.OpenKey(root, sub) as key:
                value = winreg.QueryValueEx(key, name)[0]
            flags.append({"label": label, "value": value, "text": meanings.get(value, str(value))})
        except OSError:
            flags.append({"label": label, "value": None, "text": "Sin dato (Windows usa su valor por defecto)"})
    return flags


def read(executables: list[str], reader=_read_values, global_reader=_global_flags) -> dict:
    """Preferencias de Windows para los ejecutables de un juego (rutas completas)."""
    values = reader()
    if values is None:
        return {"available": False, "reason": "Solo disponible en Windows"}
    wanted = {path.lower(): path for path in executables}
    names = {path.replace("/", "\\").rsplit("\\", 1)[-1].lower() for path in executables}
    entry = None
    for name, value in values.items():
        lowered = name.lower()
        if lowered in wanted or lowered.rsplit("\\", 1)[-1] in names:
            parsed = parse(value)
            entry = {
                "executable": name,
                "settings": [{"key": key, "label": MEANINGS.get(key, (key, None))[0], "value": data,
                              "text": ((MEANINGS.get(key, (key, None))[1] or {}).get(data, data))}
                             for key, data in parsed.items()],
            }
            break
    defaults = parse(values.get("DirectXUserGlobalSettings", ""))
    return {
        "available": True,
        "has_entry": entry is not None,
        "entry": entry,
        "user_defaults": [{"key": key, "label": MEANINGS.get(key, (key, None))[0], "value": data,
                           "text": ((MEANINGS.get(key, (key, None))[1] or {}).get(data, data))}
                          for key, data in defaults.items()],
        "system": global_reader(),
        "note": ("Sin entrada propia: Windows aplica a este juego sus valores generales."
                 if entry is None else ""),
    }


def _write_value(name: str, value: str | None) -> None:
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as key:
        if value is None:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _entry_name(executable: str, values: dict[str, str]) -> str:
    """Nombre con el que Windows guarda este ejecutable (su ruta completa)."""
    for name in values:
        if name.lower() == executable.lower():
            return name
    return executable


# Lo que NEXUS puede escribir en la cadena de un juego: clave -> valores admitidos («0» no, «1» sí).
WRITABLE = {
    "GpuPreference": ("0", "1", "2"),
    "SwapEffectUpgradeEnable": ("0", "1"),      # optimizaciones para juegos en ventana
    "VRROptimizeEnable": ("0", "1"),            # frecuencia de actualización variable
    "AutoHDREnable": ("0", "1"),                # HDR automático: solo se ofrece con una pantalla HDR
}
# Categoría de cada ajuste nuevo en «Lo que NEXUS no toca» y en la tabla de optimización.
CATEGORIES = {"SwapEffectUpgradeEnable": "Optimizaciones de ventana", "VRROptimizeEnable": "Frecuencia variable",
              "AutoHDREnable": "HDR automático"}
YES_NO = {"0": "No", "1": "Sí"}


def is_on(key: str, value) -> bool | None:
    """¿Está activada esa opción? None si no está en la cadena (la decide Windows).

    Windows guarda AutoHDREnable por aplicación como un número con más bits (p. ej. 2097): la opción
    está activada si el último bit está a 1.
    """
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    if key == "AutoHDREnable" and text.isdigit():
        return bool(int(text) & 1)
    return text == "1"


def _merged(key: str, current: str | None, wanted: str) -> str:
    """El valor que se escribe. En AutoHDREnable se conservan los demás bits que puso Windows."""
    if key == "AutoHDREnable" and current and current.strip().isdigit() and int(current) > 1:
        number = int(current)
        return str(number | 1 if wanted == "1" else number & ~1)
    return wanted


def set_values(executable: str, wanted: dict, reader=_read_values, writer=_write_value) -> dict:
    """Cambia una o varias claves de la cadena de un juego y conserva el resto tal cual.

    `wanted` es {clave: "0"/"1"/… o None para quitarla}. Devuelve la cadena anterior para restaurar.
    """
    for key, value in wanted.items():
        if key not in WRITABLE or (value is not None and str(value) not in WRITABLE[key]):
            raise ValueError("Preferencia no admitida")
    values = reader() or {}
    name = _entry_name(executable, values)
    before = values.get(name)
    parsed = parse(before or "")
    for key, value in wanted.items():
        if value is None:
            parsed.pop(key, None)
        else:
            parsed[key] = _merged(key, parsed.get(key), str(value))
    text = "".join(f"{key}={value};" for key, value in parsed.items())
    writer(name, text or None)                 # sin ninguna clave, la entrada se quita
    after = (reader() or {}).get(name, "")
    read_back = parse(after)
    confirmed = all((key not in read_back) if value is None else
                    (read_back.get(key) == str(value) if key == "GpuPreference"
                     else is_on(key, read_back.get(key)) == (str(value) == "1"))
                    for key, value in wanted.items())
    return {"executable": name, "before": before, "after": after, "confirmed": confirmed}


def set_gpu_preference(executable: str, preference: int, reader=_read_values, writer=_write_value) -> dict:
    """Fija la tarjeta gráfica preferida de un juego. Devuelve la cadena anterior para restaurar."""
    if preference not in (0, 1, 2):
        raise ValueError("Preferencia no admitida")
    return set_values(executable, {"GpuPreference": str(preference)}, reader, writer)


def restore_value(executable: str, key: str, original: str | None, reader=_read_values,
                  writer=_write_value) -> dict:
    """Devuelve UNA clave de la cadena de un juego al valor que tenía (o la quita si no estaba)."""
    values = reader() or {}
    name = _entry_name(executable, values)
    parsed = parse(values.get(name) or "")
    changed = parsed.get(key) != original
    if original is None:
        parsed.pop(key, None)
    else:
        parsed[key] = str(original)
    text = "".join(f"{k}={v};" for k, v in parsed.items())
    writer(name, text or None)
    after = (reader() or {}).get(name)
    return {"executable": name, "after": after, "changed": changed,
            "restored": parse(after or "").get(key) == original}


def restore_entry(executable: str, before: str | None, reader=_read_values, writer=_write_value) -> dict:
    """Devuelve la entrada de un juego a la cadena que tenía (o la quita si no existía)."""
    writer(executable, before)
    return {"executable": executable, "restored": (reader() or {}).get(executable) == before}
