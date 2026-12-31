"""Optimización recomendada para este PC (0.41): cruza el hardware, el juego y lo medido al jugar.

No inventa un plan nuevo: parte de las filas del plan de «Optimizar» (ajustes que NEXUS conoce, con su valor actual,
el propuesto, el método, su estado y su aviso de riesgo) y decide, para ESTE ordenador, cuáles merecen la pena y por
qué. Lo medido manda sobre lo estimado: con muestras de juego se sabe qué limita los FPS; sin ellas, solo se habla
de lo que el hardware deja ver (VRAM frente a resolución, gráfica integrada, disco mecánico…) y se marca como
estimado.

Nunca promete FPS: el beneficio solo se da como medido si lo dicen las mediciones de este PC.
"""

from __future__ import annotations

from nexus_agent.modules.game_center.gameplay import gameplay_rows

from . import optimizer, verifier

# Métodos que no tocan el juego (controlador de la gráfica y Windows): su efecto no depende de que el juego obedezca.
EXTERNAL_METHODS = {optimizer.NVIDIA, optimizer.WINDOWS, *optimizer.DRIVER_METHODS.values()}

# Códigos (la ventana los traduce a texto); STATUS_TEXT es lo que se lee.
RECOMMENDED, OPTIONAL, NOT_RECOMMENDED, INCOMPATIBLE, UNTESTED = (
    "recommended", "optional", "not_recommended", "incompatible", "untested")
STATUS_TEXT = {RECOMMENDED: "Recomendado", OPTIONAL: "Opcional", NOT_RECOMMENDED: "No recomendado",
               INCOMPATIBLE: "No compatible", UNTESTED: "No comprobado"}
MEASURED, REAL, ESTIMATED = "measured", "real", "estimated"

FILTERING = "Filtrado de texturas"
CPU_HOT = 98            # °C: casi en el máximo de los procesadores de escritorio y portátil (95-105 °C)
# Qué alivia bajar cada categoría (y qué se pierde). «baja», «baja un poco» o «igual».
LOAD = {
    "Texturas": ({"vram": "baja", "ram": "baja un poco", "gpu": "igual", "cpu": "igual"},
                 "texturas menos nítidas de cerca"),
    "Sombras": ({"gpu": "baja", "cpu": "baja un poco", "vram": "baja un poco", "ram": "igual"},
                "sombras más simples o más borrosas"),
    "Efectos": ({"gpu": "baja", "cpu": "baja un poco", "vram": "igual", "ram": "igual"},
                "humo, fuego y partículas más simples"),
    "Iluminación": ({"gpu": "baja", "cpu": "igual", "vram": "baja un poco", "ram": "igual"},
                    "luz indirecta más plana"),
    "Reflejos": ({"gpu": "baja", "cpu": "igual", "vram": "igual", "ram": "igual"}, "reflejos menos precisos"),
    "Oclusión ambiental": ({"gpu": "baja", "cpu": "igual", "vram": "igual", "ram": "igual"},
                           "menos sombra en rincones y uniones"),
    "Ray tracing": ({"gpu": "baja", "cpu": "baja un poco", "vram": "baja", "ram": "igual"},
                    "luz, sombras y reflejos menos realistas"),
    "Antialiasing": ({"gpu": "baja", "cpu": "igual", "vram": "baja un poco", "ram": "igual"},
                     "bordes con más dientes de sierra"),
    "Distancia de dibujado": ({"cpu": "baja", "gpu": "baja un poco", "vram": "baja un poco", "ram": "baja un poco"},
                              "lo lejano aparece más tarde"),
    "Geometría y detalle": ({"cpu": "baja", "gpu": "baja", "vram": "baja un poco", "ram": "igual"},
                            "modelos y escenarios con menos detalle"),
    "Materiales": ({"gpu": "baja", "cpu": "igual", "vram": "baja un poco", "ram": "igual"},
                   "superficies menos detalladas"),
    "Pelo": ({"gpu": "baja", "cpu": "igual", "vram": "igual", "ram": "igual"}, "pelo más simple"),
    # El filtrado de texturas (anisotrópico) no ocupa memoria de vídeo: cuesta un poco de gráfica.
    FILTERING: ({"gpu": "baja un poco", "cpu": "igual", "vram": "igual", "ram": "igual"},
                "texturas algo más borrosas vistas en ángulo"),
    "Escala de resolución": ({"gpu": "baja", "cpu": "igual", "vram": "baja", "ram": "igual"}, "imagen menos nítida"),
    "Resolución": ({"gpu": "baja", "cpu": "igual", "vram": "baja", "ram": "igual"}, "imagen menos nítida"),
    "DLSS": ({"gpu": "baja", "cpu": "igual", "vram": "igual", "ram": "igual"},
             "algo menos de nitidez que la resolución nativa"),
    "FSR": ({"gpu": "baja", "cpu": "igual", "vram": "igual", "ram": "igual"},
            "algo menos de nitidez que la resolución nativa"),
    "XeSS": ({"gpu": "baja", "cpu": "igual", "vram": "igual", "ram": "igual"},
             "algo menos de nitidez que la resolución nativa"),
    "Calidad general": ({"gpu": "baja", "cpu": "baja un poco", "vram": "baja", "ram": "igual"},
                        "todo el apartado gráfico un nivel por debajo"),
}
SCALERS = {"DLSS": "DLSS (superresolución)", "FSR": "FSR (superresolución)", "XeSS": "XeSS"}


