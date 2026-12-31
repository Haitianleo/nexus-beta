"""Guía de ajustes: cada ajuste por separado, medido en este PC, y elige la persona.

Como las guías de «ajustes optimizados» de los canales de pruebas de hardware, pero medida en el
PC de quien juega: primero una partida de referencia sin cambios y, después, un ajuste distinto
en cada partida. Tras medirlo, el ajuste vuelve a como estaba; al final la persona marca cuáles
le compensan y NEXUS aplica solo esos.

Límites, tal cual: va un ajuste por partida; se mide en partidas normales y no en una escena
repetida, así que hay más ruido que en un banco de pruebas; y no mide la calidad visual.
"""

from __future__ import annotations

import re

from . import catalog, scales, trial_history
from .ue_exe import STANDARD

FILE, ENGINE = "archivo", "engine"
# 0.40: ajustes del controlador de la gráfica y de Windows por juego. No tocan los archivos del juego,
# así que se pueden probar también en juegos con antitrampas.
DRIVER, WINDOWS = "controlador", "windows"
EXTERNAL = (DRIVER, WINDOWS)
# (ajuste, valor de prueba, cómo se llama ese valor). El HDR automático no entra: cambia la imagen, no
# el rendimiento, y una guía que mide FPS no puede decir si compensa.
DRIVER_TESTS = (("threaded_optimization", 1, "Activada"), ("shader_cache_size", 0xFFFFFFFF, "Sin límite"))
# Lo mismo en el controlador de AMD y en el de Intel (ajuste, valor de prueba): lo que puede mover los FPS
# o el retraso sin cambiar lo que se ve. El nombre del valor lo da el propio controlador.
VENDOR_TESTS = {"AMD": (("boost", 1), ("anti_lag", 1)), "Intel": (("low_latency", 1),)}
WINDOWS_TESTS = (("SwapEffectUpgradeEnable", "Optimizaciones para juegos en ventana", "Optimizaciones de ventana"),
                 ("VRROptimizeEnable", "Frecuencia de actualización variable", "Frecuencia variable"))
ON_OFF = {None: "La decide Windows", True: "Sí", False: "No"}
REFERENCE, TESTING, FINISHED = "REFERENCIA", "PRUEBAS", "TERMINADA"
ACTIVE = (REFERENCE, TESTING)
PENDING, IN_TEST, MEASURED, UNCLEAR, REJECTED, FAILED, APPLIED = (
    "PENDIENTE", "EN_PRUEBA", "MEDIDO", "DUDOSO", "NO_ACEPTADO", "FALLO", "APLICADO")
SELECTABLE = (MEASURED, UNCLEAR)
MAX_STEPS = 6
MAX_SESSIONS = 2          # partidas con la misma prueba antes de darla por dudosa

# Grupos de calidad estándar de Unreal, por el efecto que suelen tener en los FPS.
FILE_ORDER = ("sg.shadowquality", "sg.globalilluminationquality", "sg.reflectionquality",
              "sg.effectsquality", "sg.postprocessquality", "sg.viewdistancequality")
LEVELS = {"0": "Bajo", "1": "Medio", "2": "Alto", "3": "Épico", "4": "Cine"}
WRITABLE = (catalog.MODIFIABLE, catalog.ACCEPTED, catalog.VERIFIED)

# Niveles propios de un juego, leídos de su ejecutable. Su valor actual no se puede leer, así que
# se prueba un nivel por debajo del máximo habitual (escala 0 a 3, sin confirmar en cada juego).
ENGINE_TEST_LEVEL = "2"
ENGINE_ORDER = ("Shadow", "Lighting", "Effect", "Reflection", "PostProcess", "AmbientOcclusion",
                "ViewDistance", "SceneDetail")
ENGINE_NAMES = {"Shadow": "Sombras", "Lighting": "Iluminación", "Effect": "Efectos", "Reflection": "Reflejos",
                "PostProcess": "Posprocesado", "AmbientOcclusion": "Oclusión ambiental",
                "ViewDistance": "Distancia de dibujado", "SceneDetail": "Detalle de escena"}
_OWN_LEVEL = re.compile(r"(QualityLevel|DetailLevel|DistanceLevel)$")
_NOT_TESTED = re.compile(r"RayTracing|Resolution|DLSS", re.I)

# Lo que se dice de cada resultado (los identificadores se quedan en la API).
VERDICTS = {"MEJORA": "mejora clara", "EMPEORA": "baja los FPS", "SIN_EFECTO": "sin efecto medible", "DUDOSO": "dudoso"}


