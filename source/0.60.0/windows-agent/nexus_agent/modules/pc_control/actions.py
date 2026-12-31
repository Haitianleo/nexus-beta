"""Acciones sobre el PC: abrir aplicaciones autorizadas y apagar/reiniciar.

- Solo se abren aplicaciones de la lista blanca (allowed_apps.json).
- Apagar, reiniciar y suspender exigen dos pasos (solicitud + confirmación con
  token de un solo uso). Apagar y reiniciar se ejecutan con 30 s de margen;
  suspender, con unos segundos. Todo es cancelable mientras dura el margen.
- Todo queda en el registro de operaciones.
"""

from __future__ import annotations

import json
import secrets
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from nexus_agent.core.audit import AuditLog

POWER_DELAY_SECONDS = 30
POWER_COMMANDS = {
    "shutdown": ["shutdown", "/s", "/t", str(POWER_DELAY_SECONDS)],
    "restart": ["shutdown", "/r", "/t", str(POWER_DELAY_SECONDS)],
}
CANCEL_COMMAND = ["shutdown", "/a"]
SLEEP_DELAY_SECONDS = 8  # margen para que la respuesta llegue al móvil y se pueda cancelar
ACTIONS = (*POWER_COMMANDS, "sleep")


def suspend_system() -> None:
    """Suspende el PC (S3, o el modo de espera que tenga). No hiberna ni fuerza nada."""
    import ctypes

    if not ctypes.windll.powrprof.SetSuspendState(0, 0, 0):
        raise OSError("Windows rechazó la suspensión")


class ConfirmationError(Exception):
    """Token de confirmación ausente, incorrecto o caducado."""


class PowerController:
    def __init__(
        self,
        audit: AuditLog,
        runner: Callable[[list[str]], object] | None = None,
        ttl_seconds: float = 60,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[], None] | None = None,
        sleep_delay: float = SLEEP_DELAY_SECONDS,
    ) -> None:
        self._audit = audit
        self._runner = runner or (lambda cmd: subprocess.run(cmd, check=True))
        self._ttl = ttl_seconds
        self._clock = clock
        self._pending: tuple[str, str, float] | None = None  # (token, acción, caduca)
        self._sleeper = sleeper or suspend_system
        self._sleep_delay = sleep_delay
        self._sleep_timer: threading.Timer | None = None

    def request(self, action: str) -> dict:
        if action not in ACTIONS:
            raise ValueError(f"Acción desconocida: {action}")
        token = secrets.token_urlsafe(16)
        self._pending = (token, action, self._clock() + self._ttl)
        self._audit.record("pc_control", f"power.{action}.request")
        return {"action": action, "token": token, "expires_in_seconds": self._ttl}

    def confirm(self, token: str, sleep_via: Callable[[], object] | None = None) -> dict:
        pending, self._pending = self._pending, None  # un solo intento
        if pending is None:
            raise ConfirmationError("No hay ninguna acción pendiente de confirmar")
        expected, action, expires = pending
        if not secrets.compare_digest(expected, token):
            self._audit.record("pc_control", f"power.{action}.confirm", outcome="token_incorrecto")
            raise ConfirmationError("Token incorrecto")
        if self._clock() > expires:
            self._audit.record("pc_control", f"power.{action}.confirm", outcome="caducado")
            raise ConfirmationError("La confirmación ha caducado")
        if action == "sleep" and sleep_via is not None:
            sleep_via()  # el modo viaje suspende él mismo, con su despertador puesto
            delay = 15
        elif action == "sleep":
            self._cancel_sleep()
            self._sleep_timer = threading.Timer(self._sleep_delay, self._do_sleep)
            self._sleep_timer.daemon = True
            self._sleep_timer.start()
            delay = self._sleep_delay
        else:
            self._runner(POWER_COMMANDS[action])
            delay = POWER_DELAY_SECONDS
        self._audit.record("pc_control", f"power.{action}.confirm", delay=delay)
        return {"action": action, "executes_in_seconds": delay}

    def _do_sleep(self) -> None:
        self._sleep_timer = None
        try:
            self._sleeper()
            self._audit.record("pc_control", "power.sleep.execute")
        except Exception as exc:  # queda en el registro; no hay a quién responder ya
            self._audit.record("pc_control", "power.sleep.execute", outcome=f"error: {exc}")

    def _cancel_sleep(self) -> bool:
        timer, self._sleep_timer = self._sleep_timer, None
        if timer is None:
            return False
        timer.cancel()
        return True

    def cancel(self) -> dict:
        self._pending = None
        sleep_cancelled = self._cancel_sleep()
        try:
            self._runner(CANCEL_COMMAND)
            cancelled = True
        except subprocess.CalledProcessError:  # no había apagado programado
            cancelled = False
        self._audit.record("pc_control", "power.cancel", scheduled_shutdown_aborted=cancelled,
                           scheduled_sleep_aborted=sleep_cancelled)
        return {"scheduled_shutdown_aborted": cancelled, "scheduled_sleep_aborted": sleep_cancelled}


class AppLauncher:
    """Abre únicamente las aplicaciones listadas en allowed_apps.json ({nombre: ruta})."""

    def __init__(
        self,
        config_path: Path,
        audit: AuditLog,
        spawn: Callable[[list[str]], object] | None = None,
    ) -> None:
        self.config_path = Path(config_path)
        self._audit = audit
        self._spawn = spawn or (lambda cmd: subprocess.Popen(cmd, close_fds=True))

    def allowed(self) -> dict[str, str]:
        if not self.config_path.is_file():
            return {}
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{self.config_path} debe contener un objeto {{nombre: ruta}}")
        return {str(k): str(v) for k, v in data.items()}

    def launch(self, name: str) -> dict:
        apps = self.allowed()
        if name not in apps:
            self._audit.record("pc_control", "app.launch", outcome="no_autorizada", app=name)
            raise PermissionError(f"'{name}' no está en la lista de aplicaciones autorizadas")
        path = Path(apps[name])
        if not path.is_file():
            self._audit.record("pc_control", "app.launch", outcome="no_encontrada", app=name)
            raise FileNotFoundError(f"No existe el ejecutable: {path}")
        self._spawn([str(path)])
        self._audit.record("pc_control", "app.launch", app=name, path=str(path))
        return {"launched": name, "path": str(path)}
