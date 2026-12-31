"""Modo TV: el juego se dibuja en la tele y el monitor queda libre.

Windows pasa a «extender»: el monitor sigue como escritorio y la TV se activa
como segunda pantalla. Antes de cambiar nada se guarda en disco la distribución
exacta de pantallas, y `off` la devuelve tal cual. No se instala nada: es la
función de varias pantallas de Windows.

Comprobado en este equipo (TCL por HDMI, RTX 3080): con la TV encendida en otra
entrada, Windows la activa a 3840x2160 a 144 Hz y la deja como pantalla
principal, que es donde se abren los juegos y lo que captura la transmisión.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from nexus_agent.core.audit import AuditLog

from .backend import DisplayError, Mode


class TvMode:
    def __init__(self, service, state_path: Path, audit: AuditLog, sleep=time.sleep) -> None:
        self.service = service            # DisplayService: detección de la TV y modos
        self.backend = service.backend
        self.state_path = Path(state_path)
        self.audit = audit
        self._sleep = sleep
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        """NEXUS cambió la distribución y guarda la copia para restaurarla."""
        return self.state_path.is_file()

    def status(self) -> dict:
        tv = self.service.gaming_display()
        return {
            "active": self.active,
            "tv_connected": tv is not None or self.service.inactive_gaming_display() is not None,
            "tv_in_use": tv is not None,
            "tv_is_primary": bool(tv and tv.primary),
            "tv": tv.to_dict() if tv else None,
        }

    def on(self, width: int | None = None, height: int | None = None,
           refresh_hz: int | None = None) -> dict:
        with self._lock:
            notes: list[str] = []
            tv = self.service.gaming_display()
            if tv is None:
                if self.service.inactive_gaming_display() is None:
                    raise DisplayError(
                        "La TV no está conectada o está apagada: Windows no la ve por HDMI.")
                # Copia de la distribución actual ANTES de tocar nada.
                snapshot = self.backend.topology_snapshot()
                self.state_path.parent.mkdir(parents=True, exist_ok=True)
                self.state_path.write_bytes(snapshot)
                try:
                    self.backend.extend_desktop()
                    for _ in range(20):  # Windows tarda un par de segundos
                        tv = self.service.gaming_display()
                        if tv is not None:
                            break
                        self._sleep(0.5)
                    if tv is None:
                        raise DisplayError("Windows no activó la TV al extender el escritorio")
                except DisplayError:
                    self._restore_locked("fallo al activar")
                    raise
                self.audit.record("smart_display", "tv_mode.on", device=tv.device)
            else:
                notes.append("La TV ya estaba en uso: no se ha cambiado la distribución de pantallas.")

            if width and height and refresh_hz:
                wanted = Mode(width, height, refresh_hz)
                if tv.current != wanted:
                    if wanted not in self.backend.list_modes(tv.device):
                        notes.append(f"La TV no ofrece {wanted.label()}; se mantiene {tv.current.label()}.")
                    else:
                        accepted, reason = self.backend.test_mode(tv.device, wanted)
                        if accepted:
                            self.backend.set_mode(tv.device, wanted)
                        else:
                            notes.append(f"Windows no acepta {wanted.label()} ({reason}).")
            status = self.status()
            if not status["tv_is_primary"]:
                notes.append(
                    "La TV no es la pantalla principal: algunos juegos se abrirán en el monitor.")
            return {**status, "notes": notes}

    def _restore_locked(self, reason: str) -> bool:
        if not self.state_path.is_file():
            return False
        snapshot = self.state_path.read_bytes()
        self.backend.restore_topology(snapshot)
        self.state_path.unlink()
        self.audit.record("smart_display", "tv_mode.off", reason=reason)
        return True

    def off(self) -> dict:
        with self._lock:
            restored = self._restore_locked("manual")
            return {**self.status(), "restored": restored}
