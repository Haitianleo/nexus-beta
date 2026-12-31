"""Modo viaje: el PC pasa los días suspendido y se despierta solo a ratos fijos.

Con el PC suspendido no hay forma de despertarlo desde fuera de casa: nada en la
red de casa puede reenviar la señal. Lo que sí admite Windows es que un programa
programe un despertador antes de suspender. El modo viaje hace eso:

  - suspende el PC y programa el despertador para la siguiente hora «redonda»
    (cada 15 minutos por defecto: :00, :15, :30, :45), de modo que el móvil
    sabe cuándo toca sin preguntar a nadie;
  - al despertar espera un par de minutos por si el móvil lo llama («hold»);
  - si lo llama, se queda despierto mientras siga llamando y un rato más;
  - si nadie llama, vuelve a suspenderse.

Se apaga solo si alguien usa el teclado o el ratón del PC: el dueño ha vuelto.
No cambia ningún ajuste de Windows; solo lee si los despertadores están
permitidos. Si Windows rechaza el despertador, no se suspende.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from nexus_agent.core.audit import AuditLog

from .actions import suspend_system

CREATE_NO_WINDOW = 0x08000000
INTERVALS = (10, 15, 20, 30, 60)   # minutos entre despertares
DEFAULT_INTERVAL = 15
ARM_SECONDS = 60          # margen al activarlo, para salir o arrepentirse
WINDOW_SECONDS = 150      # tiempo despierto esperando la llamada del móvil
HOLD_SECONDS = 45         # una llamada vale este tiempo
GRACE_SECONDS = 300       # tras la última llamada, cuánto sigue despierto
RELEASE_SECONDS = 15      # «volver a dormir ahora»
MIN_SLEEP_SECONDS = 120   # no programar un despertar más cerca que esto
WAKE_TIMER_GUID = "BD3B718A-0680-4D9D-8AB2-E1D2B4AC806D"


class WakeTimerError(RuntimeError):
    pass


class WakeTimer:
    """Despertador de Windows (temporizador que puede sacar al PC de la suspensión)."""

    def __init__(self) -> None:
        self._handle = None

    def set(self, seconds: float) -> None:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateWaitableTimerW.restype = wintypes.HANDLE
        kernel32.CreateWaitableTimerW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.SetWaitableTimer.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong), wintypes.LONG,
            ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        self.cancel()
        handle = kernel32.CreateWaitableTimerW(None, True, None)
        if not handle:
            raise WakeTimerError(f"Windows no creó el despertador (error {ctypes.get_last_error()})")
        due = ctypes.c_longlong(-int(seconds * 10_000_000))  # relativo, en unidades de 100 ns
        ctypes.set_last_error(0)
        ok = kernel32.SetWaitableTimer(handle, ctypes.byref(due), 0, None, None, True)
        error = ctypes.get_last_error()
        if not ok or error == 50:  # ERROR_NOT_SUPPORTED: este equipo no despierta por temporizador
            kernel32.CloseHandle(handle)
            raise WakeTimerError(
                "Este PC no admite despertarse solo" if error == 50
                else f"Windows rechazó el despertador (error {error})")
        self._handle = handle

    def cancel(self) -> None:
        if self._handle is None:
            return
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.CancelWaitableTimer(ctypes.c_void_p(self._handle))
        kernel32.CloseHandle(ctypes.c_void_p(self._handle))
        self._handle = None


def seconds_since_input() -> float | None:
    """Segundos desde la última pulsación o movimiento en este PC (incluye lo que
    llega por la transmisión). None si no se puede leer."""
    try:
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        now = ctypes.windll.kernel32.GetTickCount()
        return ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return None


def keep_awake(display: bool = False) -> None:
    """Pide a Windows que no suspenda todavía (hay que repetirlo; no deja nada fijado)."""
    try:
        import ctypes

        flags = 0x00000001 | (0x00000002 if display else 0)  # SYSTEM_REQUIRED | DISPLAY_REQUIRED
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def wake_timers_allowed(run=subprocess.run) -> bool | None:
    """Lo que dice el plan de energía sobre los despertadores. Solo lectura."""
    try:
        result = run(["powercfg", "/q", "SCHEME_CURRENT", "SUB_SLEEP", WAKE_TIMER_GUID],
                     capture_output=True, text=True, timeout=10, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in result.stdout.splitlines():
        if "AC" in line and "0x" in line:  # índice con corriente: 0 = no, 1 = sí, 2 = solo importantes
            try:
                return int(line.rsplit("0x", 1)[1].strip(), 16) == 1
            except ValueError:
                return None
    return None


def next_slot(now: float, interval_minutes: int, min_ahead: float = MIN_SLEEP_SECONDS) -> float:
    """Siguiente hora redonda (múltiplo del intervalo desde la hora en punto, UTC)."""
    step = interval_minutes * 60
    slot = (int(now) // step + 1) * step
    while slot - now < min_ahead:
        slot += step
    return float(slot)


class AwayMode:
    def __init__(
        self,
        prefs_path: Path,
        audit: AuditLog,
        suspend: Callable[[], None] = suspend_system,
        timer: WakeTimer | None = None,
        clock: Callable[[], float] = time.time,
        input_age: Callable[[], float | None] = seconds_since_input,
        awake: Callable[[bool], None] = keep_awake,
        timers_allowed: Callable[[], bool | None] = wake_timers_allowed,
    ) -> None:
        self._path = Path(prefs_path)
        self._audit = audit
        self._suspend = suspend
        self._timer = timer or WakeTimer()
        self._clock = clock
        self._input_age = input_age
        self._awake = awake
        self._timers_allowed = timers_allowed
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

        self.enabled = False
        self.interval = DEFAULT_INTERVAL
        self.awake_until = 0.0     # hasta cuándo sigue despierto sin que nadie llame
        self.last_hold = 0.0
        self.release_at = 0.0      # «volver a dormir ahora»
        self.ignore_holds_until = 0.0
        self.next_wake = 0.0
        self.last_event = ""
        self.last_error = ""
        self.input_check_from = 0.0   # durante el margen de activación no se mira el teclado
        self._allowed_cache: tuple[float, bool | None] | None = None
        self._load()

    # ---- preferencia guardada
    def _load(self) -> None:
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.enabled = bool(saved.get("enabled"))
        if saved.get("interval") in INTERVALS:
            self.interval = saved["interval"]
        if self.enabled:
            # Tras reiniciar el agente (o volver la luz) se retoma con margen amplio.
            self.awake_until = self._clock() + GRACE_SECONDS
            self.last_event = "Modo viaje retomado tras arrancar"

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps({"enabled": self.enabled, "interval": self.interval}),
                              encoding="utf-8")

    # ---- órdenes
    def enable(self, interval: int = DEFAULT_INTERVAL) -> dict:
        if interval not in INTERVALS:
            raise ValueError(f"Intervalo no admitido: {interval}")
        with self._lock:
            now = self._clock()
            self.enabled, self.interval = True, interval
            self.awake_until = now + ARM_SECONDS
            self.input_check_from = now + ARM_SECONDS - 5
            self.last_hold = self.release_at = self.ignore_holds_until = 0.0
            self.last_error = ""
            self.last_event = "Modo viaje activado"
            self._save()
        self._audit.record("pc_control", "away.enable", interval=interval)
        return self.status()

    def disable(self, reason: str = "Modo viaje apagado") -> dict:
        with self._lock:
            was = self.enabled
            self.enabled = False
            self.next_wake = 0.0
            self.last_event = reason
            self._timer.cancel()
            self._save()
        if was:
            self._audit.record("pc_control", "away.disable", reason=reason)
        return self.status()

    def hold(self) -> dict:
        """El móvil avisa de que quiere el PC despierto. Se repite mientras la app esté abierta."""
        with self._lock:
            now = self._clock()
            if self.enabled and now >= self.ignore_holds_until:
                first = now - self.last_hold > HOLD_SECONDS
                self.last_hold = now
                self.awake_until = max(self.awake_until, now + GRACE_SECONDS)
                if first:
                    self.last_event = "El móvil llamó: el PC se queda despierto"
                    self._awake(True)  # encender también la pantalla, para poder transmitir
        return self.status()

    def release(self) -> dict:
        """Volver a dormir ya (lo pide el móvil al terminar)."""
        with self._lock:
            now = self._clock()
            if self.enabled:
                self.release_at = now + RELEASE_SECONDS
                self.ignore_holds_until = now + RELEASE_SECONDS + 60
                self.last_event = "Vuelve a dormir en unos segundos"
        self._audit.record("pc_control", "away.release")
        return self.status()

    def status(self) -> dict:
        now = self._clock()
        held = self.enabled and now - self.last_hold <= HOLD_SECONDS and not self.release_at
        upcoming = next_slot(max(now, self.awake_until), self.interval) if self.enabled else None
        return {
            "enabled": self.enabled,
            "interval_minutes": self.interval,
            "intervals": list(INTERVALS),
            "held": held,
            "sleeps_in_seconds": (max(0, round((self.release_at or self.awake_until) - now))
                                  if self.enabled and not held else None),
            # hora (UTC) a la que despertaría si se durmiera ahora; con el PC dormido,
            # el móvil calcula la siguiente por su cuenta: son horas redondas.
            "next_wake": datetime.fromtimestamp(upcoming, timezone.utc).isoformat() if upcoming else None,
            "window_seconds": WINDOW_SECONDS,
            "wake_timers_allowed": self._allowed(now),
            "last_event": self.last_event,
            "error": self.last_error,
            "note": (
                "El PC duerme y se despierta solo a las horas redondas del intervalo; espera "
                f"{WINDOW_SECONDS // 60} minutos y medio por si lo llamas desde el móvil. "
                "Solo funciona suspendido y enchufado: si se va la luz, queda apagado. "
                "Se apaga solo si alguien usa el teclado o el ratón del PC."
            ),
        }

    def _allowed(self, now: float) -> bool | None:
        if self._allowed_cache is None or now - self._allowed_cache[0] > 600:
            self._allowed_cache = (now, self._timers_allowed())
        return self._allowed_cache[1]

    # ---- ciclo
    def step(self) -> str:
        """Un paso del ciclo. Devuelve lo que hizo (para las pruebas)."""
        with self._lock:
            if not self.enabled:
                return "off"
            now = self._clock()
            releasing = self.release_at and now < self.release_at + 1
            held = now - self.last_hold <= HOLD_SECONDS and not self.release_at
            # ¿Hay alguien en el PC? Solo cuenta si el móvil no lo está usando: lo que
            # llega por la transmisión también es «entrada» para Windows.
            age = self._input_age()
            if (not held and not releasing and age is not None and age < 8
                    and now >= self.input_check_from
                    and now - self.last_hold > GRACE_SECONDS):
                pass_local = True
            else:
                pass_local = False
        if pass_local:
            self.disable("Modo viaje apagado: alguien usó el PC")
            return "disabled-local-input"
        with self._lock:
            if held:
                self._awake(True)
                return "held"
            deadline = self.release_at or self.awake_until
            if now < deadline:
                self._awake(False)
                return "waiting"
            wake_at = next_slot(now, self.interval)
            try:
                self._timer.set(wake_at - now)
            except WakeTimerError as exc:
                self.enabled = False
                self.last_error = str(exc)
                self.last_event = "Modo viaje apagado: el PC no admite despertarse solo"
                self._save()
                return "disabled-no-timer"
            self.next_wake = wake_at
            self.release_at = 0.0
            self.last_event = "Suspendido; despertará a la hora prevista"
        self._audit.record("pc_control", "away.sleep",
                           wake_at=datetime.fromtimestamp(wake_at, timezone.utc).isoformat())
        try:
            self._suspend()  # vuelve cuando el PC despierta
        except OSError as exc:
            with self._lock:
                self.last_error = f"Windows no suspendió el PC: {exc}"
                self.awake_until = self._clock() + GRACE_SECONDS
            return "suspend-failed"
        with self._lock:
            now = self._clock()
            self.awake_until = now + WINDOW_SECONDS
            early = now < wake_at - 20
            self.last_event = ("Despertó antes de hora (alguien o algo lo despertó)" if early
                               else "Despertó a su hora; esperando la llamada del móvil")
        self._audit.record("pc_control", "away.wake", early=early)
        return "slept"

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.wait(3):
                try:
                    self.step()
                except Exception as exc:  # el ciclo no debe morir; queda a la vista
                    self.last_error = f"{type(exc).__name__}: {exc}"

        self._thread = threading.Thread(target=loop, name="nexus-away", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None
        self._timer.cancel()
