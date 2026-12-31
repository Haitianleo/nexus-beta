"""Optimización en un clic: una sola tabla «valor actual → valor recomendado».

Junta los tres métodos que NEXUS puede aplicar (archivo del juego, controlador
de la gráfica —NVIDIA, AMD o Intel— y preferencia de Windows) y lo que solo se
puede cambiar desde el menú del juego, para un objetivo: MAX FPS, BALANCED,
ULTRA o AUTO.

Las recomendaciones del controlador y de Windows son reglas fijas y prudentes
(las mismas opciones del panel del fabricante). Cada fila dice con qué
método se aplica y si su efecto está comprobado en ese juego; lo que no se
puede aplicar desde fuera aparece como recomendación, no como hecho.
"""

from __future__ import annotations

from . import ue_settings_save, windows_prefs

FILE, NVIDIA, WINDOWS, MENU = "Archivo del juego", "Controlador NVIDIA", "Windows", "Menú del juego"
ENGINE = "Engine.ini del juego"
# 0.40: el mismo método para los otros dos fabricantes (ver gpu_driver/).
AMD_DRIVER, INTEL_DRIVER = "Controlador AMD", "Controlador Intel"
DRIVER_METHODS = {"NVIDIA": NVIDIA, "AMD": AMD_DRIVER, "Intel": INTEL_DRIVER}
# Estado de cada fila. Nunca se llama «aplicado» a algo que solo se recomienda.
OK, PENDING, MANUAL = "YA_ESTA", "SE_APLICARA", "SOLO_RECOMENDACION"

VSYNC_OFF, VSYNC_APP = 0x08416747, 0x60925292
# Qué se pide al controlador según el objetivo. None = no tocar.
# Optimización multihilo y tamaño de la caché de sombreadores (0.40) no tienen un valor claramente
# mejor para todos los juegos: «Automática» ya elige bien en la mayoría y forzarla puede ir a peor en
# algunos; y de la caché el header de NVIDIA no dice ni la unidad. Se quedan en None: NEXUS los
# enseña, deja cambiarlos a mano y los prueba en la guía de ajustes, pero no los toca sola.
NVIDIA_TARGETS = {
    "max_fps": {"power_mode": 1, "vsync": VSYNC_OFF, "prerender_limit": 1, "texture_filtering": 20,
                "threaded_optimization": None, "shader_cache_size": None},
    "balanced": {"power_mode": 5, "vsync": VSYNC_APP, "texture_filtering": 0,
                 "threaded_optimization": None, "shader_cache_size": None},
    "ultra": {"power_mode": 5, "vsync": VSYNC_APP, "texture_filtering": 0xFFFFFFF6,
              "threaded_optimization": None, "shader_cache_size": None},
}
NVIDIA_REASONS = {
    "power_mode": {1: "La gráfica no baja de potencia entre fotogramas", 5: "Consumo normal; suficiente para este objetivo"},
    "vsync": {VSYNC_OFF: "Sin espera al monitor: más FPS y menos retraso (puede verse la imagen cortada)",
              VSYNC_APP: "La decide el juego"},
    "prerender_limit": {1: "Menos retraso entre el mando y la imagen"},
    "texture_filtering": {20: "Filtrado más ligero", 0: "Filtrado de calidad normal", 0xFFFFFFF6: "Filtrado de máxima calidad"},
    "threaded_optimization": {1: "El controlador reparte su trabajo entre varios núcleos del procesador",
                              0: "La decide el controlador según el juego"},
    "shader_cache_size": {0xFFFFFFFF: "Más sitio para guardar sombreadores ya compilados: menos tirones al repetirlos",
                          0x4000: "El tamaño que trae el controlador"},
}
NVIDIA_TEXT = {
    "power_mode": {1: "Máximo rendimiento", 5: "Normal (óptimo)"},
    "vsync": {VSYNC_OFF: "Desactivada", VSYNC_APP: "La decide el juego"},
    "prerender_limit": {1: "1 fotograma(s)"},
    "texture_filtering": {20: "Alto rendimiento", 0: "Calidad", 0xFFFFFFF6: "Alta calidad"},
    "threaded_optimization": {0: "Automática", 1: "Activada", 2: "Desactivada"},
    "shader_cache_size": {0x4000: "Predeterminado del controlador", 0xFFFFFFFF: "Sin límite"},
}
# Ajustes del controlador que entran en «Lo que NEXUS no toca» (los de la 0.40; los cinco de antes no).
NVIDIA_LOCKABLE = ("threaded_optimization", "shader_cache_size")
# Qué se pide al controlador de AMD y al de Intel según el objetivo (lo que no sale aquí no se toca).
# Las mismas ideas que con NVIDIA: para MAX FPS, menos retraso y sin esperar al monitor; para lo demás,
# que la sincronización la decida el juego. Los valores son los de gpu_driver/amd.py y gpu_driver/intel.py.
# Lo que cambia la imagen o depende del gusto (Radeon Boost, nitidez, generación de fotogramas, límite de
# FPS, filtrado, teselado) no se decide aquí: se enseña, se cambia a mano o se prueba en la guía.
DRIVER_TARGETS = {
    "AMD": {
        "max_fps": {"anti_lag": 1, "chill": 0, "vsync": 0},
        "balanced": {"vsync": 1},
        "ultra": {"vsync": 1},
    },
    "Intel": {
        "max_fps": {"low_latency": 1, "sync_mode": 2, "endurance_gaming": 0},
        "balanced": {"sync_mode": 1},
        "ultra": {"sync_mode": 1},
    },
}
DRIVER_REASONS = {
    "AMD": {
        "anti_lag": {1: "Menos retraso entre el mando y la imagen"},
        "chill": {0: "Radeon Chill baja los FPS para ahorrar energía: apagado para este objetivo"},
        "vsync": {0: "Sin espera al monitor: más FPS y menos retraso (puede verse la imagen cortada)",
                  1: "La decide el juego"},
    },
    "Intel": {
        "low_latency": {1: "Menos retraso entre el mando y la imagen"},
        "sync_mode": {2: "Sin espera al monitor: más FPS y menos retraso (puede verse la imagen cortada)",
                      1: "La decide el juego"},
        "endurance_gaming": {0: "El ahorro de batería limita los FPS: apagado para este objetivo"},
    },
}
SESSION_NOTE = ("{} no permite guardar estos ajustes por juego desde fuera: NEXUS los pone al abrir el juego y los "
                "quita al cerrarlo. Al cambiarlos, las pantallas de esa gráfica pueden quedarse en negro un momento.")
