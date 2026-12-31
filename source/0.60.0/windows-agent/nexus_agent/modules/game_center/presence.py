"""¿Está el juego realmente en pantalla? ¿Está Windows silenciando los avisos?

Lo usa la transmisión para no enviar imagen hasta que el juego ocupa la pantalla
y para tapar la imagen en el iPhone si el juego pierde el foco o se cierra.
Solo se consulta el estado; no se mueve ni se modifica ninguna ventana.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

# Valores de SHQueryUserNotificationState (API documentada de Windows).
NOTIFICATION_STATES = {
    1: ("not_present", True, "No hay sesión activa en pantalla"),
    2: ("busy", True, "Hay una aplicación a pantalla completa: Windows no muestra avisos"),
    3: ("fullscreen_game", True, "Hay un juego a pantalla completa: Windows no muestra avisos"),
    4: ("presentation", True, "Modo presentación: Windows no muestra avisos"),
    5: ("accepting", False, "Windows mostraría avisos emergentes ahora mismo"),
    6: ("quiet_time", True, "Windows está en un periodo sin avisos"),
    7: ("app", False, "Hay una aplicación de la Tienda en primer plano"),
}
COVER_RATIO = 0.92  # parte del monitor que debe ocupar la ventana para darla por "a pantalla completa"


def notification_state() -> dict:
    """Si Windows está suprimiendo ahora los avisos emergentes. Solo lectura."""
    if sys.platform != "win32":
        return {"state": "unknown", "suppressed": None, "detail": "Solo disponible en Windows"}
    value = ctypes.c_int(0)
    try:
        result = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(value))
    except (OSError, AttributeError):
        result = -1
    if result != 0 or value.value not in NOTIFICATION_STATES:
        return {"state": "unknown", "suppressed": None, "detail": "Windows no informó del estado"}
    name, suppressed, detail = NOTIFICATION_STATES[value.value]
    return {"state": name, "suppressed": suppressed, "detail": detail}


def _windows_of(pids: set[int]) -> list[dict]:
    """Ventanas visibles de nivel superior de esos procesos, con su tamaño y monitor."""
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    foreground = user32.GetForegroundWindow()
    found: list[dict] = []

    class MonitorInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(handle, _):
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        if pid.value not in pids or not user32.IsWindowVisible(handle) or user32.IsIconic(handle):
            return True
        cloaked = ctypes.c_int(0)  # ventanas que existen pero Windows no dibuja
        dwmapi.DwmGetWindowAttribute(handle, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value:
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(handle, ctypes.byref(rect))
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if width <= 0 or height <= 0:
            return True
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(MonitorInfo)
        monitor = user32.MonitorFromWindow(handle, 2)  # el monitor más cercano
        user32.GetMonitorInfoW(monitor, ctypes.byref(info))
        screen = info.rcMonitor
        screen_area = max(1, (screen.right - screen.left) * (screen.bottom - screen.top))
        overlap_w = max(0, min(rect.right, screen.right) - max(rect.left, screen.left))
        overlap_h = max(0, min(rect.bottom, screen.bottom) - max(rect.top, screen.top))
        found.append({
            "pid": pid.value, "width": width, "height": height,
            "coverage": overlap_w * overlap_h / screen_area,
            "foreground": handle == foreground,
        })
        return True

    user32.EnumWindows(visit, 0)
    return found


def presence(pids: set[int], windows=None, shared: bool = False) -> dict:
    """Resumen de la presencia en pantalla de un juego a partir de sus procesos.

    `shared`: el juego tiene una pantalla para él (modo TV) y el usuario sigue
    usando el PC en otra, así que basta con que ocupe su pantalla; no se le
    exige el foco."""
    if not pids:
        return {"running": False, "window": False, "foreground": False, "fullscreen": False,
                "ready": False}
    if windows is None:
        windows = _windows_of(pids) if sys.platform == "win32" else []
    main = max(windows, key=lambda w: w["coverage"], default=None)
    foreground = any(w["foreground"] for w in windows)
    fullscreen = bool(main and main["coverage"] >= COVER_RATIO)
    return {
        "running": True,
        "window": main is not None,
        "foreground": foreground,
        "fullscreen": fullscreen,
        # Listo para transmitir: su ventana ocupa la pantalla y tiene el foco, así
        # que lo que se capture será el juego y no el escritorio.
        "ready": bool(main and fullscreen and (shared or main["foreground"])),
    }