def file_steps(settings: list[dict]) -> tuple[list[dict], list[str]]:
    """Pasos con los grupos de calidad del archivo de ajustes del jugador: cada uno, un nivel menos."""
    found: dict[str, dict] = {}
    for s in settings:
        if (s.get("format") == "ini" and s.get("role") == "ajustes del jugador" and s["state"] in WRITABLE
                and s["key"].lower() in FILE_ORDER and str(s["value"]).strip() in LEVELS):
            found.setdefault(s["key"].lower(), s)
    steps, skipped = [], []
    if not found:
        return scale_steps(settings)
    for key in FILE_ORDER:
        s = found.get(key)
        if s is None:
            continue
        current = str(s["value"]).strip()
        if current == "0":
            skipped.append(s["name"])            # ya está al mínimo: no hay nada que bajar
            continue
        target = str(int(current) - 1)
        steps.append({"id": key, "kind": FILE, "name": s["name"], "file": s["file"], "section": s["section"],
                      "key": s["key"], "category": s["category"], "before": current, "target": target,
                      "before_text": LEVELS[current], "target_text": LEVELS[target], "status": PENDING})
    return steps[:MAX_STEPS], skipped


# Juegos que no usan los grupos de Unreal: sus propios ajustes, por lo que suelen costar. Las texturas, la
# resolución, el escalador y la sincronización no entran: no se prueban bajándolos un nivel.
SCALE_ORDER = ("Sombras", "Iluminación", "Oclusión ambiental", "Reflejos", "Efectos", "Geometría y detalle",
               "Distancia de dibujado", "Antialiasing", "Pelo", "Materiales")


_TEXTURE_MEMORY = re.compile(r"(?i)textur|mip")
_TEXTURE_FILTER = re.compile(r"(?i)anisotrop|filter")


def scale_steps(settings: list[dict], limit: int | None = MAX_STEPS, textures: bool = False,
                learned_presets: bool = False, upward=False, scoped=False) -> tuple[list[dict], list[str]]:
    """Pasos con los ajustes de cualquier archivo de texto del jugador (INI, CFG, JSON, TOML, XML) de los que
    NEXUS sabe qué valores admiten: cada uno, un escalón menos. Lo que no tiene escala conocida no se toca."""
    ranked = []
    # `textures`: solo cuando en este PC aprieta la memoria. La calidad de texturas (no su filtrado) entra
    # entonces la última de la lista; quien llama decide el orden final.
    wanted = SCALE_ORDER + (("Texturas",) if textures else ())
    inferred_category = "Aprendido en el menú del juego"
    if learned_presets:
        wanted += (inferred_category,)
    for s in settings:
        if s.get("category") == inferred_category and (s.get("scale") or {}).get("source") != scales.PRESET:
            continue
        if (s.get("format") in catalog.WRITABLE_FORMATS and s.get("role") == "ajustes del jugador"
                and s["state"] in WRITABLE and s.get("scale") and s["category"] in wanted):
            if s["category"] == "Texturas" and (_TEXTURE_FILTER.search(s["key"]) or not _TEXTURE_MEMORY.search(s["key"])):
                continue
            ranked.append((wanted.index(s["category"]), len(ranked), s))
    steps, skipped, seen = [], [], set()
    for _, _, s in sorted(ranked, key=lambda row: row[:2]):
        ident = trial_history.location(s) if scoped else s["key"].lower()
        if ident in seen:
            continue
        seen.add(ident)
        target = (scales.step_up if upward else scales.step_down)(s["scale"], s["value"])
        if target is None:
            if scales.position(s["scale"], s["value"]) == 0:
                skipped.append(s["name"])            # ya está al mínimo
            continue
        before = str(s["value"])
        steps.append({"id": ident, "kind": FILE, "name": s["name"], "file": s["file"], "section": s["section"],
                      "key": s["key"], "category": s["category"], "before": before, "target": target,
                      "before_text": before.strip('"'), "target_text": target.strip('"'),
                      "scale_source": s["scale"]["source"], "status": PENDING})
    return steps[:limit], skipped


