"""Mandos conectados al PC.

- XInput (xinput1_4.dll, API documentada de Windows): estado, batería y tipo de
  los hasta cuatro mandos que ven los juegos.
- PnP (Get-PnpDevice): qué mandos Xbox físicos hay y si van por Bluetooth o USB.

XInput no distingue un mando físico de uno virtual (Steam Input, el mando que
crea Sunshine al transmitir, etc.); por eso se comparan ambas fuentes para
avisar de posibles entradas duplicadas.
"""

from __future__ import annotations

import ctypes
import json
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes

MAX_CONTROLLERS = 4
ERROR_SUCCESS = 0
BUTTONS = {
    0x0001: "dpad_up", 0x0002: "dpad_down", 0x0004: "dpad_left", 0x0008: "dpad_right",
    0x0010: "menu", 0x0020: "view", 0x0040: "left_stick", 0x0080: "right_stick",
    0x0100: "lb", 0x0200: "rb", 0x1000: "a", 0x2000: "b", 0x4000: "x", 0x8000: "y",
}
BATTERY_TYPES = {0: None, 1: "cable", 2: "pilas alcalinas", 3: "batería recargable"}
BATTERY_LEVELS = {0: "vacía", 1: "baja", 2: "media", 3: "llena"}
SUBTYPES = {1: "gamepad", 2: "volante", 3: "arcade stick", 4: "flight stick", 8: "guitarra"}
CAPS_WIRELESS = 0x0002
# Identificadores USB/Bluetooth de Microsoft (VID 045E) para mandos Xbox.
XBOX_MODELS = {
    "0B12": "Xbox Series X|S", "0B13": "Xbox Series X|S",
    "02EA": "Xbox One S", "02FD": "Xbox One S", "0B20": "Xbox One S",
    "0B00": "Xbox Elite Series 2", "0B05": "Xbox Elite Series 2", "0B22": "Xbox Elite Series 2",
}


