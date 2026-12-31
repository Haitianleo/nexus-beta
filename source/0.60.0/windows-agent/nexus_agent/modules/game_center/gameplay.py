"""¿Es esta muestra de juego real? La misma regla para todas las cifras de FPS de NEXUS.

Las muestras de 5 s del registrador también caen en pantallas de carga, en los primeros
segundos tras abrir el juego o con el juego en segundo plano (Alt+Tab). Esas muestras
dan cifras sin sentido —en Phantom Blade Zero, «mínimo 5 FPS» y «1 % más bajo 0,4 FPS»
entre muestras de 40–60 FPS— y no dicen nada del rendimiento al jugar. Se descartan:

- los primeros WARMUP_SECONDS segundos de cada partida (arranque, vídeos, menú principal);
- las muestras con el juego fuera de primer plano;
- las que tienen un fotograma de STALL_MS o más (el juego se quedó parado: una carga);
- en el historial antiguo, que no guardaba esos datos: las de 1 % bajo por debajo del
  STALL_RATIO de su propia media (un corte así es una carga, no tirones de juego).
"""

from __future__ import annotations

WARMUP_SECONDS = 30
STALL_MS = 1000
STALL_RATIO = 0.10


def why_not_gameplay(row: dict) -> str | None:
    """Motivo para descartar la muestra, o None si es de juego real."""
    fps = row.get("fps")
    if not fps:
        return "sin FPS"
    if row.get("foreground") is False:
        return "juego en segundo plano"
    seconds = row.get("session_seconds")
    if seconds is not None and seconds < WARMUP_SECONDS:
        return "primeros segundos de la partida"
    longest = row.get("max_frame_ms")
    if longest is not None and longest >= STALL_MS:
        return "pantalla de carga"
    low = row.get("fps_1pct_low")
    if longest is None and low is not None and low < fps * STALL_RATIO:
        return "pantalla de carga"
    return None


def gameplay_rows(rows: list[dict]) -> list[dict]:
    return [r for r in rows if why_not_gameplay(r) is None]


def one_percent_low(histograms: list[dict]) -> float | None:
    """1 % low estándar: la media de FPS del 1 % de fotogramas más lentos de todos los fotogramas.

    Es el método «por número de fotogramas» (el clásico de CapFrameX): con 1000 fotogramas, la
    media de los 10 más lentos. Se calcula sobre los histogramas (0,1 ms) de las muestras de juego real.
    """
    merged: dict[float, int] = {}
    for hist in histograms:
        for key, count in (hist or {}).items():
            try:
                ms = float(key)
            except (TypeError, ValueError):
                continue
            if ms > 0 and isinstance(count, int) and count > 0:
                merged[ms] = merged.get(ms, 0) + count
    total = sum(merged.values())
    if total < 100:                       # con menos de 100 fotogramas no hay un 1 % que medir
        return None
    wanted = max(1, round(total * 0.01))
    taken, time_ms = 0, 0.0
    for ms in sorted(merged, reverse=True):
        use = min(merged[ms], wanted - taken)
        taken += use
        time_ms += use * ms
        if taken >= wanted:
            break
    return round(1000 * taken / time_ms, 1)
