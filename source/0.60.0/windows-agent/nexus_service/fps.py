"""Medición de FPS reales con PresentMon (Intel), ejecutado como proceso aparte.

PresentMon lee los eventos de presentación de Windows (ETW): no inyecta nada en
el juego, por lo que es compatible con sistemas antitrampas. Windows exige que
quien inicia la traza sea administrador o miembro del grupo local
"Performance Log Users"; si no, se informa del motivo y los FPS quedan en None.

Hay UNA sola captura, con nombre de sesión fijo, para todos los procesos; los
fotogramas se reparten por PID al leerlos. Motivo: una sesión ETW sobrevive al
proceso que la creó si a este se le mata, y las sesiones huérfanas acaban
dejando sin eventos a las nuevas (comprobado: "ETW events were lost" y cero
fotogramas). Con nombre fijo, `--stop_existing_session` limpia cualquier resto
al arrancar, y al parar se pide el cierre ordenado antes de matar nada.
"""

from __future__ import annotations

import codecs
import shutil
import subprocess
import threading
import time
from pathlib import Path

SESSION_NAME = "NexusFPS"
RETRY_SECONDS = 300
MAX_FRAMES_PER_PROCESS = 20000
FRAME_TIME_COLUMNS = ("msbetweenpresents", "frametime")
PERMISSION_HELP = (
    "PresentMon necesita permisos para leer la traza de fotogramas: añade tu "
    "usuario al grupo local 'Performance Log Users' (o 'Usuarios del registro de "
    "rendimiento') y cierra y vuelve a abrir la sesión de Windows."
)
NOT_INSTALLED = "PresentMon no está instalado en la carpeta de herramientas de NEXUS."
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def frame_stats(frame_times_ms: list[float]) -> dict | None:
    """FPS medio y 1 % bajo a partir de los tiempos entre fotogramas."""
    times = [t for t in frame_times_ms if t > 0]
    if not times:
        return None
    ordered = sorted(times)
    p99 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))]
    return {
        "frames": len(times),
        "fps": round(1000 * len(times) / sum(times), 1),
        "fps_1pct_low": round(1000 / p99, 1),
        # El fotograma más largo: si el juego se quedó parado (una carga), la muestra no cuenta.
        "max_frame_ms": round(ordered[-1], 1),
        # Histograma de tiempos de fotograma a 0,1 ms: con él se calcula el 1 % low estándar de toda la
        # partida (no se puede sumar el 1 % bajo de cada muestra).
        "hist": frame_histogram(times),
    }


def frame_histogram(frame_times_ms: list[float]) -> dict[str, int]:
    """{tiempo en ms con 0,1 ms de resolución: cuántos fotogramas}."""
    counts: dict[str, int] = {}
    for t in frame_times_ms:
        key = f"{round(t, 1):.1f}"
        counts[key] = counts.get(key, 0) + 1
    return counts


def decoded_lines(stream):
    """Líneas de texto de la salida de PresentMon, que escribe en UTF-16 LE con
    BOM (comprobado con la versión 2.6.0); se acepta también UTF-8."""
    head = stream.read(2)
    if head == b"\xff\xfe":
        encoding, pending = "utf-16-le", b""
    else:
        encoding, pending = "utf-8", head
    decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
    buffer = decoder.decode(pending)
    while True:
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            yield line.rstrip("\r")
        chunk = stream.read1(65536)
        if not chunk:
            break
        buffer += decoder.decode(chunk)
    if buffer.strip():
        yield buffer


