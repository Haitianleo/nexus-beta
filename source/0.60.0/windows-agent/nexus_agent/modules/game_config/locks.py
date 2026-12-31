"""«No tocar»: tipos de ajuste que la persona fija en un juego y que NEXUS no cambia nunca.

Se fija por tipo de ajuste (sombras, trazado de rayos…), el mismo nombre que ve la persona en
la tabla de optimización. Vale para todos los caminos: el archivo de ajustes, Engine.ini, las
pruebas de AUTO AI y la guía de ajustes. Si NEXUS ya lo había cambiado, vuelve a como estaba.
"""

from __future__ import annotations

import re

from . import catalog

# Tipos de ajuste que NEXUS puede llegar a cambiar, en el orden en que se enseñan.
ORDER = ("Ray tracing", "Sombras", "Iluminación", "Reflejos", "Efectos", "Oclusión ambiental",
         "Distancia de dibujado", "Texturas", "Antialiasing", "Escala de resolución", "Resolución",
         "Sincronización vertical", "Límite de FPS",
         # 0.40: ajustes nuevos del controlador de la gráfica y de Windows por juego
         "Optimización multihilo", "Caché de sombreadores", "Optimizaciones de ventana", "Frecuencia variable",
         "HDR automático")


def category_of(key: str) -> str | None:
    """Tipo de ajuste de una clave del archivo de ajustes o de una variable del motor."""
    lower = key.lower()
    if re.search(r"ray.?trac|path.?trac|lumen.*hardware", lower):
        return "Ray tracing"
    if "shadow" in lower:            # p. ej. r.Shadow.MaxResolution es de sombras, no de resolución
        return "Sombras"
    found = catalog.categorize(key)
    if found is None:
        from .ue_exe import explore_category     # tarde: ue_exe usa este módulo para sus nombres
        found = explore_category(key)             # p. ej. la niebla o la hierba, que el nombre no clasifica
    return found


def canonical(name: str) -> str:
    """El nombre de un tipo de ajuste tal como lo guarda NEXUS (en español), aunque llegue traducido:
    la API enseña los nombres en el idioma de la ventana, y la ventana devuelve el que ve."""
    if name in ORDER:
        return name
    from nexus_agent import i18n

    for language in i18n.languages():
        for spanish in ORDER:
            if i18n.tr(spanish, language) == name:
                return spanish
    return name


def ordered(categories) -> list[str]:
    """Solo los tipos que NEXUS puede cambiar, en el orden de la tabla."""
    present = set(categories)
    return [name for name in ORDER if name in present]
