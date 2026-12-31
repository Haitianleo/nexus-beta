"""Mandos PlayStation, leídos directamente por HID.

Windows no los expone por XInput (eso es solo para mandos Xbox), así que se lee
el informe que el propio mando envía: sticks, gatillos, botones y batería.

Cada mando tiene un hilo lector que mantiene su último estado. Consultar el
estado nunca espera al mando: devuelve lo último leído. (La primera versión leía
dentro de cada petición y, al acumularse, bloqueaba el agente entero.)

Verificado con un DualSense real por Bluetooth (informe 0x31 de 78 bytes). El
formato por USB (informe 0x01) sigue la misma estructura desplazada un byte,
según la documentación pública del mando, pero no se ha probado con cable.
Los DualShock 4 se detectan, pero su informe tiene otro formato que no se ha
podido verificar: de ellos solo se informa de que están conectados.
"""

from __future__ import annotations

import threading
import time

SONY = 0x054C
MODELS = {
    0x0CE6: "DualSense",
    0x0DF2: "DualSense Edge",
    0x05C4: "DualShock 4",
    0x09CC: "DualShock 4",
}
DUALSENSE = (0x0CE6, 0x0DF2)
BUS = {1: "USB", 2: "Bluetooth"}
HAT = {0: ["dpad_up"], 1: ["dpad_up", "dpad_right"], 2: ["dpad_right"],
       3: ["dpad_right", "dpad_down"], 4: ["dpad_down"], 5: ["dpad_down", "dpad_left"],
       6: ["dpad_left"], 7: ["dpad_left", "dpad_up"]}
FACE = {0x10: "square", 0x20: "cross", 0x40: "circle", 0x80: "triangle"}
SHOULDER = {0x01: "l1", 0x02: "r1", 0x04: "l2", 0x08: "r2",
            0x10: "create", 0x20: "options", 0x40: "l3", 0x80: "r3"}
SYSTEM = {0x01: "ps", 0x02: "touchpad", 0x04: "mute"}
BUTTON_ORDER = ["dpad_up", "dpad_right", "dpad_down", "dpad_left", "square", "cross", "circle",
                "triangle", "l1", "r1", "l2", "r2", "create", "options", "l3", "r3",
                "ps", "touchpad", "mute"]
CHARGE_STATE = {0x0: False, 0x1: True, 0x2: True}  # descargando / cargando / carga completa
DEVICE_SCAN_SECONDS = 2.0  # cada cuánto se busca si se conectó o desconectó un mando
STALE_SECONDS = 1.5  # sin informes en este tiempo, el estado ya no se da por actual


def _axis(value: int, invert: bool = False) -> float:
    result = max(-1.0, min(1.0, (value - 128) / 127))
    return round(-result if invert else result, 3)


def parse_dualsense(report: list[int] | bytes) -> dict | None:
    """Decodifica un informe de entrada completo del DualSense. None si no lo es."""
    if not report:
        return None
    if report[0] == 0x31 and len(report) >= 56:  # Bluetooth
        base = 2
    elif report[0] == 0x01 and len(report) >= 55:  # USB
        base = 1
    else:
        return None  # informe reducido de Bluetooth u otro tipo: sin batería
    b0, b1, b2 = report[base + 7], report[base + 8], report[base + 9]
    buttons = list(HAT.get(b0 & 0x0F, []))
    buttons += [name for bit, name in FACE.items() if b0 & bit]
    buttons += [name for bit, name in SHOULDER.items() if b1 & bit]
    buttons += [name for bit, name in SYSTEM.items() if b2 & bit]
    power = report[base + 52]
    level = power & 0x0F
    return {
        "buttons": buttons,
        "left_stick": {"x": _axis(report[base]), "y": _axis(report[base + 1], invert=True)},
        "right_stick": {"x": _axis(report[base + 2]), "y": _axis(report[base + 3], invert=True)},
        "left_trigger": round(report[base + 4] / 255, 3),
        "right_trigger": round(report[base + 5] / 255, 3),
        # el mando informa de la batería en 11 niveles (0-10), no en porcentaje exacto
        "battery_percent": min(level, 10) * 10 if level <= 10 else None,
        "charging": CHARGE_STATE.get(power >> 4),
    }


