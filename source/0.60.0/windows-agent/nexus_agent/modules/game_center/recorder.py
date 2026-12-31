"""Historial de rendimiento: muestras reales mientras hay un juego abierto.

Cada muestra se anexa a history/<id>.jsonl. Los FPS proceden de PresentMon
(ver fps.py); si no puede medir, el campo `fps` es null: nunca se estima a
partir de otras métricas.
"""

from __future__ import annotations

import json
import statistics
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil

from nexus_agent.modules.pc_control import metrics

from .gameplay import gameplay_rows, one_percent_low, why_not_gameplay

MAX_TRACKED_PROCESSES = 4
# Límites en disco por juego, para que nada crezca sin fin (lo viejo se borra solo):
# tiempos de fotograma: la última hora de juego, lo que usa el 1 % low (0,25-0,75 MB por hora);
# historial: las últimas 20 000 muestras (~28 h de juego, ~200 KB por hora), lo máximo que pide la app.
FRAMES_MAX_BYTES = 1_500_000
FRAMES_KEEP = 720
HISTORY_MAX_BYTES = 8_000_000
HISTORY_KEEP = 20_000
FPS_NOTE = "FPS no disponibles: no hay medidor de fotogramas (PresentMon) configurado."


def default_sampler() -> dict:
    gpu = (metrics.gpus()["gpus"] or [None])[0]
    return {
        "gpu_usage_percent": gpu and gpu["usage_percent"],
        "vram_used_bytes": gpu and gpu["vram_used_bytes"],
        "vram_total_bytes": gpu and gpu["vram_total_bytes"],
        "gpu_temperature_c": gpu and gpu["temperature_c"],
        "gpu_power_watts": gpu and gpu["power_watts"],
        # 0.42: si la gráfica está bajando relojes por calor (solo NVIDIA, por NVML): la limitación térmica REAL
        "gpu_thermal_slowdown": gpu and gpu.get("thermal_slowdown"),
        "cpu_usage_percent": psutil.cpu_percent(interval=None),
        # El núcleo más ocupado: un juego puede estar limitado por un solo hilo
        # aunque la media del procesador sea baja.
        "cpu_max_core_percent": max(psutil.cpu_percent(interval=None, percpu=True) or [0.0]),
        "ram_usage_percent": psutil.virtual_memory().percent,
    }


