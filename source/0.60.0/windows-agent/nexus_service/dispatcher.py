"""Autorización y ejecución de las operaciones del servicio.

No depende de Windows: recibe ya identificado el SID de quien llama, comprueba
que está autorizado y ejecuta solo operaciones de la lista cerrada.
"""

from __future__ import annotations

import threading
import time

from . import __version__
from .protocol import OPERATIONS, ProtocolError, decode_request, pid_list

FPS_IDLE_SECONDS = 30  # sin peticiones de FPS en este tiempo, se detiene la captura


def _error(code: str, detail: str = "") -> dict:
    return {"ok": False, "error": code, "detail": detail}


class Dispatcher:
    def __init__(self, allowed_sids, sensors, fps, running_as: str = "",
                 clock=time.monotonic, log=None, cooling=None) -> None:
        self.allowed_sids = {s.upper() for s in allowed_sids}
        self.sensors = sensors
        self.fps = fps
        self.cooling = cooling
        self.running_as = running_as
        self._clock = clock
        self._log = log or (lambda message: None)
        self._fps_lock = threading.Lock()
        self._fps_last_use: float | None = None

    def handle(self, client_sid: str | None, raw: bytes) -> dict:
        if not client_sid or client_sid.upper() not in self.allowed_sids:
            self._log(f"Rechazada una petición de un usuario no autorizado: {client_sid}")
            return _error("forbidden", "Usuario no autorizado para usar NEXUS Service")
        try:
            op, args = decode_request(raw)
            if op not in OPERATIONS:
                return _error("unknown_operation", f"Operación no permitida: {op[:60]}")
            return {"ok": True, "result": self._run(op, args)}
        except ProtocolError as exc:
            return _error("bad_request", str(exc))
        except Exception as exc:  # un fallo interno no debe tumbar el servicio
            self._log(f"Error en {raw[:80]!r}: {type(exc).__name__}: {exc}")
            return _error("internal_error", f"{type(exc).__name__}: {exc}")

    def _run(self, op: str, args: dict):
        if op == "service.info":
            return {"version": __version__, "operations": list(OPERATIONS),
                    "running_as": self.running_as}
        if op == "sensors.read":
            return self.sensors.read()
        if op == "fps.status":
            return self.fps.status()
        if op in ("cooling.status", "cooling.configure"):
            if self.cooling is None:
                return {"available": False, "detail": "Sin control de ventiladores", "controls": [],
                        "enabled": False}
            if op == "cooling.status":
                return self.cooling.status()
            enabled, controls = args.get("enabled"), args.get("controls", [])
            if (not isinstance(enabled, bool) or not isinstance(controls, list) or len(controls) > 8
                    or not all(isinstance(c, str) and 0 < len(c) <= 160 for c in controls)):
                raise ProtocolError("'enabled' debe ser booleano y 'controls' una lista de identificadores")
            try:
                return self.cooling.configure(enabled, controls, args.get("points"))
            except ValueError as exc:
                raise ProtocolError(str(exc))
        with self._fps_lock:
            if op == "fps.stop":
                self.fps.stop()
                self._fps_last_use = None
                return {"stopped": True}
            # fps.measure
            pids = pid_list(args, "pids")
            keep = set(pid_list(args, "keep")) | set(pids)
            self._fps_last_use = self._clock()
            results = {str(pid): self.fps.measure(pid) for pid in pids}
            if keep:
                self.fps.stop_all_except(keep)
            return {"results": results, "status": self.fps.status()}

    def stop_idle_capture(self) -> bool:
        """Si el agente dejó de pedir FPS (se cerró o cayó), se para la captura
        para no dejar PresentMon trabajando indefinidamente."""
        with self._fps_lock:
            if (self._fps_last_use is not None
                    and self._clock() - self._fps_last_use > FPS_IDLE_SECONDS):
                self.fps.stop()
                self._fps_last_use = None
                return True
        return False

    def shutdown(self) -> None:
        with self._fps_lock:
            self.fps.stop()
        if self.cooling is not None:
            self.cooling.shutdown()
        close = getattr(self.sensors, "close", None)
        if close:
            close()