GPU_TEXT = {"0": "La decide Windows", "1": "Ahorro de energía", "2": "Alto rendimiento"}
# Windows por juego (0.40): qué se pide según el objetivo. None = no tocar.
# Las optimizaciones para juegos en ventana (presentación moderna) no cuestan calidad y bajan el
# retraso: se piden siempre. La frecuencia variable y el HDR automático dependen de la pantalla y
# del gusto de cada uno: NEXUS los enseña y deja cambiarlos, pero no los decide.
WINDOWS_TARGETS = {
    "max_fps": {"SwapEffectUpgradeEnable": "1", "VRROptimizeEnable": None, "AutoHDREnable": None},
    "balanced": {"SwapEffectUpgradeEnable": "1", "VRROptimizeEnable": None, "AutoHDREnable": None},
    "ultra": {"SwapEffectUpgradeEnable": "1", "VRROptimizeEnable": None, "AutoHDREnable": None},
}
WINDOWS_NAMES = {"SwapEffectUpgradeEnable": "Optimizaciones para juegos en ventana",
                 "VRROptimizeEnable": "Frecuencia de actualización variable", "AutoHDREnable": "HDR automático"}
WINDOWS_REASONS = {"SwapEffectUpgradeEnable": "En ventana o sin bordes, Windows presenta la imagen con menos retraso"}
WINDOWS_VALUE_TEXT = {None: "La decide Windows", True: "Sí", False: "No"}


def windows_value(entry_settings: list[dict], key: str) -> bool | None:
    """Cómo tiene Windows esa opción para el juego: True, False o None (sin valor propio)."""
    raw = next((s["value"] for s in entry_settings if s["key"] == key), None)
    return windows_prefs.is_on(key, raw)


def driver_mode(mode: str, diagnosis: dict) -> tuple[str, str]:
    """Para AUTO: qué objetivo aplicar al controlador (del fabricante que sea) según lo que limita al juego."""
    if mode != "auto":
        return mode, ""
    if diagnosis.get("available") and diagnosis.get("limited_by") == "tarjeta gráfica":
        return "max_fps", "La gráfica es la que limita este juego: se pide al controlador el máximo rendimiento."
    if diagnosis.get("available"):
        return "balanced", f"El juego está limitado por: {diagnosis.get('limited_by')}. El controlador se deja en equilibrio."
    return "balanced", "Aún no hay medición jugando: el controlador se deja en equilibrio hasta tener datos."


nvidia_mode = driver_mode          # nombre anterior a la 0.40