def _trim(path: Path, max_bytes: int, keep: int) -> None:
    """Si el archivo pasa de max_bytes, se queda con sus últimas `keep` líneas (lo viejo se borra)."""
    try:
        if path.stat().st_size <= max_bytes:
            return
        lines = path.read_text(encoding="utf-8").splitlines()[-keep:]
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _foreground_pid() -> int | None:
    """Proceso dueño de la ventana en primer plano (Windows)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value or None


def _stats(values: list) -> dict | None:
    values = [v for v in values if v is not None]
    if not values:
        return None
    return {"avg": round(sum(values) / len(values), 1), "max": max(values)}


class PerformanceRecorder:
    def __init__(self, library, history_dir: Path, sampler=default_sampler,
                 interval_seconds: float = 5, fps_meter=None, foreground_pid=None, clock=time.time) -> None:
        self.library = library
        self.history_dir = Path(history_dir)
        self._sampler = sampler
        self.interval = interval_seconds
        self.fps_meter = fps_meter
        # Proceso de la ventana en primer plano; sin él (None) la muestra no dice nada de eso.
        self._foreground_pid = foreground_pid
        self._clock = clock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _session_seconds(self, procs: list[dict]) -> int | None:
        """Segundos desde que arrancó el juego (su proceso más antiguo)."""
        starts = [p["create_time"] for p in procs if p.get("create_time")]
        if not starts:
            for p in procs:
                try:
                    starts.append(psutil.Process(p["pid"]).create_time())
                except (psutil.Error, KeyError, TypeError, ValueError):
                    continue
        return int(self._clock() - min(starts)) if starts else None

    def _path(self, game_id: str) -> Path:
        return self.history_dir / f"{game_id}.jsonl"

    def latest_recorded(self, game_ids) -> str | None:
        """El registro local más reciente que todavía pertenece a la biblioteca."""
        newest, found = -1, None
        for game_id in game_ids:
            try:
                info = self._path(game_id).stat()
            except OSError:
                continue
            if info.st_size and info.st_mtime_ns > newest:
                newest, found = info.st_mtime_ns, game_id
        return found

    def sample_once(self) -> list[dict]:
        running = self.library.running()
        if self.fps_meter:  # detiene las capturas de juegos que ya se cerraron
            self.fps_meter.stop_all_except(
                {p["pid"] for procs in running.values() for p in procs[:MAX_TRACKED_PROCESSES]})
        if not running:
            return []
        base = self._sampler()
        rows = []
        self.history_dir.mkdir(parents=True, exist_ok=True)
        for game_id, procs in running.items():
            # Un juego suele tener varios procesos (lanzador, ejecutable real,
            # antitrampas): se miden todos y vale el que de verdad presenta fotogramas.
            frames = None
            if self.fps_meter:
                measured = [self.fps_meter.measure(p["pid"]) for p in procs[:MAX_TRACKED_PROCESSES]]
                frames = max((m for m in measured if m), key=lambda m: m["frames"], default=None)
            row = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "fps": frames and frames["fps"],
                "fps_1pct_low": frames and frames["fps_1pct_low"],
                "max_frame_ms": frames and frames.get("max_frame_ms"),
                # Para no contar cargas, arranque ni Alt+Tab (ver gameplay.py)
                "foreground": self._foreground_pid() in {p.get("pid") for p in procs} if self._foreground_pid else None,
                "session_seconds": self._session_seconds(procs),
                **base,
                "game_memory_bytes": sum(p.get("memory_bytes") or 0 for p in procs),
            }
            with self._path(game_id).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
            _trim(self._path(game_id), HISTORY_MAX_BYTES, HISTORY_KEEP)
            if frames and frames.get("hist"):
                # Los tiempos de fotograma van aparte (para el 1 % low estándar) y no inflan el historial.
                self._append_frames(game_id, {"ts": row["ts"], "hist": frames["hist"]})
            rows.append({"game_id": game_id, **row})
        return rows

    def _frames_path(self, game_id: str) -> Path:
        return self.history_dir / f"{game_id}.frames.jsonl"

    def _append_frames(self, game_id: str, line: dict) -> None:
        path = self._frames_path(game_id)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, separators=(",", ":")) + "\n")
        _trim(path, FRAMES_MAX_BYTES, FRAMES_KEEP)

    def _frame_index(self, game_id: str, timestamps: set[str]) -> dict:
        path = self._frames_path(game_id)
        if not path.is_file() or not timestamps:
            return {}
        result = {}
        with path.open(encoding="utf-8") as fh:
            for text in fh:
                try:
                    line = json.loads(text)
                except ValueError:
                    continue
                if line.get("ts") in timestamps:
                    result[line["ts"]] = line.get("hist") or {}
        return result

    def _histograms(self, game_id: str, timestamps: set[str]) -> list[dict]:
        return list(self._frame_index(game_id, timestamps).values())

    def measurements(self, game_id: str, limit: int = 720) -> list[dict]:
        """Uso interno del verificador. No publicar los histogramas en la API."""
        rows = self.history(game_id, limit)
        frames = self._frame_index(game_id, {r["ts"] for r in rows})
        for row in rows:
            row["_frames"] = frames.get(row["ts"])
        return rows

    def history(self, game_id: str, limit: int = 720) -> list[dict]:
        path = self._path(game_id)
        if not path.is_file():
            return []
        with path.open(encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        return rows[-limit:]

    def fps_note(self) -> str:
        if self.fps_meter is None:
            return FPS_NOTE
        return self.fps_meter.status()["reason"]

    def summary(self, game_id: str, limit: int = 720) -> dict:
        rows = self.history(game_id, limit)
        col = lambda key: [r.get(key) for r in rows]  # noqa: E731
        # FPS solo de juego real: sin cargas, arranque ni Alt+Tab (ver gameplay.py)
        playing = gameplay_rows(rows)
        fps = [r["fps"] for r in playing]
        lows = [r["fps_1pct_low"] for r in playing if r.get("fps_1pct_low") is not None]
        excluded = sum(1 for r in rows if r.get("fps")) - len(playing)
        # 1 % low estándar sobre todos los fotogramas de juego real, si hay sus tiempos guardados.
        # Si no (historial antiguo), «FPS bajos típicos»: la mediana del 1 % bajo de cada muestra.
        hist = self._histograms(game_id, {r["ts"] for r in playing})
        standard = one_percent_low(hist) if len(hist) == len(playing) else None
        return {
            "samples": len(rows),
            "interval_seconds": self.interval,
            "from": rows[0]["ts"] if rows else None,
            "to": rows[-1]["ts"] if rows else None,
            "fps": (
                {"avg": round(sum(fps) / len(fps), 1), "min": min(fps), "max": max(fps),
                 "samples": len(fps)} if fps else None
            ),
            "fps_1pct_low": standard if standard is not None else (
                round(statistics.median(lows), 1) if lows else None),
            # «1pct»: 1 % low estándar; «typical»: FPS bajos típicos (no se puede llamar 1 % low)
            "fps_low_method": "1pct" if standard is not None else ("typical" if lows else None),
            # Últimas 60 muestras, con huecos donde el filtro descartó la lectura.
            "fps_trace": [
                [row["ts"], row["fps"] if why_not_gameplay(row) is None else None]
                for row in rows[-60:]
            ],
            "fps_excluded": excluded,      # muestras de carga, arranque o segundo plano que no cuentan
            "fps_note": "" if fps else self.fps_note(),
            "gpu_usage_percent": _stats(col("gpu_usage_percent")),
            "vram_used_bytes": _stats(col("vram_used_bytes")),
            "vram_total_bytes": next((v for v in col("vram_total_bytes") if v), None),
            "gpu_temperature_c": _stats(col("gpu_temperature_c")),
            "gpu_power_watts": _stats(col("gpu_power_watts")),
            "cpu_usage_percent": _stats(col("cpu_usage_percent")),
            "cpu_max_core_percent": _stats(col("cpu_max_core_percent")),
            "ram_usage_percent": _stats(col("ram_usage_percent")),
        }

    # ---- hilo de muestreo (lo arranca el agente al iniciar el servidor)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            from nexus_agent.core import lifecycle
            while not self._stop.wait(self.interval):
                if lifecycle.current().blocked():      # cerrándose: no se empieza otra muestra
                    if self.fps_meter:
                        self.fps_meter.stop_all_except(set())
                    continue
                try:
                    self.sample_once()
                except Exception:  # una lectura fallida no detiene el historial
                    pass

        self._thread = threading.Thread(target=loop, name="nexus-recorder", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=15)                     # que no quede una línea del historial a medias
        if self.fps_meter:
            self.fps_meter.stop_all_except(set())