class _Session:
    """Captura en curso: lee la salida de PresentMon y agrupa fotogramas por PID."""

    def __init__(self, proc) -> None:
        self.proc = proc
        self.frames: dict[int, list[float]] = {}
        self.errors: list[str] = []
        self.lock = threading.Lock()
        threading.Thread(target=self._read_frames, daemon=True).start()
        threading.Thread(target=self._read_errors, daemon=True).start()

    def _read_frames(self) -> None:
        pid_col = time_col = None
        for line in decoded_lines(self.proc.stdout):
            cells = line.strip().split(",")
            if time_col is None:
                names = [c.strip().lower() for c in cells]
                time_col = next((names.index(n) for n in FRAME_TIME_COLUMNS if n in names), -1)
                pid_col = names.index("processid") if "processid" in names else -1
                if time_col == -1 or pid_col == -1:
                    self.errors.append(
                        "Formato de salida de PresentMon no reconocido: " + line.strip()[:120]
                    )
                    return
                continue
            try:
                pid, value = int(cells[pid_col]), float(cells[time_col])
            except (IndexError, ValueError):
                continue
            with self.lock:
                bucket = self.frames.setdefault(pid, [])
                if len(bucket) < MAX_FRAMES_PER_PROCESS:
                    bucket.append(value)

    def _read_errors(self) -> None:
        for line in decoded_lines(self.proc.stderr):
            if line.strip():
                self.errors.append(line.strip())

    def drain(self, pid: int) -> list[float]:
        with self.lock:
            return self.frames.pop(pid, [])

    def keep_only(self, pids: set[int]) -> None:
        """Descarta lo acumulado de procesos que no interesan (el resto del escritorio)."""
        with self.lock:
            for pid in [p for p in self.frames if p not in pids]:
                del self.frames[pid]

    def error(self) -> str | None:
        text = " ".join(self.errors).lower()
        if "access denied" in text or "administrative privileges" in text:
            return PERMISSION_HELP
        fmt = next((e for e in self.errors if e.startswith("Formato")), None)
        if fmt:
            return fmt
        if self.proc.poll() is not None:  # la captura debe seguir viva mientras se usa
            detail = " ".join(e for e in self.errors if "warning" not in e.lower())[:200]
            return "PresentMon dejó de capturar. " + detail
        return None


class FpsMeter:
    def __init__(self, tools_dir: Path | None = None, popen=subprocess.Popen,
                 runner=None) -> None:
        self.tools_dir = Path(tools_dir) if tools_dir else None
        self._popen = popen
        self._runner = runner or self._run_quietly
        self._session: _Session | None = None
        self.last_error: str | None = None
        self._retry_after = 0.0

    @staticmethod
    def _run_quietly(cmd: list[str]) -> None:
        try:
            subprocess.run(cmd, capture_output=True, timeout=10, creationflags=_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def executable(self) -> Path | None:
        if self.tools_dir and self.tools_dir.is_dir():
            found = sorted(self.tools_dir.glob("PresentMon*.exe"))
            if found:
                return found[-1]
        on_path = shutil.which("PresentMon")
        return Path(on_path) if on_path else None

    def status(self) -> dict:
        exe = self.executable()
        if exe is None:
            return {"available": False, "executable": None, "reason": NOT_INSTALLED}
        if self.last_error:
            return {"available": False, "executable": str(exe), "reason": self.last_error}
        return {"available": True, "executable": str(exe), "reason": ""}

    def _start(self) -> _Session | None:
        exe = self.executable()
        if exe is None:
            self.last_error = None
            return None
        proc = self._popen(
            [str(exe), "--output_stdout", "--no_console_stats", "--v1_metrics",
             "--session_name", SESSION_NAME, "--stop_existing_session"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW,
        )
        return _Session(proc)

    def measure(self, pid: int) -> dict | None:
        """Estadísticas de fotogramas del proceso desde la llamada anterior."""
        if self._session is None:
            if time.monotonic() < self._retry_after:
                return None  # tras un fallo no se relanza PresentMon en cada muestra
            self._session = self._start()
            return None  # la primera llamada solo inicia la captura
        if (error := self._session.error()):
            self.last_error = error
            self._retry_after = time.monotonic() + RETRY_SECONDS
            self.stop()
            return None
        self.last_error = None
        return frame_stats(self._session.drain(pid))

    def stop(self) -> None:
        """Cierre ordenado: se pide a PresentMon que termine su sesión ETW antes
        de matar el proceso, para no dejar la sesión huérfana."""
        session, self._session = self._session, None
        if session is None:
            return
        exe = self.executable()
        if exe is not None:
            self._runner([str(exe), "--terminate_existing_session",
                          "--session_name", SESSION_NAME])
        try:
            session.proc.wait(timeout=5)
        except (subprocess.TimeoutExpired, AttributeError):
            pass
        if session.proc.poll() is None:
            session.proc.terminate()
            self._runner(["logman", "stop", SESSION_NAME, "-ets"])  # último recurso

    def stop_all_except(self, pids: set[int]) -> None:
        """Sin procesos que medir se detiene la captura; si no, se limpia lo ajeno."""
        if not pids:
            self.stop()
        elif self._session is not None:
            self._session.keep_only(pids)