# 0.40.1: en AUTO, cuando la gráfica es el límite, el controlador recibe los ajustes de MAX FPS menos uno:
# la sincronización vertical. AUTO deja V-Sync activado en el juego, y apagarla a la vez en el controlador
# se contradecía. Se pide «la decide el juego». El MAX FPS que elige la persona no cambia.
AUTO_VSYNC = {"NVIDIA": ("vsync", VSYNC_APP), "AMD": ("vsync", 1), "Intel": ("sync_mode", 1)}


def driver_targets(vendor: str, mode: str, target_mode: str) -> dict:
    """Qué se pide al controlador de ese fabricante: los valores del objetivo, con el V-Sync de AUTO."""
    targets = NVIDIA_TARGETS[target_mode] if vendor == "NVIDIA" else (DRIVER_TARGETS.get(vendor) or {}).get(target_mode)
    if targets and mode == "auto" and target_mode == "max_fps":
        key, value = AUTO_VSYNC[vendor]
        targets = {**targets, key: value}
    return targets or {}


def driver_rows(report: dict, target_mode: str, mode: str | None = None) -> tuple[list[dict], list[str]]:
    """Filas del controlador de AMD o de Intel para un objetivo, y sus notas.

    En AMD los ajustes son de toda la gráfica y NEXUS los pone solo mientras dura la partida: lo que
    cuenta como «actual» es lo que el juego tiene pedido, si ya lo tiene, y si no lo que hay ahora en
    el controlador.
    """
    gpu = (report.get("methods") or {}).get("gpu_driver") or {}
    vendor = gpu.get("vendor")
    # mode es el objetivo que eligió la persona (por defecto, el mismo que se pide al controlador).
    targets = driver_targets(vendor, mode or target_mode, target_mode) if vendor in DRIVER_TARGETS else None
    if not targets or not gpu.get("available"):
        return [], []
    rows, notes = [], []
    can_write = bool(report.get("can_write_gpu_driver"))
    for item in gpu.get("settings", []):
        wanted = targets.get(item["key"])
        if wanted is None or not item.get("supported"):
            continue
        mine = bool(item.get("in_profile"))
        current = item.get("profile_value") if mine else item.get("value")
        differs = current != wanted
        rejected = differs and item.get("rejected_value") == wanted
        will = can_write and bool(item.get("writable")) and differs and not rejected
        text = next((label for value, label in item.get("options") or [] if value == wanted), str(wanted))
        if will:
            note = DRIVER_REASONS[vendor][item["key"]][wanted]
        elif rejected:
            note = "El controlador no aceptó este valor en este PC: NEXUS lo dejó como estaba y no insiste."
        elif differs:
            note = "NEXUS no puede cambiarlo en esta gráfica: cámbialo en el programa de su fabricante."
        else:
            note = ""
        rows.append({
            "name": item["label"], "category": item["category"],
            "current": (item.get("profile_text") if mine else item.get("text")) or "",
            "recommended": text, "method": DRIVER_METHODS[vendor], "changes": will,
            "state": "MODIFICABLE" if item.get("writable") else "LECTURA",
            "status": PENDING if will else MANUAL if differs else OK, "note": note,
            "verified": False, "proof": None, "internal": False,
            "driver": {"vendor": vendor, "key": item["key"], "value": wanted},
        })
    if gpu.get("scope") == "session" and any(row["changes"] for row in rows):
        notes.append(SESSION_NOTE.format(vendor))
    return rows, notes


def _file_name(setting: dict) -> str:
    return setting["file"].replace("\\", "/").rsplit("/", 1)[-1]


def _label(value: str, known: dict | None) -> str:
    text = (known or {}).get(value)
    return f"{value} · {text}" if text else value


def add_engine_rows(result: dict, overrides: list[dict], mode: str) -> dict:
    """Añade a la tabla las variables del motor (Engine.ini) y rehace las cuentas."""
    for item in overrides:
        wanted = mode in item["modes"]
        differs = wanted != item["active"]
        result["rows"].append({
            "name": item["name"], "category": item["category"],
            "current": item["on_text"] if item["active"] else item["off_text"],
            "recommended": item["on_text"] if wanted else item["off_text"],
            "method": ENGINE, "changes": differs, "state": item["state"],
            "status": PENDING if differs else OK, "note": item["reason"] if differs else "",
            "verified": item["state"] == "VERIFICADO",
            "proof": item["state"] if item["state"] in ("ACEPTADO", "VERIFICADO") else None,
            "internal": True, "engine": {"id": item["id"], "enable": wanted},
        })
    pending = [r for r in result["rows"] if r["changes"]]
    hidden = result["hidden_file_changes"]
    result["pending"] = len(pending) + hidden
    result["by_method"] = {m: sum(1 for r in pending if r["method"] == m)
                           for m in (FILE, ENGINE, NVIDIA, AMD_DRIVER, INTEL_DRIVER, WINDOWS)}
    result["pending_internal"] = sum(1 for r in pending if r["internal"]) + hidden
    result["optimized"] = not pending and not hidden
    return result