def external_steps(report: dict) -> list[dict]:
    """Pasos del controlador de la gráfica (NVIDIA, AMD o Intel) y de Windows por juego: cada ajuste,
    puesto en su valor de prueba."""
    from . import windows_prefs

    steps = []
    methods = report.get("methods") or {}
    nvidia = methods.get("nvidia") or {}
    if nvidia.get("available") and report.get("can_write_nvidia"):
        current = {s["key"]: s for s in nvidia.get("settings", [])}
        for key, target, text in DRIVER_TESTS:
            item = current.get(key)
            if item is None or item.get("value") == target:
                continue                                # no lo ofrece este controlador, o ya está así
            steps.append({"id": f"nvidia:{key}", "kind": DRIVER, "name": item["label"], "key": key, "file": "",
                          "category": item["category"], "before": item.get("value"), "target": target,
                          "before_text": item["text"], "target_text": text, "status": PENDING})
    gpu = methods.get("gpu_driver") or {}
    tests = VENDOR_TESTS.get(gpu.get("vendor"))
    if tests and gpu.get("available") and report.get("can_write_gpu_driver"):
        current = {s["key"]: s for s in gpu.get("settings", [])}
        for key, target in tests:
            item = current.get(key)
            if item is None or not item.get("writable"):
                continue                                # esta gráfica no lo admite
            mine = bool(item.get("in_profile"))
            now = item.get("profile_value") if mine else item.get("value")
            if now == target or item.get("rejected_value") == target:
                continue                                # ya está así, o el controlador no lo quiso
            text = next((label for value, label in item.get("options") or [] if value == target), str(target))
            steps.append({"id": f"driver:{key}", "kind": DRIVER, "vendor": gpu["vendor"], "name": item["label"],
                          "key": key, "file": "", "category": item["category"], "before": now, "target": target,
                          "before_text": (item.get("profile_text") if mine else item.get("text")) or "",
                          "target_text": text, "status": PENDING})
    windows = methods.get("windows") or {}
    if windows.get("can_write_values"):
        entry = (windows.get("entry") or {}).get("settings", []) if windows.get("has_entry") else []
        for key, name, category in WINDOWS_TESTS:
            raw = next((s["value"] for s in entry if s["key"] == key), None)
            now = windows_prefs.is_on(key, raw)
            if now is True:
                continue
            steps.append({"id": f"windows:{key}", "kind": WINDOWS, "name": name, "key": key, "file": "",
                          "category": category, "before": raw, "target": "1", "before_text": ON_OFF[now],
                          "target_text": ON_OFF[True], "status": PENDING})
    return steps


def group_steps(settings: list[dict], engine_ini_path: str) -> list[dict]:
    """Los mismos grupos de calidad, por Engine.ini: para juegos que devuelven su archivo a su valor.

    Unreal lee Engine.ini al arrancar y, normalmente, manda sobre lo que el juego guarda en su archivo
    de ajustes. Lo que un juego fuerza desde su propio código no lo cambia ni esto: que obedeció solo
    se ve en la medición (el juego no deja escrito el valor en ningún archivo).
    """
    found: dict[str, dict] = {}
    for s in settings:
        if (s.get("format") == "ini" and s.get("role") == "ajustes del jugador"
                and s["key"].lower() in FILE_ORDER and str(s["value"]).strip() in LEVELS):
            found.setdefault(s["key"].lower(), s)
    steps = []
    for key in FILE_ORDER:
        s = found.get(key)
        if s is None or str(s["value"]).strip() == "0":
            continue
        current = str(s["value"]).strip()
        target = str(int(current) - 1)
        steps.append({"id": key, "kind": ENGINE, "name": s["name"], "cvar": s["key"], "file": engine_ini_path,
                      "category": s["category"], "group": True, "before": current, "target": target,
                      "before_text": LEVELS[current], "target_text": LEVELS[target], "status": PENDING})
    return steps[:MAX_STEPS]


def step_cvars(step: dict) -> dict[str, str]:
    """Lo que escribe en Engine.ini una prueba: su variable o, con el plan B, todas las del nivel."""
    return dict(step.get("cvars") or {step["cvar"]: step["target"]})


def with_definitions(steps: list[dict], groups: list[dict]) -> list[dict]:
    """Plan B: un grupo de calidad por Engine.ini se prueba poniendo además las variables concretas con
    las que el PROPIO juego define ese nivel (su DefaultScalability.ini, leído de sus paquetes).

    Hay juegos que vuelven a aplicar sus grupos de calidad al arrancar y pisan el sg.* de Engine.ini.
    Las variables concretas de Engine.ini mandan sobre lo que pone un grupo de calidad, así que el nivel
    se aplica igual. Los valores son los del juego (o los de Unreal si el juego no cambió ese nivel):
    NEXUS no inventa ninguno. Sin definiciones (paquetes cifrados), la prueba queda como antes.
    """
    by_key = {g["key"].lower(): g for g in groups or []}
    for step in steps:
        if step.get("kind") != ENGINE or not step.get("group"):
            continue
        group = by_key.get(str(step.get("cvar", "")).lower())
        level = next((l for l in (group or {}).get("levels", []) if l["level"] == step["target"]), None)
        values = {k: v for k, v in ((level or {}).get("cvars") or {}).items() if v is not None}
        if not values:
            continue
        step["cvars"] = {step["cvar"]: step["target"], **values}
        step["definition"] = {"count": len(values), "own": bool(level.get("customized"))}
    return steps


