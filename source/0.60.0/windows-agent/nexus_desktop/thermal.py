"""¿Temperatura peligrosa mientras se juega? Solo si de verdad lo es.

Que un procesador llegue a su temperatura máxima de funcionamiento (Tjmax) es normal: los Ryzen 7000
están diseñados para trabajar a 95 °C todo el tiempo. Por eso NEXUS no avisa por llegar, sino por
**pasarse** de la Tjmax de ese modelo durante más de un minuto de juego. En la tarjeta gráfica (NVIDIA)
manda la propia tarjeta: avisa si lleva más de un minuto frenando por calor (motivo «thermal slowdown»
de NVML) o por encima del umbral a partir del que se frena.

Si el modelo de procesador no está en la tabla, no se avisa de su temperatura: mejor callar que dar
una falsa alarma con un límite supuesto.

Fuentes de la tabla (fichas oficiales, consultadas el 21-11-2026):
- AMD: Ryzen 7 7700X 95 °C; Ryzen 7 7800X3D y Ryzen 9 7950X3D 89 °C («las 7000 X3D, 6 °C menos que las
  95 °C del resto de Zen 4»); Ryzen 7 9800X3D 95 °C (igual que las Ryzen 9000 sin X3D); Ryzen 7 5800X
  90 °C; Ryzen 5 5600X 95 °C; Ryzen 7 5800X3D 90 °C; Ryzen 5 5600 y Ryzen 7 5700X 90 °C.
- Intel: Core i7-12700K e i9-14900K/KF, TJUNCTION 100 °C; Core Ultra 9 285K 105 °C.
- NVIDIA: NVML, umbral NVML_TEMPERATURE_THRESHOLD_SLOWDOWN y motivos de bajada de reloj 0x20/0x40.
"""

from __future__ import annotations

import re

SUSTAIN_SECONDS = 60          # más de un minuto seguido: un pico de un segundo no es un problema
MARGIN_C = 1                  # «pasarse»: al menos 1 °C por encima de la Tjmax

# (patrón sobre el nombre del procesador, Tjmax en °C). El primero que encaje manda.
CPU_LIMITS: list[tuple[str, int]] = [
    # AMD Ryzen 7000 (Zen 4, escritorio): las X3D 89 °C, el resto 95 °C
    (r"Ryzen \d+ 7\d{2}0X3D\b", 89),
    (r"Ryzen \d+ 7\d{2}0(X|)\b(?!3D)", 95),
    # AMD Ryzen 9000 (Zen 5, escritorio): 95 °C, también las X3D
    (r"Ryzen \d+ 9\d{2}0X3D\b", 95),
    (r"Ryzen \d+ 9\d{2}0(X|)\b", 95),
    # AMD Ryzen 5000: cada modelo con su valor (no es igual en toda la serie)
    (r"Ryzen 7 5800X3D\b", 90),
    (r"Ryzen 7 5800X\b", 90),
    (r"Ryzen 5 5600X\b", 95),
    (r"Ryzen 5 5600\b(?!X)", 90),
    (r"Ryzen 7 5700X\b(?!3D)", 90),
    # Intel Core de 12.ª a 14.ª generación de escritorio (sin sufijo de portátil): TJUNCTION 100 °C
    (r"Core\(TM\) i[3579]-1[234]\d{3}(K|KF|KS|F|)\b", 100),
    (r"Core i[3579]-1[234]\d{3}(K|KF|KS|F|)\b", 100),
    # Intel Core Ultra 200S de escritorio: 105 °C
    (r"Core\(TM\) Ultra [579] 2\d{2}(K|KF|F|)\b", 105),
    (r"Core Ultra [579] 2\d{2}(K|KF|F|)\b", 105),
]


def cpu_tjmax(name: str | None) -> int | None:
    text = str(name or "")
    for pattern, limit in CPU_LIMITS:
        if re.search(pattern, text, re.IGNORECASE):
            return limit
    return None


class ThermalWatch:
    """Lleva la cuenta de cuánto tiempo seguido va cada componente demasiado caliente."""

    def __init__(self) -> None:
        self._since: dict[str, float] = {}
        self._warned: set[str] = set()       # una vez por partida y componente

    def step(self, status: dict | None, playing: bool, now: float) -> list[dict]:
        """Avisos que tocan ahora: [{"part": "cpu"|"gpu", "temp": °C, "limit": °C, "reason": ...}]."""
        if not playing or not status:
            self._since.clear()
            if not playing:
                self._warned.clear()          # partida nueva, aviso nuevo si vuelve a pasar
            return []
        hot = {}
        cpu = status.get("cpu") or {}
        limit = cpu_tjmax(cpu.get("name"))
        temp = cpu.get("temperature_c")
        if limit and isinstance(temp, (int, float)) and temp >= limit + MARGIN_C:
            hot["cpu"] = {"part": "cpu", "temp": round(temp), "limit": limit, "reason": "tjmax"}
        for gpu in (status.get("gpu") or {}).get("gpus") or []:
            temp, slowdown = gpu.get("temperature_c"), gpu.get("slowdown_temp_c")
            over = isinstance(temp, (int, float)) and isinstance(slowdown, (int, float)) and temp >= slowdown
            if gpu.get("thermal_slowdown") or over:
                hot.setdefault("gpu", {"part": "gpu", "temp": temp, "limit": slowdown,
                                       "reason": "slowdown" if gpu.get("thermal_slowdown") else "threshold"})
        for part in list(self._since):
            if part not in hot:
                del self._since[part]          # se enfrió: la cuenta vuelve a empezar
        warnings = []
        for part, info in hot.items():
            start = self._since.setdefault(part, now)
            if now - start >= SUSTAIN_SECONDS and part not in self._warned:
                self._warned.add(part)
                warnings.append(info)
        return warnings