class _Gamepad(ctypes.Structure):
    _fields_ = [
        ("wButtons", wintypes.WORD),
        ("bLeftTrigger", ctypes.c_ubyte),
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class _State(ctypes.Structure):
    _fields_ = [("dwPacketNumber", wintypes.DWORD), ("Gamepad", _Gamepad)]


class _Battery(ctypes.Structure):
    _fields_ = [("BatteryType", ctypes.c_ubyte), ("BatteryLevel", ctypes.c_ubyte)]


class _Capabilities(ctypes.Structure):
    _fields_ = [
        ("Type", ctypes.c_ubyte),
        ("SubType", ctypes.c_ubyte),
        ("Flags", wintypes.WORD),
        ("Gamepad", _Gamepad),
        ("wLeftMotorSpeed", wintypes.WORD),
        ("wRightMotorSpeed", wintypes.WORD),
    ]


def decode_buttons(mask: int) -> list[str]:
    return [name for bit, name in BUTTONS.items() if mask & bit]


def _axis(value: int) -> float:
    return round(max(-1.0, value / 32767), 3)


SAMPLE_SECONDS = 0.008  # 125 muestras por segundo mientras alguien consulta
IDLE_SECONDS = 3.0  # sin consultas en este tiempo, el muestreo se detiene


class XInputBackend:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("XInput solo existe en Windows")
        self._dll = ctypes.WinDLL("xinput1_4")
        self._lock = threading.Lock()
        self._latched: dict[int, set[str]] = {}
        self._last_request = 0.0
        self._sampler: threading.Thread | None = None

    def _raw_buttons(self, slot: int) -> list[str] | None:
        state = _State()
        if self._dll.XInputGetState(slot, ctypes.byref(state)) != ERROR_SUCCESS:
            return None
        return decode_buttons(state.Gamepad.wButtons)

    def _sample(self) -> None:
        """Mientras haya consultas recientes, anota los botones pulsados para que
        una pulsación breve entre dos consultas no se pierda."""
        while time.monotonic() - self._last_request < IDLE_SECONDS:
            for slot in range(MAX_CONTROLLERS):
                buttons = self._raw_buttons(slot)
                if buttons:
                    with self._lock:
                        self._latched.setdefault(slot, set()).update(buttons)
            time.sleep(SAMPLE_SECONDS)
        with self._lock:
            self._latched.clear()

    def read(self, slot: int) -> dict | None:
        """Estado del mando en la ranura (0-3), o None si no hay ninguno."""
        state = _State()
        if self._dll.XInputGetState(slot, ctypes.byref(state)) != ERROR_SUCCESS:
            return None
        pad = state.Gamepad
        info = {
            "slot": slot,
            "buttons": decode_buttons(pad.wButtons),
            "left_trigger": round(pad.bLeftTrigger / 255, 3),
            "right_trigger": round(pad.bRightTrigger / 255, 3),
            "left_stick": {"x": _axis(pad.sThumbLX), "y": _axis(pad.sThumbLY)},
            "right_stick": {"x": _axis(pad.sThumbRX), "y": _axis(pad.sThumbRY)},
            "packet": state.dwPacketNumber,
            "type": None, "wireless": None, "battery_type": None, "battery_level": None,
        }
        caps = _Capabilities()
        if self._dll.XInputGetCapabilities(slot, 0, ctypes.byref(caps)) == ERROR_SUCCESS:
            info["type"] = SUBTYPES.get(caps.SubType, f"tipo {caps.SubType}")
            info["wireless"] = bool(caps.Flags & CAPS_WIRELESS)
        battery = _Battery()
        if self._dll.XInputGetBatteryInformation(slot, 0, ctypes.byref(battery)) == ERROR_SUCCESS:
            info["battery_type"] = BATTERY_TYPES.get(battery.BatteryType)
            if battery.BatteryType in (2, 3):  # con cable no hay nivel que informar
                info["battery_level"] = BATTERY_LEVELS.get(battery.BatteryLevel)
        return info

    def controllers(self) -> list[dict]:
        self._last_request = time.monotonic()
        if self._sampler is None or not self._sampler.is_alive():
            self._sampler = threading.Thread(target=self._sample, daemon=True, name="nexus-xinput")
            self._sampler.start()
        result = []
        for slot in range(MAX_CONTROLLERS):
            controller = self.read(slot)
            if controller is None:
                continue
            with self._lock:
                recent = self._latched.pop(slot, set())
            pressed = recent | set(controller["buttons"])
            controller["buttons"] = [name for name in BUTTONS.values() if name in pressed]
            result.append(controller)
        return result


def parse_pnp_devices(devices: list[dict]) -> list[dict]:
    """Mandos Xbox físicos a partir de la salida de Get-PnpDevice."""
    found: dict[tuple, dict] = {}
    for dev in devices:
        name = dev.get("FriendlyName") or ""
        instance = (dev.get("InstanceId") or "").upper()
        if "XBOX" not in name.upper() or "CONTROLLER" not in name.upper():
            continue
        if instance.startswith(("BTHENUM", "BTHLE", "BTH\\")):
            connection = "Bluetooth"
        elif instance.startswith("USB"):
            connection = "USB"
        else:
            continue  # nodos hijos (HID, XINPUT): el mismo mando visto otra vez
        pid = re.search(r"PID[&_]([0-9A-F]{4})", instance)
        model = XBOX_MODELS.get(pid.group(1)) if pid else None
        # Un mando Bluetooth aparece en varios nodos: se agrupa por conexión y modelo.
        battery = dev.get("Battery")
        battery = battery if isinstance(battery, int) and 0 <= battery <= 100 else None
        connected = dev.get("Connected") if isinstance(dev.get("Connected"), bool) else None
        # Un mando Bluetooth aparece en varios nodos de Windows y cada uno trae solo
        # parte de la información: se agrupan y se combinan. Conectado si lo está
        # algún nodo; batería, la primera que alguno informe.
        entry = found.setdefault((connection, pid.group(1) if pid else name), {
            "name": name, "connection": connection, "model": model,
            "product_id": pid.group(1) if pid else None,
            "battery_percent": None, "connected": None,
        })
        if entry["battery_percent"] is None:
            entry["battery_percent"] = battery
        if connected is True or entry["connected"] is None:
            entry["connected"] = connected if entry["connected"] is not True else True
    return list(found.values())


# Propiedades de dispositivo de Windows: batería (Bluetooth LE) y "conectado".
_BATTERY_KEY = "{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2"
_CONNECTED_KEY = "{83DA6326-97A6-4088-9453-A1923F573B29} 15"
_PNP_COMMAND = (
    "@(Get-PnpDevice -PresentOnly | Where-Object { $_.FriendlyName -like '*Xbox*' } | "
    "ForEach-Object { [pscustomobject]@{ FriendlyName = $_.FriendlyName; "
    "InstanceId = $_.InstanceId; Class = $_.Class; "
    f"Battery = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{_BATTERY_KEY}' "
    "-ErrorAction SilentlyContinue).Data; "
    f"Connected = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{_CONNECTED_KEY}' "
    "-ErrorAction SilentlyContinue).Data } }) | ConvertTo-Json -Compress"
)

_pnp_cache: tuple[float, list[dict]] = (0.0, [])
_pnp_lock = threading.Lock()
_pnp_refreshing = False


def _query_pnp() -> list[dict]:
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", _PNP_COMMAND],
            capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            return parse_pnp_devices(data if isinstance(data, list) else [data])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return []


def physical_xbox_controllers(max_age: float = 20.0) -> list[dict]:
    """Mandos Xbox que Windows conoce. La consulta tarda un par de segundos, así
    que se hace en segundo plano y aquí se devuelve siempre el último resultado
    sin bloquear (la primera llamada puede devolver una lista vacía)."""
    global _pnp_refreshing

    def refresh() -> None:
        global _pnp_cache, _pnp_refreshing
        try:
            _pnp_cache = (time.monotonic(), _query_pnp())
        finally:
            _pnp_refreshing = False

    with _pnp_lock:
        stale = time.monotonic() - _pnp_cache[0] > max_age
        if stale and not _pnp_refreshing:
            _pnp_refreshing = True
            threading.Thread(target=refresh, daemon=True).start()
    return _pnp_cache[1]
