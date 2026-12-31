"""Qué está limitando a un juego, a partir de lo medido mientras se jugaba.

Reglas explícitas sobre las muestras reales del registrador. Si faltan datos o
no hay suficientes muestras, se dice; nunca se deduce un diagnóstico de la nada.
"""

from __future__ import annotations

from . import verifier

MIN_SAMPLES = 12
PLAYING_GPU = 40          # por debajo, la muestra es de un menú o una carga


def _avg(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def diagnose(rows: list[dict]) -> dict:
    """Diagnóstico sobre las muestras tomadas con el juego abierto."""
    # Solo juego real (sin cargas, arranque ni Alt+Tab) y con la gráfica trabajando
    playing = verifier._playing(rows)
    if len(playing) < MIN_SAMPLES:
        return {
            "available": False, "samples": len(playing), "causes": [_no_data(len(playing))],
            "reason": (f"Hacen falta al menos {MIN_SAMPLES} muestras jugando (hay {len(playing)}). "
                       "Juega un par de minutos con NEXUS abierto."),
        }
    recent = playing[-120:]
    fps = _avg([r["fps"] for r in recent])
    low = verifier.fps_stats(recent)["fps_1pct_low_avg"]
    gpu = _avg([r.get("gpu_usage_percent") for r in recent])
    cpu = _avg([r.get("cpu_usage_percent") for r in recent])
    core = _avg([r.get("cpu_max_core_percent") for r in recent])
    temp = _avg([r.get("gpu_temperature_c") for r in recent])
    vram_ratio = _avg([r["vram_used_bytes"] / r["vram_total_bytes"] * 100
                       for r in recent if r.get("vram_used_bytes") and r.get("vram_total_bytes")])
    ram = _avg([r.get("ram_usage_percent") for r in recent])

    findings, limit = [], "sin determinar"
    if gpu is not None and gpu >= 93:
        limit = "tarjeta gráfica"
        findings.append(f"La gráfica trabaja al {gpu} % de media: es la que marca los FPS. "
                        "Bajar resolución, escalado o trazado de rayos es lo que más ayuda.")
    elif core is not None and core >= 90 and gpu is not None and gpu < 85:
        limit = "procesador (un núcleo)"
        findings.append(f"Un núcleo del procesador llega al {core} % mientras la gráfica está al {gpu} %: "
                        "limita el procesador. Bajar calidad gráfica apenas subirá los FPS.")
    elif cpu is not None and cpu >= 85 and gpu is not None and gpu < 85:
        limit = "procesador"
        findings.append(f"El procesador va al {cpu} % de media con la gráfica al {gpu} %.")
    elif gpu is not None and gpu < 85:
        if core is None:
            findings.append(f"La gráfica va holgada ({gpu} %) y no hay medición por núcleo todavía: puede ser "
                            "un límite de FPS, la sincronización vertical o el procesador. Las muestras nuevas "
                            "ya incluyen el núcleo más ocupado.")
        else:
            limit = "límite de FPS o sincronización vertical"
            findings.append(f"Ni la gráfica ({gpu} %) ni ningún núcleo ({core} %) están al límite: "
                            "los FPS los está frenando un tope (límite de FPS o sincronización vertical).")
    if vram_ratio is not None and vram_ratio >= 92:
        findings.append(f"La memoria de vídeo está al {vram_ratio} %: casi llena. Provoca tirones y modelos que "
                        "tardan en aparecer; bajar texturas o trazado de rayos la libera.")
    if ram is not None and ram >= 90:
        findings.append(f"La memoria RAM está al {ram} %.")
    if temp is not None and temp >= 83:
        findings.append(f"La gráfica está a {temp} °C de media: cerca del punto en que reduce su rendimiento.")
    if fps and low and low < fps * 0.6:
        findings.append(f"Estabilidad baja: el 1 % de fotogramas más lento va a {low} FPS frente a {fps} de media.")
    return {
        "available": True, "samples": len(recent), "limited_by": limit,
        "fps_avg": fps, "fps_1pct_low_avg": low, "gpu_percent": gpu, "cpu_percent": cpu,
        "cpu_max_core_percent": core, "vram_percent": vram_ratio, "ram_percent": ram, "gpu_temperature_c": temp,
        "findings": findings, "causes": causes(recent),
        "from": recent[0].get("ts"), "to": recent[-1].get("ts"),
        "note": "Calculado con las últimas muestras jugando; mezcla todas las escenas y ajustes de ese periodo.",
    }


# ---------------------------------------------------------------- 0.42: causas, confirmadas o probables
#
# Un uso alto no es por sí solo un cuello de botella: se pide que sea constante (casi todas las muestras) y, para la
# memoria, que además haya bajones. Estados (códigos): confirmed, probable, ruled_out, no_data.

CONFIRMED, PROBABLE, RULED_OUT, NO_DATA = "confirmed", "probable", "ruled_out", "no_data"


def _no_data(samples: int) -> dict:
    return {"cause": "insufficient", "status": NO_DATA,
            "evidence": f"Hay {samples} muestras jugando y hacen falta {MIN_SAMPLES}: no se puede saber la causa."}


def _share(rows: list[dict], test) -> float | None:
    values = [test(r) for r in rows]
    values = [v for v in values if v is not None]
    return sum(1 for v in values if v) / len(values) if values else None


def causes(rows: list[dict]) -> list[dict]:
    """Qué limita, causa por causa, con su evidencia. `rows`: muestras jugando (ya filtradas)."""
    if len(rows) < MIN_SAMPLES:
        return [_no_data(len(rows))]
    out = []
    fps = _avg([r["fps"] for r in rows])
    low = _avg([r.get("fps_1pct_low") for r in rows])
    stutter = bool(fps and low and low < fps * 0.6)
    gpu_busy = _share(rows, lambda r: None if r.get("gpu_usage_percent") is None else r["gpu_usage_percent"] >= 95)
    gpu = _avg([r.get("gpu_usage_percent") for r in rows])
    core_busy = _share(rows, lambda r: None if r.get("cpu_max_core_percent") is None
                       else r["cpu_max_core_percent"] >= 90 and (r.get("gpu_usage_percent") or 0) < 85)
    if gpu_busy is not None:
        status = CONFIRMED if gpu_busy >= 0.7 else PROBABLE if gpu and gpu >= 90 else RULED_OUT
        out.append({"cause": "gpu", "status": status,
                    "evidence": f"La gráfica pasa del 95 % en el {round(gpu_busy * 100)} % de las muestras "
                                f"(media {gpu} %)."})
    if core_busy is not None:
        status = CONFIRMED if core_busy >= 0.6 else PROBABLE if core_busy >= 0.3 else RULED_OUT
        out.append({"cause": "cpu", "status": status,
                    "evidence": f"Un núcleo al 90 % o más con la gráfica por debajo del 85 % en el "
                                f"{round(core_busy * 100)} % de las muestras."})
    vram_full = _share(rows, lambda r: None if not (r.get("vram_used_bytes") and r.get("vram_total_bytes"))
                       else r["vram_used_bytes"] / r["vram_total_bytes"] >= 0.95)
    if vram_full is not None:
        status = (CONFIRMED if vram_full >= 0.3 and stutter else PROBABLE if vram_full >= 0.3 else RULED_OUT)
        share = round(vram_full * 100)
        out.append({"cause": "vram", "status": status,
                    "evidence": f"Memoria de vídeo al 95 % o más en el {share} % de las muestras, con bajones fuertes."
                    if stutter else f"Memoria de vídeo al 95 % o más en el {share} % de las muestras; sin bajones que "
                                    "lo confirmen."})
    ram_full = _share(rows, lambda r: None if r.get("ram_usage_percent") is None else r["ram_usage_percent"] >= 92)
    if ram_full is not None:
        status = CONFIRMED if ram_full >= 0.3 and stutter else PROBABLE if ram_full >= 0.3 else RULED_OUT
        share = round(ram_full * 100)
        out.append({"cause": "ram", "status": status,
                    "evidence": f"RAM al 92 % o más en el {share} % de las muestras, con bajones fuertes." if stutter
                    else f"RAM al 92 % o más en el {share} % de las muestras; sin bajones que lo confirmen."})
    throttled = _share(rows, lambda r: r.get("gpu_thermal_slowdown"))
    temp = _avg([r.get("gpu_temperature_c") for r in rows])
    if throttled is not None:
        status = CONFIRMED if throttled >= 0.2 else PROBABLE if throttled > 0 else RULED_OUT
        out.append({"cause": "thermal", "status": status,
                    "evidence": f"La gráfica bajó relojes por calor en el {round(throttled * 100)} % de las muestras."})
    elif temp is not None:
        out.append({"cause": "thermal", "status": RULED_OUT if temp < 83 else PROBABLE,
                    "evidence": f"Gráfica a {temp} °C de media; esta tarjeta no dice si baja relojes por calor."})
    values = [r["fps"] for r in rows if r.get("fps")]
    if values and gpu is not None and gpu < 85:
        mean = sum(values) / len(values)
        spread = (sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5
        flat = spread <= max(1.0, mean * 0.03)
        busy_core = core_busy is not None and core_busy >= 0.3
        status = CONFIRMED if flat and not busy_core else PROBABLE if not busy_core else RULED_OUT
        out.append({"cause": "fps_cap", "status": status,
                    "evidence": f"Gráfica al {gpu} % y FPS clavados en torno a {round(mean)}: lo frena un tope (límite "
                                "de FPS o V-Sync)." if flat else
                    f"Gráfica al {gpu} % y FPS variables en torno a {round(mean)}: puede haber un tope que no siempre "
                    "se alcanza."})
    if not any(c["status"] in (CONFIRMED, PROBABLE) for c in out):
        out.append({"cause": "undetermined", "status": NO_DATA,
                    "evidence": "Con estas muestras ninguna causa destaca: no se puede decir qué limita."})
    return out

