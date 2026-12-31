"""Base de conocimiento propia de NEXUS.

Dos niveles que no se confunden:

- Conocimiento del MOTOR: lo que se sabe de cómo guarda sus ajustes un motor.
  Es un punto de partida para cualquier juego que lo use, nunca una prueba.
- Conocimiento del JUEGO: lo que se probó y midió en ese juego concreto, con la
  fecha y los datos. Solo esto puede marcar un ajuste como verificado.

Lo que trae NEXUS de serie (SEED) son las pruebas hechas en este proyecto. Lo
que se aprenda en cada PC se guarda aparte, en la carpeta de datos del usuario,
un archivo por juego.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

_LEVELS = {"0": "Bajo", "1": "Medio", "2": "Alto", "3": "Épico"}
_UE_NOTE = "grupo de calidad estándar de Unreal Engine (clase UGameUserSettings)"

ENGINE_KNOWLEDGE = {
    "Unreal Engine": {
        key: {"category": category, "note": _UE_NOTE, "values": _LEVELS}
        for key, category in {
            "sg.texturequality": "Texturas", "sg.shadowquality": "Sombras",
            "sg.globalilluminationquality": "Iluminación", "sg.reflectionquality": "Reflejos",
            "sg.postprocessquality": "Efectos", "sg.antialiasingquality": "Antialiasing",
            "sg.effectsquality": "Efectos", "sg.viewdistancequality": "Distancia de dibujado",
            "sg.foliagequality": "Distancia de dibujado", "sg.shadingquality": "Efectos",
            "sg.landscapequality": "Distancia de dibujado",
        }.items()
    } | {
        "sg.resolutionquality": {"category": "Escala de resolución", "values": None,
                                 "note": "escala de resolución estándar de Unreal; su efecto depende del escalador del juego"},
        "busevsync": {"category": "Sincronización vertical", "note": "ajuste estándar de Unreal", "values": {"True": "Sí", "False": "No"}},
        "frameratelimit": {"category": "Límite de FPS", "note": "ajuste estándar de Unreal (0 = sin límite)", "values": None},
        "resolutionsizex": {"category": "Resolución", "note": "ajuste estándar de Unreal", "values": None},
        "resolutionsizey": {"category": "Resolución", "note": "ajuste estándar de Unreal", "values": None},
        "fullscreenmode": {"category": "Resolución", "note": "ajuste estándar de Unreal",
                           "values": {"0": "Pantalla completa", "1": "Ventana sin bordes", "2": "Ventana"}},
    },
}

_TOWNFALL = ("El 18-11-2026 NEXUS escribió y restauró este archivo, idéntico byte a byte. Falta comprobar, "
             "abriendo y cerrando el juego, que conserva cada valor: hasta entonces no cuenta como verificado.")
_PBZ = ("Probado el 19-11-2026: NEXUS escribió el trazado de rayos de 0 a 3 con el juego cerrado; el juego "
        "arrancó con su propio valor (~89 FPS, 7,4 GB) y al salir volvió a escribir 0. Guarda sus ajustes "
        "reales en PBZLocalSetting.sav y PBZSharedSetting.sav (binarios, no se interpretan)")

SEED_GAMES = {
    # se reconocen por el nombre de la carpeta de proyecto de Unreal
    "townfall": {
        "name": "SILENT HILL: Townfall",
        "notes": [
            _TOWNFALL,
            "El efecto de cada ajuste en los FPS no está medido uno por uno.",
            "Investigado el 19-11-2026: el juego guarda sus ajustes reales en DisplaySettings.sav (guardado de "
            "Unreal, 29 valores: escalador DLSS, trazado de rayos, Reflex, modo de ventana, resolución…). Los "
            "grupos de calidad están en los dos sitios: desde la 0.39 NEXUS los escribe en los dos y, al terminar "
            "la partida, mira cuál conservó el juego.",
        ],
    },
    "ravage": {                                   # Halloween: The Game
        "name": "Halloween: The Game",
        "notes": [
            "Investigado el 19-11-2026: GameUserSettings.ini legible (38 valores). Sus guardados de ajustes "
            "(UserSettings y PlatformSettings .sav) empiezan por la marca 11 f1 20 c1, llevan una huella de 64 "
            "caracteres y el resto tiene entropía de 7,9 bits por byte: están cifrados o comprimidos con "
            "comprobación de integridad. NEXUS no los descifra.",
            "Usa Easy Anti-Cheat: el controlador de la gráfica y Windows se pueden cambiar; el archivo de ajustes, solo "
            "con confirmación expresa. Falta comprobar si el juego obedece su INI.",
        ],
    },
    "mortalshell2": {
        "name": "Mortal Shell II",
        "notes": [
            "Investigado el 20-11-2026 con fuentes de la comunidad, sin probar todavía en un PC con NEXUS: el juego vuelve "
            "a escribir algunas variables desde su propio código al arrancar. Ray Reconstruction "
            "(r.NGX.DLSS.DenoiserMode) no se puede activar por Engine.ini; solo lo consigue un mod que da órdenes con el "
            "juego abierto.",
            "Según el Engine.ini de un jugador, el propio juego guarda ahí sus opciones de trazado de rayos, generación de "
            "fotogramas y Reflex ([ConsoleVariables]). No pongas ese archivo en solo lectura: el juego lo usa para guardar.",
            "Los mods de ajustes de la comunidad cambian variables concretas en [SystemSettings] (sombras, Lumen, "
            "vegetación) y no los grupos de calidad. La guía de NEXUS hace lo mismo cuando puede leer las definiciones "
            "del juego.",
        ],
    },
    "projectpbz": {
        "name": "Phantom Blade Zero",
        "file_ignored": _PBZ,
        "notes": [
            "Investigado el 19-11-2026: sus ajustes reales están en PBZLocalSetting.sav y PBZSharedSetting.sav "
            "(marca propia PBZS, entropía 7,9 bits por byte) y en perfiles .inenc (8,0): cifrados. No se abren "
            "con ningún compresor conocido. NEXUS no los descifra; se puede aprender qué bytes cambian con cada "
            "opción, pero no escribirlos con seguridad.",
        ],
        # Variables del motor en el Engine.ini de usuario. Probado en ESTE juego (no vale para otros sin probar).
        "engine_overrides": [{
            "id": "raytracing_off", "name": "Trazado de rayos", "category": "Ray tracing",
            "off_text": "Lo decide el juego", "on_text": "Apagado desde Engine.ini",
            "modes": ["auto", "max_fps", "balanced"],
            "cvars": {"r.RayTracing.ForceAllRayTracingEffects": "0", "r.Lumen.HardwareRayTracing": "0",
                      "r.RayTracing.Shadows": "0", "r.RayTracing.Reflections": "0"},
            # El juego reescribe su archivo con el valor que usó de verdad: ahí se ve si obedeció.
            "accept_when": {"file": "GameUserSettings.ini", "key": "gq.Ind.RayTracingQualityLevel", "value": "0"},
            "reason": ("El trazado de rayos es lo que decide los FPS en este juego. Probado el 19-11-2026: con estas "
                       "variables el juego arrancó con el trazado de rayos apagado sin tocar su menú (82-112 FPS y "
                       "5-6 GB de VRAM en una partida de dos minutos; antes 44-52 FPS y 9,2 GB)."),
        }],
        "menu_recommendations": [
            "Trazado de rayos: es lo que decide los FPS. Medido el 19-11-2026 (RTX 3080, 3840x2160): "
            "en nivel 3, 44-52 FPS y 9,2 GB de VRAM; apagado, 75-92 FPS y 7,1-7,5 GB.",
            "Los grupos estándar (sombras, reflejos, efectos) no mostraron efecto medible en los FPS.",
        ],
    },
}


class KnowledgeBase:
    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / "game_config" / "knowledge"

    def _path(self, game_id: str) -> Path:
        return self.root / (re.sub(r"[^A-Za-z0-9_.-]", "_", game_id) + ".json")

    def learned(self, game_id: str) -> dict:
        try:
            return json.loads(self._path(game_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save(self, game_id: str, data: dict) -> None:
        from nexus_agent.core import readonly
        if readonly.blocked("knowledge.save"):
            return
        path = self._path(game_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def forget(self, game_id: str) -> bool:
        """Olvida lo aprendido en este PC sobre un juego (qué obedece y qué no). Lo que trae NEXUS de
        fábrica se queda. No se borra: se aparta a «olvidado» por si hiciera falta recuperarlo."""
        path = self._path(game_id)
        if not path.is_file():
            return False
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        target = self.root / "olvidado" / f"{path.stem}-{stamp}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        path.replace(target)
        return True

    @staticmethod
    def engine_overrides_catalog() -> list[dict]:
        """Todas las recetas de Engine.ini incluidas con NEXUS (para poner nombre a lo aplicado)."""
        return [item for seed in SEED_GAMES.values() for item in seed.get("engine_overrides", [])]

    def for_game(self, game_id: str, engine: dict) -> dict:
        """Lo que se sabe para analizar este juego: pistas del motor + pruebas del juego."""
        seed = SEED_GAMES.get(re.sub(r"[^a-z0-9]", "", (engine.get("project") or "").lower()), {})
        learned = self.learned(game_id)
        return {
            "engine_known": ENGINE_KNOWLEDGE.get(engine.get("name") or "", {}),
            "verified": {**seed.get("verified", {}), **learned.get("verified", {})},
            "accepted": {**seed.get("accepted", {}), **learned.get("accepted", {})},
            "labels": learned.get("labels", {}),
            # Valores que se vieron en cada clave cuando la persona cambió el menú del juego (aprender mirando).
            "observed": learned.get("observed", {}),
            "observed_locations": learned.get("observed_locations"),
            "option_evidence": learned.get("option_evidence", {}),
            "ignored_files": learned.get("ignored_files", {}),
            "preset_events": learned.get("preset_events", {}),
            "visual_menu": learned.get("visual_menu", {}),
            "menu_only": {**seed.get("menu_only", {}), **learned.get("menu_only", {})},
            # Lo comprobado en el guardado de ajustes (.sav) va aparte: que el juego devuelva su .ini no dice
            # nada del .sav (muchas veces lo devuelve justo porque manda el .sav).
            "menu_only_save": dict(learned.get("menu_only_save", {})),
            "file_ignored": seed.get("file_ignored") or (None if learned.get("ignored_files") else learned.get("file_ignored")),
            "menu_recommendations": seed.get("menu_recommendations", []) + learned.get("menu_recommendations", []),
            "engine_overrides": seed.get("engine_overrides", []) + learned.get("engine_overrides", []),
            "notes": seed.get("notes", []) + learned.get("notes", []),
            "sources": [label for label, present in (
                ("pruebas incluidas con NEXUS", bool(seed)), ("aprendido en este PC", bool(learned))) if present],
        }