class _Reader(threading.Thread):
    """Lee sin parar los informes de un mando y guarda el último estado.

    También recuerda los botones pulsados desde la última consulta, para que una
    pulsación breve entre dos consultas no se pierda."""

    def __init__(self, handle) -> None:
        super().__init__(daemon=True, name="nexus-dualsense")
        self.handle = handle
        self._lock = threading.Lock()
        self._state: dict | None = None
        self._latched: set[str] = set()
        self._seen_at = 0.0
        self._running = True
        self.failed = False

    def run(self) -> None:
        try:
            # Por Bluetooth el mando empieza con informes reducidos; pedir este
            # informe de calibración hace que envíe los completos.
            self.handle.get_feature_report(0x05, 64)
        except (OSError, ValueError):
            pass
        while self._running:
            try:
                report = self.handle.read(100, 200)  # espera como mucho 200 ms
            except (OSError, ValueError):
                self.failed = True
                break
            if not report:
                time.sleep(0.005)
                continue
            state = parse_dualsense(report)
            if state:
                with self._lock:
                    self._state = state
                    self._latched.update(state["buttons"])
                    self._seen_at = time.monotonic()

    def snapshot(self) -> dict | None:
        """Estado actual, con los botones pulsados desde la consulta anterior."""
        with self._lock:
            if self._state is None or time.monotonic() - self._seen_at > STALE_SECONDS:
                return None
            pressed = self._latched | set(self._state["buttons"])
            self._latched = set(self._state["buttons"])
            return {**self._state, "buttons": [b for b in BUTTON_ORDER if b in pressed]}

    def stop(self) -> None:
        self._running = False
        self.join(timeout=1)
        try:
            self.handle.close()
        except (OSError, ValueError):
            pass


class PlayStationBackend:
    def __init__(self, hid_module=None, scan_seconds: float = DEVICE_SCAN_SECONDS) -> None:
        self._hid = hid_module
        self._scan_seconds = scan_seconds
        self._readers: dict[bytes, _Reader] = {}
        self._devices: list[dict] = []
        self._scanned_at: float | None = None
        self._lock = threading.Lock()

    def _api(self):
        if self._hid is None:
            import hid

            self._hid = hid
        return self._hid

    def _scan(self) -> None:
        """Lista los mandos conectados y abre o cierra lectores según haga falta."""
        try:
            found = self._api().enumerate(SONY)
        except Exception:  # sin la biblioteca HID no hay mandos PlayStation
            found = []
        devices, seen = [], set()
        for device in found:
            product, path = device.get("product_id"), device.get("path")
            if product not in MODELS or path in seen:
                continue
            if (device.get("usage_page"), device.get("usage")) != (1, 5):
                continue  # el mando expone más interfaces; solo interesa la de gamepad
            seen.add(path)
            devices.append({"path": path, "product": product, "bus": device.get("bus_type")})
            reader = self._readers.get(path)
            if product in DUALSENSE and (reader is None or reader.failed):
                if reader is not None:
                    reader.stop()
                try:
                    handle = self._api().device()
                    handle.open_path(path)
                except (OSError, ValueError):
                    self._readers.pop(path, None)
                    continue
                self._readers[path] = _Reader(handle)
                self._readers[path].start()
        for path in [p for p in self._readers if p not in seen]:
            self._readers.pop(path).stop()  # mandos que se desconectaron
        self._devices = devices

    def controllers(self) -> list[dict]:
        with self._lock:
            now = time.monotonic()
            if self._scanned_at is None or now - self._scanned_at >= self._scan_seconds:
                self._scanned_at = now
                self._scan()
            result = []
            for device in self._devices:
                info = {
                    "family": "playstation",
                    "model": MODELS[device["product"]],
                    "connection": BUS.get(device["bus"], "desconocida"),
                    "wireless": device["bus"] == 2,
                    "slot": None,
                    "buttons": [], "left_stick": None, "right_stick": None,
                    "left_trigger": None, "right_trigger": None,
                    "battery_percent": None, "charging": None, "state_note": "",
                }
                reader = self._readers.get(device["path"])
                if device["product"] not in DUALSENSE:
                    info["state_note"] = (
                        "Conectado. La lectura de botones y batería de este modelo aún no está "
                        "verificada, así que no se muestra."
                    )
                elif reader is None or (state := reader.snapshot()) is None:
                    info["state_note"] = "Conectado; esperando datos del mando."
                else:
                    info.update(state)
                result.append(info)
            return result

    def close(self) -> None:
        with self._lock:
            for reader in self._readers.values():
                reader.stop()
            self._readers.clear()
