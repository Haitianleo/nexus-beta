"""Qué prueba AUTO AI primero (0.43, parte C): lo que más alivia lo que limita ESTE PC.

Cruza tres cosas:

1. Lo que limita el PC con este juego. MEDIDO jugando (gráfica, procesador, memoria de vídeo, RAM) si hay
   muestras; si todavía no las hay, un punto de partida sacado del hardware y marcado como ESTIMADO
   hasta que se mida.
2. Lo que alivia bajar cada tipo de ajuste (`pcfit.LOAD`: lo que NEXUS ya sabe de cada categoría).
3. La ficha del juego, si NEXUS la trae (`sheets.py`): cuánto cuesta cada ajuste en ESE juego y cuánto se
   nota. Primero lo que cuesta más y se nota menos.

Esto solo ordena (y deja fuera lo que no puede ayudar). Qué se queda y qué se deshace lo sigue decidiendo
la medición de cada partida: la regla no cambia.
"""

from __future__ import annotations

from . import pcfit

MEASURED, ESTIMATED = pcfit.MEASURED, pcfit.ESTIMATED
RESOURCES = ("gpu", "cpu", "vram", "ram")
RELIEF = {"baja": 2, "baja un poco": 1, "igual": 0}
LOW, MID, HIGH = "baja", "media", "alta"


def _tier(hw: dict) -> str | None:
    """Gama de la gráfica para la resolución de la pantalla, con la misma tabla que ya usa NEXUS para las
    texturas (VRAM frente a resolución). Sin VRAM leída, no se sabe."""
    from nexus_agent.modules.smart_graphics.planner import texture_cap
    if hw.get("gpu_integrated_only"):
        return LOW
    if not hw.get("vram_gb"):
        return None
    level = texture_cap(hw["vram_gb"], (hw.get("screen") or {}).get("height"))[0]
    return {1: LOW, 2: MID}.get(level, HIGH)


def limits(press: dict | None, hw: dict | None) -> dict:
    """Qué recursos aprietan y con qué peso. `basis`: measured, estimated o None (no se sabe nada).

    Medido confirmado pesa 3, medido probable 2 y estimado 1 o 2: lo medido siempre manda."""
    press, hw = press or {}, hw or {}
    weights: dict[str, int] = {}
    notes: list[str] = []
    measured = {k: v for k, v in press.items() if k in RESOURCES and v.get("basis") == MEASURED}
    for key, item in measured.items():
        weights[key] = 2 if item.get("status") == "probable" else 3
        notes.append(item["text"])
    capped = (press.get("cap") or {}).get("basis") == MEASURED
    if measured or capped:
        for key in ("vram", "ram"):                       # lo estimado acompaña, con menos peso
            if key not in weights and (press.get(key) or {}).get("basis") == ESTIMATED:
                weights[key] = 1
                notes.append(press[key]["text"])
        confirmed = {k for k, v in measured.items() if v.get("status") != "probable"}
        return {"basis": MEASURED, "weights": weights, "notes": notes, "tier": _tier(hw), "capped": capped,
                # Limita el procesador y la gráfica va holgada, confirmado: bajar lo que solo descarga la gráfica
                # no puede subir los FPS; no se gasta una partida en probarlo.
                "confirmed": sorted(confirmed), "skip_unhelpful": bool(confirmed) and "gpu" not in weights}
    tier = _tier(hw)
    if hw.get("gpu_integrated_only"):
        weights["gpu"] = 2
        weights["vram"] = 2
    elif tier == LOW:
        weights["vram"] = 2
    elif tier == MID:
        weights["vram"] = 1
    if (press.get("vram") or {}).get("basis") == ESTIMATED:
        weights.setdefault("vram", 1)
        notes.append(press["vram"]["text"])
    if hw.get("cpu_threads") and hw["cpu_threads"] <= 4:
        weights["cpu"] = 1
    if hw.get("ram_gb") is not None and hw["ram_gb"] <= 8.5:
        weights["ram"] = 1
    known = bool(weights) or tier is not None
    return {"basis": ESTIMATED if known else None, "weights": weights, "notes": notes, "tier": tier,
            "capped": False, "confirmed": [], "skip_unhelpful": False}