def to_engine(step: dict, engine_ini_path: str) -> dict:
    """Una prueba del archivo de ajustes, rehecha por Engine.ini: mismo ajuste y mismos niveles."""
    moved = {k: v for k, v in step.items() if k not in (
        "section", "key", "result", "accepted", "sessions", "written_at", "since", "problem", "revert_problem")}
    moved.update(kind=ENGINE, cvar=step["key"], file=engine_ini_path, group=True, status=PENDING,
                 file_rejected=step["status"] == REJECTED)
    return moved


def engine_name(cvar: str) -> str | None:
    for word in ENGINE_ORDER:
        if word.lower() in cvar.lower():
            return ENGINE_NAMES[word]
    return None


def engine_steps(found: dict, present: set[str], engine_ini_path: str) -> list[dict]:
    """Pasos por el Engine.ini de usuario: niveles propios del juego y la niebla volumétrica.

    `present` son las variables que ya están en el Engine.ini (puestas por AUTO AI o por la
    persona): esas no se prueban, porque ya forman parte de la configuración de partida.
    """
    ranked = []
    for cvar in found.get("quality", []):
        if cvar.split(".")[0] in STANDARD or cvar.lower() in present:
            continue
        if not _OWN_LEVEL.search(cvar) or _NOT_TESTED.search(cvar):
            continue
        rank = next((i for i, word in enumerate(ENGINE_ORDER) if word.lower() in cvar.lower()), None)
        if rank is not None:
            ranked.append((rank, cvar))
    ranked.sort()
    steps, names = [], set()
    for rank, cvar in ranked:
        name = ENGINE_NAMES[ENGINE_ORDER[rank]]
        if name in names:
            continue
        names.add(name)
        steps.append({"id": cvar.lower(), "kind": ENGINE, "name": name, "cvar": cvar, "file": engine_ini_path,
                      "before": None, "target": ENGINE_TEST_LEVEL, "before_text": "actual",
                      "target_text": f"nivel {ENGINE_TEST_LEVEL}", "status": PENDING})
    tunable = {t["cvar"].lower(): t for t in found.get("tunable", [])}
    fog = tunable.get("r.volumetricfog")
    if fog and "r.volumetricfog" not in present:
        steps.append({"id": "r.volumetricfog", "kind": ENGINE, "name": "Niebla volumétrica", "cvar": fog["cvar"],
                      "file": engine_ini_path, "before": None, "target": "0", "before_text": "actual",
                      "target_text": "apagada", "status": PENDING})
    return steps[:MAX_STEPS]


def result_line(step: dict) -> str:
    """Una frase con el resultado de una prueba, para el aviso de Windows."""
    result = step.get("result") or {}
    if step["status"] == REJECTED:
        return f"{step['name']}: el juego no aceptó el cambio; esta prueba no cuenta."
    if step["status"] == FAILED:
        return f"{step['name']}: no se pudo escribir el cambio; se ha saltado."
    if result.get("fps_delta") is None:
        return f"{step['name']}: no hubo datos suficientes para medirlo."
    line = (f"{step['name']}: {step['before_text']} → {step['target_text']}, {result['fps_delta']:+.1f} FPS de media "
            f"({VERDICTS[result['verdict']]}).")
    warnings = (step.get("judgement") or {}).get("warnings") or []
    return line + (" " + " ".join(warnings) if warnings else "")


def previous_results(changes: dict, learned: dict) -> list[dict]:
    """Lo que AUTO AI ya midió en este juego, para verlo junto a la guía (con otras referencias)."""
    found = []
    for key, item in ((changes.get("engine_ini") or {}).get("items") or {}).items():
        if item.get("test") or item.get("fps_delta") is None:
            continue
        found.append({"name": item.get("name") or key, "change": "", "fps_before": item.get("fps_before"),
                      "fps_after": item.get("fps_after"), "fps_delta": item.get("fps_delta"),
                      "accepted": item.get("accepted")})
    for test in learned.get("engine_tests", []):
        if test.get("fps_delta") is None:
            continue
        found.append({"name": engine_name(test["cvar"]) or test["cvar"], "change": f"{test['cvar']}={test['value']}",
                      "fps_before": test.get("fps_before"), "fps_after": test.get("fps_after"),
                      "fps_delta": test.get("fps_delta"), "accepted": test.get("accepted")})
    return found[-8:]