def build(report: dict, graphics_plan: dict | None, graphics_error: str, mode: str, mode_name: str) -> dict:
    """Tabla unificada a partir del análisis del juego y del plan de Smart Graphics."""
    rows: list[dict] = []
    notes: list[str] = []
    plan_changes = {c["key"]: c for c in (graphics_plan or {}).get("changes", [])}
    file_allowed = bool(graphics_plan and graphics_plan.get("apply_allowed"))
    seen = set()

    # ---- ajustes del juego
    for setting in report["settings"]:
        seen.add(setting["key"])
        menu_only = setting["state"] == "SOLO_MENU"
        in_ini = setting.get("format") == "ini" and setting.get("role") == "ajustes del jugador"
        # Guardado de ajustes (.sav) con el mismo grupo de calidad que el .ini: se escribe el mismo objetivo,
        # porque hay juegos que leen el .sav al arrancar y vuelven a escribir su .ini con lo que dice.
        in_save = bool(setting.get("group")) and setting["state"] in ("MODIFICABLE", "ACEPTADO", "VERIFICADO")
        change = plan_changes.get(setting["key"]) if in_ini else plan_changes.get(setting["group"]) if in_save else None
        target = change["target"].split(" ")[0] if change else setting["value"]
        save_scale_ok = not in_save or ue_settings_save.writable_value(
            {"type": setting.get("value_type"), "value": setting["value"]}, target) or target == setting["value"]
        if in_save and change and target == setting["value"]:
            change = None                             # el guardado ya está como se quiere
        will = bool(change) and file_allowed and not menu_only and save_scale_ok
        blocked = bool(change) and not will          # se recomienda, pero NEXUS no puede escribirlo
        if in_save and change and not save_scale_ok:
            why = ("El juego guarda este ajuste con otra escala o en palabras: NEXUS no adivina el valor. "
                   "Cámbialo en el menú del juego.")
        elif menu_only:
            why = "Este juego ignora los cambios hechos desde fuera: se cambia en su menú de gráficos."
        elif blocked and report.get("anticheat"):
            why = (f"El juego usa {report['anticheat']}: NEXUS no toca su archivo de ajustes. "
                   "Cámbialo tú en el menú de gráficos del juego.")
        elif blocked:
            why = "NEXUS no puede escribir este ajuste con seguridad: cámbialo en el menú del juego."
        else:
            why = ""
        rows.append({
            "name": setting["name"], "category": setting["category"],
            "current": _label(setting["value"], setting.get("known_values")),
            "recommended": _label(target, setting.get("known_values")),
            "method": MENU if (menu_only or blocked) else FILE,
            "changes": will, "state": setting["state"],
            "status": PENDING if will else MANUAL if blocked else OK,
            "note": why or ((change["reason"] + (f" (también en {_file_name(setting)}, que es donde lo lee el juego)"
                                                 if in_save else "")) if change else "") or (
                "" if in_ini or in_save else f"Guardado aparte por el juego ({_file_name(setting)}): NEXUS lo lee, pero no "
                "lo escribe"),
            "verified": setting["state"] == "VERIFICADO",
            "proof": setting["state"] if setting["state"] in ("ACEPTADO", "VERIFICADO") else None,
            "internal": True, "_key": setting["key"] if in_ini else None,
            "file": {"key": setting["key"], "section": setting["section"], "path": setting["file"],
                     "before": setting["value"], "target": target, "format": "gvas" if in_save else "ini",
                     "group": setting.get("group") or setting["key"]} if will else None,
        })
    # Un grupo que se escribe en el guardado de ajustes (.sav) no se repite como «hazlo en el juego» desde el .ini.
    in_save = {r["file"]["group"] for r in rows if r["changes"] and (r.get("file") or {}).get("format") == "gvas"}
    rows = [r for r in rows if not (r.get("_key") in in_save and not r["changes"] and r["status"] == MANUAL)]
    for r in rows:
        r.pop("_key", None)
    hidden = [c for key, c in plan_changes.items() if key not in seen]
    # ---- controlador NVIDIA
    nvidia = report["methods"]["nvidia"]
    target_mode, why = driver_mode(mode, report.get("diagnosis") or {})
    if why:
        notes.append(why)
    targets = driver_targets("NVIDIA", mode, target_mode)
    if nvidia.get("available"):
        for item in nvidia.get("settings", []):
            wanted = targets.get(item["key"])
            if wanted is None:
                continue
            differs = item.get("value") != wanted
            will = bool(report.get("can_write_nvidia")) and differs
            rows.append({
                "name": item["label"], "category": item["category"], "current": item["text"],
                "recommended": NVIDIA_TEXT[item["key"]][wanted], "method": NVIDIA, "changes": will,
                "state": "MODIFICABLE" if report.get("can_write_nvidia") else "LECTURA",
                "status": PENDING if will else MANUAL if differs else OK,
                "note": (NVIDIA_REASONS[item["key"]][wanted] if will else
                         "Este juego no tiene perfil propio en el controlador: cámbialo en el Panel de control de NVIDIA."
                         if differs else ""),
                "verified": False, "proof": None, "internal": False,
                "lockable": item["key"] in NVIDIA_LOCKABLE,
                "nvidia": {"key": item["key"], "value": wanted},
            })
        if not report.get("can_write_nvidia"):
            notes.append("Este juego no tiene perfil propio en el controlador NVIDIA: sus opciones se muestran, "
                         "pero NEXUS todavía no puede cambiarlas.")
    # ---- controlador de AMD o de Intel
    more, more_notes = driver_rows(report, target_mode, mode)
    rows += more
    notes += more_notes
    # ---- Windows
    windows = report["methods"]["windows"]
    if windows.get("available"):
        current = "0"
        if windows.get("has_entry"):
            current = next((s["value"] for s in windows["entry"]["settings"] if s["key"] == "GpuPreference"), "0")
        rows.append({
            "name": "Tarjeta gráfica preferida", "category": "Windows", "current": GPU_TEXT.get(current, current),
            "recommended": GPU_TEXT["2"], "method": WINDOWS, "changes": current != "2", "state": "MODIFICABLE",
            "status": PENDING if current != "2" else OK, "verified": False, "proof": None, "internal": False,
            "note": "Asegura que el juego use la tarjeta dedicada y no la integrada" if current != "2" else "",
            "windows": {"gpu_preference": 2},
        })
        # Las otras opciones de Windows por juego. Solo sale fila de la que tiene un valor que pedir.
        entry = (windows.get("entry") or {}).get("settings", []) if windows.get("has_entry") else []
        for key, wanted in WINDOWS_TARGETS[target_mode].items():
            if (wanted is None or not windows.get("can_write_values")
                    or (key == "AutoHDREnable" and not windows.get("hdr_display"))):
                continue
            now = windows_value(entry, key)
            differs = now is not (wanted == "1")
            rows.append({
                "name": WINDOWS_NAMES[key], "category": windows_prefs.CATEGORIES[key],
                "current": WINDOWS_VALUE_TEXT[now], "recommended": WINDOWS_VALUE_TEXT[wanted == "1"],
                "method": WINDOWS, "changes": differs, "state": "MODIFICABLE",
                "status": PENDING if differs else OK, "verified": False, "proof": None, "internal": False,
                "lockable": True, "note": WINDOWS_REASONS.get(key, "") if differs else "",
                "windows": {"values": {key: wanted}},
            })
    # ---- lo que solo se cambia en el menú del juego
    menu = list(report["methods"]["game_menu"].get("items", []))
    notes += (graphics_plan or {}).get("decisions", []) + (graphics_plan or {}).get("warnings", [])
    if graphics_error:
        notes.append(graphics_error)
    pending = [r for r in rows if r["changes"]]
    return {
        "game": report["game"], "mode": mode, "mode_name": mode_name,
        "rows": rows, "menu": menu, "notes": list(dict.fromkeys(notes)),
        "hidden_file_changes": len(hidden) if file_allowed else 0,
        "pending": len(pending) + (len(hidden) if file_allowed else 0),
        "by_method": {m: sum(1 for r in pending if r["method"] == m)
                      for m in (FILE, NVIDIA, AMD_DRIVER, INTEL_DRIVER, WINDOWS)},
        "pending_internal": sum(1 for r in pending if r["internal"]) + (len(hidden) if file_allowed else 0),
        "pending_external": sum(1 for r in pending if not r["internal"]),
        "manual": sum(1 for r in rows if r["status"] == MANUAL),
        "optimized": not pending and not (hidden and file_allowed),
        "anticheat": report.get("anticheat"),
        "anticheat_authorized": bool(report.get("anticheat_authorized")),
        "diagnosis": report.get("diagnosis"),
    }

