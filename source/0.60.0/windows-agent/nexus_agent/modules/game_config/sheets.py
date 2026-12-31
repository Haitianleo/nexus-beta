"""Fichas de juegos que NEXUS trae dentro (0.43): cuánto cuesta cada tipo de ajuste en ESE juego y cuánto
se nota al bajarlo.

Salen de la lista hecha con búsqueda web (`tools/game_settings_list.py compact`). Solo se usan para
ORDENAR qué prueba AUTO AI primero. No deciden valores (eso sale del archivo del juego), ni si un cambio
se queda (eso lo dice la medición), ni nada sobre antitrampas (eso solo lo detecta NEXUS en el PC): por
eso la ficha reducida no lleva ni valores ni antitrampas.

Un juego sin ficha no es un problema: AUTO AI ordena con lo que ya sabe de cada tipo de ajuste.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

FILE = Path(__file__).with_name("settings_sheets.json")
LEVEL = {"low": 1, "medium": 2, "high": 3}
# Categoría de la lista -> categoría de NEXUS. Lo que no está aquí (escalador, resolución, sincronización,
# límite de FPS, otros) no entra: AUTO AI no lo prueba bajándolo un nivel.
CATEGORY = {"shadows": "Sombras", "lighting": "Iluminación", "effects": "Efectos", "post_processing": "Efectos",
            "reflections": "Reflejos", "textures": "Texturas", "geometry": "Geometría y detalle",
            "foliage": "Distancia de dibujado", "view_distance": "Distancia de dibujado",
            "anti_aliasing": "Antialiasing", "ray_tracing": "Ray tracing"}


def _name(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text).lower())


def compact(games: list[dict]) -> dict:
    """Las fichas largas de la lista, reducidas a lo que NEXUS usa: por categoría, coste y cuánto se nota."""
    out = {}
    for game in games:
        categories: dict[str, dict] = {}
        for s in game.get("settings") or []:
            category, cost = CATEGORY.get(s.get("category")), LEVEL.get(s.get("fps_cost"))
            if not category or not cost:
                continue                                  # coste desconocido: no se inventa
            row = {"cost": cost, "visual": LEVEL.get(s.get("visual_impact")), "menu": s.get("menu_name")}
            best = categories.get(category)
            # Varios ajustes del mismo tipo: manda el que más cuesta y, a igualdad, el que menos se nota.
            if best is None or (row["cost"], -(row["visual"] or 2)) > (best["cost"], -(best["visual"] or 2)):
                categories[category] = row
        if categories:
            key = f"steam:{game['steam_app_id']}" if game.get("steam_app_id") else f"name:{_name(game['game'])}"
            out[key] = {"name": game["game"], "categories": categories}
    return out


@lru_cache(maxsize=1)
def _all() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8")).get("games") or {}
    except (OSError, ValueError):
        return {}


def for_game(game) -> dict:
    """{categoría de NEXUS: {'cost': 1-3, 'visual': 1-3 o None, 'menu': nombre}} o {} si no hay ficha."""
    games = _all()
    found = None
    if getattr(game, "launcher", "") == "steam" and getattr(game, "app_id", None):
        found = games.get(f"steam:{game.app_id}")
    found = found or games.get(f"name:{_name(getattr(game, 'name', ''))}")
    if found is None:
        wanted = _name(getattr(game, "name", ""))
        found = next((g for g in games.values() if wanted and _name(g["name"]) == wanted), None)
    return dict((found or {}).get("categories") or {})


def line(sheet: dict) -> str | None:
    """La frase que ve la persona cuando el orden de las pruebas usa la ficha. Siempre dice de dónde sale:
    de guías, no de este PC. La ficha solo ordena; lo que se queda lo decide la medición."""
    top = sorted((c for c, row in sheet.items() if row.get("cost")), key=lambda c: -sheet[c]["cost"])[:3]
    if not top:
        return None
    return (f"Según guías, no medido en tu PC: en este juego lo que más FPS cuesta es {', '.join(top)}. "
            "Solo sirve para ordenar las pruebas; lo que se queda lo decide la medición.")