def relief(category: str, lim: dict, only: list | None = None) -> int:
    """Cuánto alivia bajar esa categoría lo que aprieta en este PC (0: nada). `only`: solo esos recursos."""
    load = (pcfit.LOAD.get(category) or ({}, ""))[0]
    return sum(weight * RELIEF.get(load.get(resource, "igual"), 0) for resource, weight in lim["weights"].items()
               if only is None or resource in only)


def wants_textures(lim: dict) -> bool:
    """Las texturas no suben los FPS de media: solo se prueban si la memoria aprieta de verdad (medido, o
    una gráfica con poca memoria de vídeo para la resolución). «Justa» no basta."""
    return lim["weights"].get("vram", 0) >= 2 or lim["weights"].get("ram", 0) >= 2


def order(items: list, lim: dict, category=lambda item: item["category"], sheet: dict | None = None) -> tuple[list, list]:
    """(ordenados, dejados fuera). Primero lo que libera memoria si está llena de verdad; después lo que más
    alivia lo que limita; a igualdad, lo que la ficha del
    juego dice que cuesta más y se nota menos; a igualdad, el orden que ya traían."""
    sheet = sheet or {}
    ranked, skipped = [], []
    for index, item in enumerate(items):
        cat = category(item)
        score = relief(cat, lim)
        if lim.get("skip_unhelpful") and relief(cat, lim, lim.get("confirmed")) == 0:
            skipped.append(item)
            continue
        row = sheet.get(cat) or {}
        worth = (row.get("cost") or 0) - (row.get("visual") or 0) if row.get("cost") else 0
        # Memoria llena y confirmada (da tirones): lo que más la libera va delante de todo lo demás, aunque la
        # gráfica también vaya al límite (que es lo normal en casi cualquier juego sin tope de FPS).
        urgent = relief(cat, lim, [r for r in ("vram", "ram") if r in (lim.get("confirmed") or [])])
        ranked.append((-urgent, -score, -worth, index, item))
    ranked.sort(key=lambda row: row[:4])
    return [row[4] for row in ranked], skipped


MEASURED_TEXT = {"gpu": "Medido jugando: en este PC limita la gráfica.",
                 "cpu": "Medido jugando: en este PC limita el procesador.",
                 "vram": "Medido jugando: en este PC se llena la memoria de vídeo.",
                 "ram": "Medido jugando: en este PC se llena la RAM."}
ESTIMATED_TEXT = {"gpu": "Estimado por el hardware, sin medir todavía: puede limitar la gráfica.",
                  "cpu": "Estimado por el hardware, sin medir todavía: puede limitar el procesador.",
                  "vram": "Estimado por el hardware, sin medir todavía: puede faltar memoria de vídeo.",
                  "ram": "Estimado por el hardware, sin medir todavía: puede faltar RAM."}
TIER_LINE = {LOW: "Punto de partida estimado: gráfica de gama baja para tu pantalla.",
             MID: "Punto de partida estimado: gráfica de gama media para tu pantalla.",
             HIGH: "Punto de partida estimado: gráfica de gama alta para tu pantalla."}


def explain(lim: dict, first: list[str]) -> list[str]:
    """Frases para la persona: de dónde sale el orden y si es medido o estimado."""
    lines = []
    if lim["basis"] == MEASURED:
        lines += [MEASURED_TEXT[r] if lim["weights"][r] >= 2 else ESTIMATED_TEXT[r]
                  for r in RESOURCES if lim["weights"].get(r)]
        if lim.get("capped") and not lines:
            lines.append("Medido jugando: ni la gráfica ni el procesador van al límite; frena un tope de FPS.")
    elif lim["basis"] == ESTIMATED:
        if lim.get("tier"):
            lines.append(TIER_LINE[lim["tier"]])
        lines += [ESTIMATED_TEXT[r] for r in RESOURCES if lim["weights"].get(r)]
        lines.append("Es una estimación: se corrige sola con lo que se mida en tu próxima partida.")
    else:
        lines.append("Sin datos del hardware ni mediciones: AUTO AI prueba en el orden habitual.")
    if first and lim["basis"]:
        lines.append(f"AUTO AI prueba primero: {', '.join(first[:3])}.")
    if lim.get("skip_unhelpful"):
        lines.append("Lo que solo descarga la gráfica no se prueba: aquí no subiría los FPS.")
    return lines
