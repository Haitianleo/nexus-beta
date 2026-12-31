"""Curva de ventiladores gestionada por NEXUS Service.

Cada dos segundos lee la temperatura del procesador y fija la velocidad de los
ventiladores elegidos según una curva. Reglas de seguridad:

- Solo puede pedir MÁS refrigeración que el mínimo (nunca por debajo del 40 %).
- Si no hay lectura de temperatura, pone los ventiladores al 100 %.
- Al desactivarla o detenerse el servicio, devuelve el control a la placa base.

La orden es «por software»: no se graba en la BIOS. Tras un reinicio, la placa
manda hasta que el servicio arranca y vuelve a aplicar la curva guardada.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

MIN_PERCENT = 40
DEFAULT_POINTS = [[50, 45], [60, 60], [70, 80], [78, 100]]  # (°C, %)
INTERVAL_SECONDS = 2.0
MAX_CONTROLS = 8


def validate_points(points) -> list[list[int]]:
    """Curva válida: de 2 a 8 puntos, temperatura creciente y porcentaje que no baja."""
    if not isinstance(points, list) or not 2 <= len(points) <= 8:
        raise ValueError("La curva necesita entre 2 y 8 puntos")
    clean = []
    for point in points:
        if (not isinstance(point, (list, tuple)) or len(point) != 2
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in point)):
            raise ValueError("Cada punto es [temperatura, porcentaje]")
        temperature, percent = int(point[0]), int(point[1])
        if not 20 <= temperature <= 100 or not MIN_PERCENT <= percent <= 100:
            raise ValueError(f"Temperatura de 20 a 100 °C y porcentaje de {MIN_PERCENT} a 100")
        if clean and (temperature <= clean[-1][0] or percent < clean[-1][1]):
            raise ValueError("La curva debe subir: más temperatura, más ventilador")
        clean.append([temperature, percent])
    if clean[-1][1] != 100:
        raise ValueError("El último punto debe llegar al 100 %")
    return clean


def target_percent(temperature: float | None, points: list[list[int]]) -> int:
    """Porcentaje para una temperatura. Sin lectura, al máximo."""
    if temperature is None:
        return 100
    if temperature <= points[0][0]:
        return max(MIN_PERCENT, points[0][1])
    for (low_t, low_p), (high_t, high_p) in zip(points, points[1:]):
        if temperature <= high_t:
            span = (temperature - low_t) / (high_t - low_t)
            return max(MIN_PERCENT, round(low_p + span * (high_p - low_p)))
    return 100


class FanCurve:
    def __init__(self, sensors, config_path: Path, log=None) -> None:
        self.sensors = sensors
        self.config_path = Path(config_path)
        self._log = log or (lambda message: None)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.enabled = False
        self.controls: list[str] = []
        self.points = [list(p) for p in DEFAULT_POINTS]
        self.last_temperature: float | None = None
        self.last_percent: int | None = None
        self.error: str | None = None
        self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(self.config_path.read_text(encoding="utf-8"))
            self.points = validate_points(saved.get("points", DEFAULT_POINTS))
            self.controls = [str(c) for c in saved.get("controls", [])][:MAX_CONTROLS]
            self.enabled = bool(saved.get("enabled")) and bool(self.controls)
        except (OSError, ValueError, AttributeError):
            pass  # sin configuración guardada: desactivada

    def _save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(
            {"enabled": self.enabled, "controls": self.controls, "points": self.points}),
            encoding="utf-8")

    def status(self) -> dict:
        try:
            available = self.sensors.controls()
        except Exception as exc:
            return {"available": False, "detail": f"{type(exc).__name__}: {exc}", "controls": [],
                    "enabled": False}
        with self._lock:
            return {
                "available": bool(available), "controls": available, "enabled": self.enabled,
                "selected": list(self.controls), "points": [list(p) for p in self.points],
                "minimum_percent": MIN_PERCENT, "last_temperature_c": self.last_temperature,
                "last_percent": self.last_percent, "error": self.error,
            }

    def configure(self, enabled: bool, controls: list[str], points=None) -> dict:
        known = {c["id"] for c in self.sensors.controls()}
        unknown = [c for c in controls if c not in known]
        if unknown:
            raise ValueError(f"Ventilador desconocido: {unknown[0][:60]}")
        if enabled and not controls:
            raise ValueError("Elige al menos un ventilador")
        fresh = validate_points(points) if points is not None else None
        with self._lock:
            released = [c for c in self.controls if c not in controls or not enabled]
            self.enabled = bool(enabled)
            self.controls = list(controls)
            if fresh is not None:
                self.points = fresh
            self.last_percent = None
            self._save()
        if released:
            self.sensors.release_controls(released)  # vuelven a manos de la placa
        self._log(f"Curva de ventiladores: activa={enabled}, ventiladores={len(controls)}")
        self.tick()
        return self.status()

    def tick(self) -> None:
        """Una pasada: leer la temperatura y ajustar. Los fallos no detienen el bucle."""
        with self._lock:
            if not self.enabled:
                return
            controls, points = list(self.controls), self.points
        try:
            temperature = (self.sensors.read().get("cpu") or {}).get("temperature_c")
            percent = target_percent(temperature, points)
            with self._lock:
                previous = self.last_percent
                self.last_temperature = temperature
            # Subir se aplica al instante; bajar, solo si la diferencia es clara,
            # para que el ventilador no oscile con cada grado.
            if previous is None or percent > previous or previous - percent >= 5:
                for control in controls:
                    self.sensors.set_control(control, percent)
                with self._lock:
                    self.last_percent = percent
            self.error = None
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"

    def start(self) -> None:
        def loop() -> None:
            while not self._stop.wait(INTERVAL_SECONDS):
                self.tick()

        self._thread = threading.Thread(target=loop, daemon=True, name="nexus-fan-curve")
        self._thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        with self._lock:
            controls = list(self.controls)
        try:
            self.sensors.release_controls(controls)
        except Exception:
            pass