def _avg(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def measure(rows: list[dict]) -> dict:
    """Resumen de lo medido jugando (solo juego real, sin menús ni cargas). Lo que no se midió, None."""
    rows = verifier._playing(rows)
    if not rows:
        return {"samples": 0}
    fps = _avg([r.get("fps") for r in rows])
    vram = [r["vram_used_bytes"] for r in rows if r.get("vram_used_bytes")]
    return {
        "samples": len(rows), "fps_avg": fps, "fps_1pct_low": verifier.fps_stats(rows, minimum=1)["fps_1pct_low_avg"],
        "frametime_ms": round(1000 / fps, 2) if fps else None,
        "worst_frame_ms": _avg([r.get("max_frame_ms") for r in rows]),
        "gpu_percent": _avg([r.get("gpu_usage_percent") for r in rows]),
        "cpu_percent": _avg([r.get("cpu_usage_percent") for r in rows]),
        "cpu_max_core_percent": _avg([r.get("cpu_max_core_percent") for r in rows]),
        "ram_percent": _avg([r.get("ram_usage_percent") for r in rows]),
        "vram_used_gb": round(sum(vram) / len(vram) / 1024 ** 3, 2) if vram else None,
        "gpu_temperature_c": _avg([r.get("gpu_temperature_c") for r in rows]),
        "gpu_power_watts": _avg([r.get("gpu_power_watts") for r in rows]),
    }


def benchmark(history: list[dict], since: str | None) -> dict:
    """Antes y después del último cambio aplicado. Solo se atribuye una mejora si la diferencia es clara."""
    if not since:
        return {"available": False, "reason": "NEXUS no ha aplicado cambios en este juego todavía."}
    before_rows = [r for r in history if r.get("ts", "") < since][-120:]
    after_rows = [r for r in history if r.get("ts", "") >= since]
    before, after = measure(before_rows), measure(after_rows)
    verdict = verifier.compare(verifier.fps_stats(before_rows), verifier.fps_stats(after_rows))
    evaluation = verifier.evaluate_change(verifier.fps_stats(before_rows), verifier.fps_stats(after_rows))
    text = {verifier.RISES: "Mejora medida y clara después del cambio.",
            verifier.FLAT: "Sin una diferencia clara: NEXUS no se atribuye ninguna mejora.",
            verifier.UNCLEAR: "Todavía no hay mediciones suficientes para decir si cambió algo."}[verdict]
    return {"available": True, "since": since, "before": before, "after": after, "verdict": verdict,
            "comparable": min(before["samples"], after["samples"]) >= verifier.MIN_SAMPLES
                          and verdict != verifier.UNCLEAR,
            "credited": evaluation["positive"], "text": (text if evaluation["state"] == "flat" else evaluation["message"]), "evaluation": evaluation,
            "note": "Medido con PresentMon y los sensores mientras se jugaba. Mezcla las escenas jugadas en cada tramo."}


def pressures(hw: dict, diagnosis: dict, game_drive: str | None, texture_level: int | None,
              texture_cap: tuple[int, str] | None) -> dict:
    """Qué está apretado en este PC con este juego, y de dónde se sabe (medido, real o estimado)."""
    measured = bool(diagnosis.get("available"))
    limit = diagnosis.get("limited_by") or ""
    out: dict[str, dict] = {}
    causes = {c["cause"]: c for c in diagnosis.get("causes") or []}
    if measured and causes:
        # 0.42: causa por causa. Gráfica, procesador y tope cuentan también como probables (confianza media); la
        # memoria y el calor solo confirmados: un uso alto sin bajones no es un cuello de botella.
        for cause, key, probable_ok in (("gpu", "gpu", True), ("cpu", "cpu", True), ("fps_cap", "cap", True),
                                        ("vram", "vram", False), ("ram", "ram", False), ("thermal", "heat", False)):
            c = causes.get(cause)
            if c and (c["status"] == "confirmed" or (probable_ok and c["status"] == "probable")):
                out[key] = {"basis": MEASURED, "status": c["status"], "text": c["evidence"]}
        if "vram" not in out and texture_level is not None and texture_cap and texture_level > texture_cap[0]:
            vram, height = hw.get("vram_gb"), (hw.get("screen") or {}).get("height") or 1080
            out["vram"] = {"basis": ESTIMATED, "text": f"Texturas en nivel {texture_level} con {vram} GB de VRAM a "
                                                       f"{height}p: suele llenar la memoria de vídeo (sin medir en "
                                                       "este juego)."}
        if "heat" not in out and hw.get("gpu_thermal_slowdown"):
            out["heat"] = {"basis": REAL, "text": "La gráfica está bajando sus relojes por calor ahora mismo."}
        if game_drive == "HDD":
            out["storage"] = {"basis": REAL, "text": "El juego está en un disco duro mecánico (HDD)."}
        if hw.get("gpu_integrated_only"):
            out["integrated"] = {"basis": REAL,
                                 "text": "Solo hay gráfica integrada: comparte la RAM y tiene poca potencia."}
        return out
    if measured and limit == "tarjeta gráfica":
        out["gpu"] = {"basis": MEASURED, "text": f"La gráfica va al {diagnosis.get('gpu_percent')} % jugando: "
                                                 "es la que marca los FPS."}
    if measured and limit.startswith("procesador"):
        out["cpu"] = {"basis": MEASURED, "text": f"El procesador limita: un núcleo al "
                                                 f"{diagnosis.get('cpu_max_core_percent')} % con la gráfica al "
                                                 f"{diagnosis.get('gpu_percent')} %."}
    if measured and limit.startswith("límite de FPS"):
        out["cap"] = {"basis": MEASURED, "text": "Ni la gráfica ni el procesador están al límite: frena un tope de "
                                                 "FPS o la sincronización vertical."}
    if measured and (diagnosis.get("vram_percent") or 0) >= 90:
        out["vram"] = {"basis": MEASURED, "text": f"La memoria de vídeo llega al {diagnosis['vram_percent']} % jugando."}
    elif texture_level is not None and texture_cap and texture_level > texture_cap[0]:
        vram, height = hw.get("vram_gb"), (hw.get("screen") or {}).get("height") or 1080
        out["vram"] = {"basis": ESTIMATED, "text": f"Texturas en nivel {texture_level} con {vram} GB de VRAM a {height}p: "
                                                   "suele llenar la memoria de vídeo (sin medir en este juego)."}
    if measured and (diagnosis.get("ram_percent") or 0) >= 90:
        out["ram"] = {"basis": MEASURED, "text": f"La RAM llega al {diagnosis['ram_percent']} % jugando."}
    elif hw.get("ram_gb") is not None and hw["ram_gb"] <= 8.5:
        out["ram"] = {"basis": ESTIMATED, "text": f"{hw['ram_gb']} GB de RAM: poco para juegos actuales "
                                                  "(sin medir en este juego)."}
    if hw.get("gpu_thermal_slowdown"):
        out["heat"] = {"basis": REAL, "text": "La gráfica está bajando sus relojes por calor ahora mismo."}
    elif measured and (diagnosis.get("gpu_temperature_c") or 0) >= 83:
        out["heat"] = {"basis": MEASURED, "text": f"La gráfica va a {diagnosis['gpu_temperature_c']} °C de media "
                                                  "jugando: cerca de donde reduce su rendimiento."}
    elif (hw.get("cpu_temperature") or 0) >= CPU_HOT:
        # Los procesadores actuales trabajan a 90-95 °C por diseño (Ryzen 7000, Intel con turbo): solo se avisa
        # pegado a su máximo. Visto el 26-11-2026 en un Ryzen 7 7700X a 90 °C: no era ningún problema.
        out["heat"] = {"basis": REAL, "text": f"El procesador está a {hw['cpu_temperature']} °C: pegado a su máximo."}
    if game_drive == "HDD":
        out["storage"] = {"basis": REAL, "text": "El juego está en un disco duro mecánico (HDD)."}
    if hw.get("gpu_integrated_only"):
        out["integrated"] = {"basis": REAL, "text": "Solo hay gráfica integrada: comparte la RAM y tiene poca potencia."}
    return out


def _category(row: dict) -> str:
    """La categoría del ajuste; el filtrado de texturas va aparte de las texturas (no es memoria de vídeo)."""
    category = row.get("category") or ""
    if category == "Texturas" and (row.get("method") in EXTERNAL_METHODS or "filtr" in str(row.get("name")).lower()):
        return FILTERING
    return category


def _level(text) -> int | None:
    try:
        return int(str(text).split("·")[0].strip())
    except (TypeError, ValueError):
        return None


def _lowers(row: dict) -> bool | None:
    a, b = _level(row.get("current")), _level(row.get("recommended"))
    if a is None or b is None:
        return None
    return b < a


def _compatibility(row: dict) -> str:
    state = row.get("state") or ""
    if row.get("method") in EXTERNAL_METHODS or row.get("verified"):
        return "confirmada"
    if state == "SOLO_MENU":
        return "solo desde el menú del juego"
    if state in ("ACEPTADO", "VERIFICADO"):
        return "confirmada"
    return "pendiente de comprobar en este juego"


RESOURCE_NAMES = {"gpu": "gráfica", "cpu": "procesador", "vram": "memoria de vídeo", "ram": "RAM"}


def _learned_text(e: dict, same_kind: bool = False) -> str:
    """Lo medido en este PC, dicho con números (frases enteras: así se traducen)."""
    day = str(e.get("at") or "")[:10]
    fps, low = e.get("fps_delta"), e.get("low_delta")
    if fps is None:
        text = f"Probado en este PC el {day}: sin diferencia de FPS medible."
    elif low is None:
        text = f"Probado en este PC el {day}: {fps:+} FPS de media."
    else:
        text = f"Probado en este PC el {day}: {fps:+} FPS de media y {low:+} en el 1 % más lento."
    return (f"{text} Fue con otro ajuste del mismo tipo." if same_kind else text)


def recommend(row: dict, press: dict, hw: dict, tech: dict, learned: list[dict] | None = None) -> dict | None:
    """La recomendación de una fila del plan para este PC, o None si no es un ajuste gráfico con carga."""
    category = _category(row)
    if category not in LOAD or str(row.get("current")) == str(row.get("recommended")):
        return None
    load, visual = LOAD[category]
    # En los escaladores (DLSS, FSR, XeSS) un número más alto suele ser activarlos: quitan carga a la gráfica.
    lowers = None if category in SCALERS else _lowers(row)
    relieves = {k for k, v in load.items() if v.startswith("baja")} if lowers is not False else set()
    risk = row.get("risk") or {}
    measured_any = any(p["basis"] == MEASURED for p in press.values())
    reason, status, confidence = "", UNTESTED, "baja"
    if category in SCALERS and tech.get(SCALERS[category]) == "unsupported":
        status, reason = INCOMPATIBLE, f"Tu gráfica no admite {category}."
    elif risk.get("level") == "RESTRICTED":
        status, reason = NOT_RECOMMENDED, "Hay evidencia de que el juego lo prohíbe."
    elif lowers is False and "heat" in press:
        status, reason = NOT_RECOMMENDED, "Sube la carga y el equipo ya va caliente: primero hay que mirar la temperatura."
    elif lowers is False:
        status, reason, confidence = OPTIONAL, "Sube la calidad: hay margen según el objetivo elegido.", "media"
    elif "cap" in press:
        status, reason, confidence = NOT_RECOMMENDED, ("Los FPS los frena un tope de FPS o la sincronización vertical, "
                                                       "no la carga: bajar esto no los sube y sí se nota."), "alta"
    elif ("gpu" in press and "gpu" in relieves) or ("cpu" in press and load.get("cpu") == "baja") or \
            ("vram" in press and press["vram"]["basis"] == MEASURED and "vram" in relieves):
        key = "gpu" if "gpu" in press and "gpu" in relieves else "cpu" if "cpu" in press and load.get("cpu") == "baja" \
            else "vram"
        status, reason, confidence = RECOMMENDED, press[key]["text"], "alta"
    elif measured_any and ("gpu" in press or "cpu" in press):
        reason = ("Lo medido dice que limita la gráfica y esto apenas le quita carga: se notaría más de lo que gana."
                  if "gpu" in press else
                  "Lo medido dice que limita el procesador y esto apenas le quita carga: se notaría más de lo que gana.")
        status, confidence = NOT_RECOMMENDED, "media"
    elif category == "Texturas" and "vram" in press:
        status, reason, confidence = RECOMMENDED, press["vram"]["text"], "media"
    elif category == "Texturas" and hw.get("vram_gb") and hw["vram_gb"] >= 8 and "vram" not in press:
        status, reason, confidence = NOT_RECOMMENDED, (f"Sobra memoria de vídeo ({hw['vram_gb']} GB): bajar texturas "
                                                       "casi nunca da FPS y se nota de cerca."), "media"
    elif "integrated" in press and "gpu" in relieves:
        status, reason, confidence = RECOMMENDED, press["integrated"]["text"], "media"
    else:
        status, reason = UNTESTED, ("Sin mediciones de este juego en este PC: puede ayudar, pero NEXUS no sabe todavía "
                                    "qué limita. Juega unos minutos con NEXUS abierto.")
    # La confianza baja a media si la causa medida es solo probable.
    if status == RECOMMENDED and confidence == "alta" and any(p.get("status") == "probable" for p in press.values()
                                                              if p["basis"] == MEASURED):
        confidence = "media"
    # 0.42: lo medido en ESTE PC con este juego manda sobre lo estimado.
    from .adaptive import learned_for
    keys = [(row.get("file") or {}).get("key") or ""]
    seen = learned_for(learned or [], keys, category) if status not in (INCOMPATIBLE,) else None
    measured_text = None
    if seen:
        measured_text = _learned_text(seen, seen.get("match") == "category")
        if seen.get("warnings"):
            status, confidence = NOT_RECOMMENDED, "alta"
            reason = " ".join(seen["warnings"])
        elif seen.get("decision") == "keep" and lowers is not False:
            status = RECOMMENDED
            confidence = "alta" if seen.get("match") == "exact" else "media"
            reason = "Medido en este PC: mejora clara sin empeorar los bajones."
        elif seen.get("decision") == "revert" and seen.get("match") == "exact":
            status, confidence = NOT_RECOMMENDED, "alta"
            reason = " ".join(seen.get("reasons") or ["Sin una diferencia medible: no merece perder calidad."])
    if "heat" in press and status == RECOMMENDED:
        reason += " Ojo: el equipo va caliente; conviene revisar la refrigeración antes."
    impact = {k: ("baja" if v == "baja" else "baja un poco" if v == "baja un poco" else "igual") for k, v in
              load.items()} if lowers is not False else {k: ("sube" if v.startswith("baja") else "igual") for k, v in
                                                             load.items()}
    return {
        "setting": row.get("name"), "category": category, "current": row.get("current"),
        "proposed": row.get("recommended"), "reason": reason, "status": status,
        "status_text": STATUS_TEXT[status], "confidence": confidence,
        "benefit": (f"Medido: {row['proof']}" if row.get("proof") else measured_text if measured_text else
                    "Sin medir en este PC: NEXUS no promete FPS; se mide al jugar después de aplicarlo."),
        "visual_loss": visual if lowers is not False else "ninguna: sube la calidad",
        "impact": impact, "compatibility": _compatibility(row),
        "risk": risk.get("level") or "SAFE", "risk_name": risk.get("level_name") or "Seguro",
        "restorable": row.get("state") != "SOLO_MENU", "method": row.get("method"),
        "relieves": [RESOURCE_NAMES[k] for k in ("gpu", "cpu", "vram", "ram") if k in relieves],
        "measured": measured_text,
        "estimated": None if measured_text else (
            "Sin medir: lo que se espera por el tipo de ajuste, no una medición de este PC."),
        "basis": MEASURED if measured_text else ESTIMATED,
    }


ORDER = {RECOMMENDED: 0, OPTIONAL: 1, UNTESTED: 2, NOT_RECOMMENDED: 3, INCOMPATIBLE: 4}


def storage_cause(game_drive: str | None, recent: dict) -> dict:
    """¿Limita el disco? Solo probable: hace falta que el juego esté en un HDD Y que haya tirones medidos."""
    if not game_drive:
        return {"cause": "storage", "status": "no_data", "evidence": "No se sabe en qué tipo de disco está el juego."}
    if game_drive != "HDD":
        return {"cause": "storage", "status": "ruled_out", "evidence": f"El juego está en un {game_drive}."}
    frame, worst = recent.get("frametime_ms"), recent.get("worst_frame_ms")
    if frame and worst and worst >= frame * 4:
        return {"cause": "storage", "status": "probable",
                "evidence": f"Juego en HDD y tirones medidos: el peor fotograma ({worst} ms) es más de 4 veces el "
                            f"normal ({frame} ms)."}
    return {"cause": "storage", "status": "no_data" if not frame else "ruled_out",
            "evidence": "Juego en HDD, pero sin tirones medidos que lo señalen." if frame else
            "Juego en HDD; sin mediciones para saber si le afecta."}


def findings(hw: dict, press: dict, fps_target: int | None) -> list[dict]:
    out = [{"text": p["text"], "basis": p["basis"]} for p in press.values()]
    if "heat" in press:
        out.append({"basis": REAL, "text": "Antes de recomendar más carga: limpia el polvo, revisa que el aire entre y "
                                           "salga y la curva de los ventiladores. NEXUS no toca voltajes ni relojes."})
    if "storage" in press:
        out.append({"basis": REAL, "text": "Un HDD causa tirones al cargar zonas nuevas y ningún ajuste gráfico lo "
                                           "arregla del todo: moverlo a un SSD es lo que más ayuda."})
    if hw.get("on_battery"):
        out.append({"basis": REAL, "text": "El portátil funciona con batería: Windows y la gráfica limitan potencia. "
                                           "Mide y juega enchufado."})
    plan = (hw.get("power_plan") or "").lower()
    if plan and any(w in plan for w in ("saver", "ahorro", "economizador")):
        out.append({"basis": REAL, "text": f"El plan de energía es «{hw['power_plan']}»: limita el procesador. "
                                           "NEXUS no lo cambia solo."})
    screen = hw.get("screen") or {}
    if fps_target and screen.get("refresh") and fps_target > screen["refresh"] + 1:
        out.append({"basis": REAL, "text": f"El objetivo de {fps_target} FPS pasa de lo que muestra la pantalla "
                                           f"({round(screen['refresh'])} Hz)."})
    return out


def build(hw: dict, plan: dict, *, game_drive: str | None, tech: dict, game_tech: dict, history: list[dict],
          since: str | None, build_id: str | None, pc: str, previous_pc: str | None,
          learned: list[dict] | None = None) -> dict:
    diagnosis = plan.get("diagnosis") or {}
    rows = plan.get("rows") or []
    from nexus_agent.modules.smart_graphics.planner import texture_cap
    texture_row = next((r for r in rows if _category(r) == "Texturas"), None)
    screen = hw.get("screen") or {}
    cap = texture_cap(hw.get("vram_gb"), screen.get("height")) if hw.get("vram_gb") else None
    press = pressures(hw, diagnosis, game_drive, _level(texture_row.get("current")) if texture_row else None, cap)
    recs = [r for r in (recommend(row, press, hw, tech, learned) for row in rows) if r]
    recs.sort(key=lambda r: ORDER[r["status"]])
    bottleneck = ({"value": diagnosis.get("limited_by"), "basis": MEASURED, "samples": diagnosis.get("samples")}
                  if diagnosis.get("available") else
                  {"value": None, "basis": None, "reason": diagnosis.get("reason") or "Sin mediciones de este juego."})
    bottleneck["causes"] = list(diagnosis.get("causes") or []) + [storage_cause(game_drive, measure(history[-120:]))]
    return {
        "profile": {
            "pc": pc, "gpu": hw.get("gpu_name"), "vram_gb": hw.get("vram_gb"), "cpu": hw.get("cpu_name"),
            "cpu_threads": hw.get("cpu_threads"), "ram_gb": hw.get("ram_gb"),
            "resolution": f"{screen['width']}x{screen['height']}" if screen.get("width") else None,
            "refresh_hz": screen.get("refresh"), "game_build": build_id,
            "fps_target": plan.get("fps_target") if plan.get("fps_target_enabled", True) else None,
            "quality": plan.get("mode_name"),
            "vram_budget_gb": round(hw["vram_gb"] * 0.9, 1) if hw.get("vram_gb") else None,
            "ram_budget_gb": round(max(hw["ram_gb"] - 4, 0), 1) if hw.get("ram_gb") else None,
            "budget_note": "Presupuesto estimado: el 90 % de la VRAM y la RAM menos 4 GB para Windows.",
            "thermal": ("frenando por calor" if hw.get("gpu_thermal_slowdown") else
                        "temperatura alta" if "heat" in press else "sin límite térmico detectado"),
            "game_drive": game_drive,
        },
        "pc_changed": bool(previous_pc and previous_pc != pc),
        "bottleneck": bottleneck,
        "pressures": press,
        "findings": findings(hw, press, plan.get("fps_target") if plan.get("fps_target_enabled", True) else None),
        "technologies": [{"name": name, "hardware": status, "in_game": game_tech.get(name),
                          "text": _tech_text(status, game_tech.get(name))} for name, status in tech.items()],
        "recommendations": recs,
        "benchmark": benchmark(history, since),
        "note": ("Las recomendaciones salen de las filas de «Optimizar». Aplicar sigue pasando por «Optimizar» o "
                 "AUTO AI, con sus avisos de riesgo y «Restaurar todo»."),
    }


def _tech_text(hardware: str, in_game: bool | None) -> str:
    if in_game is None:
        return "Tu gráfica lo admite" if hardware == "supported" else "Tu gráfica no lo admite"
    if in_game and hardware == "supported":
        return "El juego lo trae y tu gráfica lo admite"
    if in_game:
        return "El juego lo trae, pero tu gráfica no lo admite"
    if hardware == "supported":
        return "Tu gráfica lo admite, pero no se encontraron sus archivos en el juego (puede venir dentro del motor)"
    return "Ni el juego trae sus archivos ni tu gráfica lo admite"
