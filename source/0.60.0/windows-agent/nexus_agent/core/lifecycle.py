"""Cierre ordenado del agente e inicio con Windows.

- «Salir completamente de NEXUS» (icono de la bandeja) pide el cierre: el agente deja de aceptar operaciones nuevas,
  espera a que termine la que esté escribiendo o restaurando (no se corta a medias) y entonces para el servidor.
  Al pararse, uvicorn cierra los módulos (historial, vigilancia de partidas, acceso remoto…) y el proceso sale con
  código 0, así que la tarea de Windows no lo relanza. Mientras espera, se puede cancelar.
- Salir no restaura nada: lo aplicado en los juegos, los perfiles, el aprendizaje y los permisos se quedan.
- «Iniciar NEXUS con Windows»: preferencia en «agent/startup.json» de la carpeta de datos. Las tareas de inicio de
  sesión pasan «--at-logon» y, si está apagada, el agente y la ventana salen nada más arrancar. Sin permisos de
  administrador y sin tocar las tareas.

Solo afecta al propio agente: no toca juegos, antitrampas, NEXUS Service ni procesos ajenos.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

RUNNING, STOPPING = "running", "stopping"
HISTORY_KEEP = 50


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Lifecycle:
    def __init__(self, data_dir: Path | None = None) -> None:
        self._lock = threading.Lock()
        self.data_dir = Path(data_dir) if data_dir else None
        self.started_at = time.time()
        self.stopping = False
        self.stop_reason = ""
        self.stop_requested_at: float | None = None
        self.errors: list[str] = []
        self.server = None                       # uvicorn.Server del proceso real (None en pruebas)
        self.busy = lambda: None                 # () -> texto de la operación en curso, o None
        self._cancel = threading.Event()

    # ---- archivos (carpeta de datos del usuario; nada sale del PC)
    def _path(self, name: str) -> Path | None:
        return self.data_dir / "agent" / name if self.data_dir else None

    def _read(self, name: str) -> dict:
        path = self._path(name)
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path else {}
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, name: str, data: dict) -> None:
        path = self._path(name)
        if not path:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)                         # nunca un archivo a medias

    def event(self, action: str, **detail) -> None:
        """Historial de inicio y cierre (para diagnosticar desde la Dev)."""
        try:
            history = self._read("lifecycle.json").get("events") or []
            history = (history + [{"at": _now(), "action": action, "pid": os.getpid(), **detail}])[-HISTORY_KEEP:]
            self._write("lifecycle.json", {"events": history})
        except OSError as exc:
            self.errors.append(f"No se pudo guardar el historial: {exc}")

    def history(self) -> list[dict]:
        return self._read("lifecycle.json").get("events") or []

    # ---- inicio con Windows
    def autostart(self) -> bool:
        return self._read("startup.json").get("autostart", True) is not False

    def set_autostart(self, on: bool) -> None:
        self._write("startup.json", {"autostart": bool(on), "at": _now()})
        self.event("autostart", enabled=bool(on))

    # ---- estado
    def blocked(self) -> str | None:
        """Por qué no se puede empezar una operación que cambia algo (None = se puede)."""
        return "NEXUS se está cerrando: no empieza nada nuevo." if self.stopping else None

    def state(self) -> str:
        return STOPPING if self.stopping else RUNNING

    def status(self) -> dict:
        return {"state": self.state(), "stopping": self.stopping, "busy": self.busy(), "pid": os.getpid(),
                "uptime_seconds": round(time.time() - self.started_at), "autostart": self.autostart(),
                "stop_reason": self.stop_reason,
                "waiting_seconds": round(time.time() - self.stop_requested_at) if self.stop_requested_at else None,
                "errors": self.errors[-10:]}

    # ---- cierre ordenado
    def request_stop(self, reason: str = "salir") -> dict:
        with self._lock:
            if self.stopping:
                return self.status()
            self.stopping = True
            self.stop_reason = reason
            self.stop_requested_at = time.time()
            self._cancel.clear()
        self.event("stop.requested", reason=reason, busy=self.busy() or "")
        threading.Thread(target=self._wait_then_stop, name="nexus-shutdown", daemon=True).start()
        return self.status()

    def cancel_stop(self) -> dict:
        """Mientras espera a una operación se puede cancelar; con el servidor ya parándose, no."""
        with self._lock:
            if not self.stopping or self.server_stopping():
                return self.status()
            self._cancel.set()
            self.stopping = False
            self.stop_reason = ""
            self.stop_requested_at = None
        self.event("stop.cancelled")
        return self.status()

    def server_stopping(self) -> bool:
        return bool(self.server is not None and getattr(self.server, "should_exit", False))

    def _wait_then_stop(self) -> None:
        while self.busy():                        # no se corta una escritura ni una restauración a medias
            if self._cancel.wait(0.2):
                return
        if self._cancel.is_set():
            return
        self.event("stop.ready", waited_seconds=round(time.time() - (self.stop_requested_at or time.time()), 1))
        if self.server is not None:
            self.server.should_exit = True        # uvicorn termina las peticiones y cierra los módulos


LIFECYCLE = Lifecycle()


def configure(data_dir: Path) -> Lifecycle:
    """El del proceso real: historial y preferencia de inicio en la carpeta de datos."""
    global LIFECYCLE
    LIFECYCLE = Lifecycle(data_dir)
    return LIFECYCLE


def current() -> Lifecycle:
    return LIFECYCLE
