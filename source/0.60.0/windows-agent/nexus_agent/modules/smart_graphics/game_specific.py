"""Ajustes propios de cada juego.

Además de los grupos estándar de Unreal (sg.*), muchos juegos guardan en el
mismo archivo de usuario ajustes que solo ellos entienden. Aquí hay dos cosas:

- `own_settings`: leerlos todos, para enseñarlos tal cual. NEXUS no adivina qué
  hace un ajuste que no conoce.
- `KNOWN_GAMES`: lo que se sabe de juegos concretos **porque se midió**. Cada
  regla dice con qué datos se comprobó. Solo se usan valores vistos en el
  propio archivo del juego; nunca valores supuestos.

Todo sigue siendo el archivo de configuración del jugador: nunca ejecutables,
paquetes de datos ni la carpeta de instalación.
"""

from __future__ import annotations

from .planner import MIN_SMOOTH_FPS, Change
from .ue_config import SCALABILITY, UEConfig

# Claves que no son ajustes: resultados de pruebas internas, cachés, identidad del equipo.
_NOISE_PREFIXES = ("Last", "bFirstBoot", "bLastAssignment", "DisplayStatList", "Version",
                   "CultureName", "WwiseCultureName", "ControllerP", "SafeZoneScale",
                   "UserChosenDeviceProfileSuffix", "DesiredScreen")
_NOISE_SECTIONS = ("PBZQuickVerify", "PBZ.PSO")
_STANDARD = {"ResolutionSizeX", "ResolutionSizeY", "bUseVSync", "FrameRateLimit", "FullscreenMode",
             "PreferredFullscreenMode", "bUseDynamicResolution", "bUseHDRDisplayOutput",
             "HDRDisplayOutputNits", "AudioQualityLevel"}


def own_settings(config: UEConfig) -> list[dict]:
    """Ajustes del archivo que no son los estándar de Unreal, tal como están."""
    found = []
    for section in config.sections():
        if section == SCALABILITY or section in _NOISE_SECTIONS:
            continue
        bounds = config._section_range(section)
        if bounds is None:
            continue
        for index in range(*bounds):
            key, sep, value = config.lines[index].partition("=")
            key = key.strip()
            if (not sep or not key or key.startswith(";") or key in _STANDARD
                    or key.startswith(_NOISE_PREFIXES)):
                continue
            found.append({"section": section, "key": key, "value": value.strip()})
    return found


# ---------------------------------------------------------------- juegos conocidos

PBZ_SECTION = "GraphicsQualitySettings"
PBZ_RAYTRACING = "gq.Ind.RayTracingQualityLevel"

KNOWN_GAMES = [
    {
        "name": "Phantom Blade Zero",
        # se reconoce por la sección de ajustes propia del juego
        "settings_section": "/Script/ProjectPBZ.PBZSettingsLocal",
        "evidence": (
            "Medido el 19-11-2026 en este proyecto (RTX 3080, 3840x2160): con el trazado de rayos "
            "en 3 el juego dio 44-52 FPS y 9,2 GB de VRAM; en 0, 75-85 FPS y 7,1 GB. Bajar los "
            "grupos estándar de Épico a Medio no cambió los FPS."
        ),
        "standard_groups_effective": False,
        # Probado el 19-11-2026: NEXUS escribió el trazado de rayos de 0 a 3 con el juego
        # cerrado; el juego arrancó con él apagado (~89 FPS, 7,4 GB) y al salir volvió a
        # dejar 0 en el archivo. El archivo no manda: el ajuste solo cambia desde su menú.
        "obeys_file": False,
    },
]


def identify(config: UEConfig) -> dict | None:
    sections = config.sections()
    for game in KNOWN_GAMES:
        if game["settings_section"] in sections:
            return game
    return None


def plan_changes(config: UEConfig, mode: str, history: dict | None) -> tuple[list[Change], list[str], list[str]]:
    """Cambios en ajustes propios para un juego conocido: (cambios, decisiones, avisos)."""
    game = identify(config)
    if game is None:
        return [], [], []
    changes: list[Change] = []
    decisions: list[str] = []
    warnings: list[str] = []
    if game["name"] == "Phantom Blade Zero":
        current = config.get(PBZ_SECTION, PBZ_RAYTRACING)
        if not game["standard_groups_effective"]:
            warnings.append(
                "En Phantom Blade Zero los grupos estándar (sombras, reflejos, efectos…) no "
                "mostraron efecto medible; lo que decide los FPS es el trazado de rayos.")
        if current is None:
            warnings.append("No se encontró el ajuste de trazado de rayos en el archivo de este juego.")
            return changes, decisions, warnings

        fps = (history or {}).get("fps") or {}
        fps_avg = fps.get("avg") if fps.get("samples", 0) >= 12 else None
        if not game["obeys_file"]:
            # Solo recomendación: escribirlo no sirve y haría creer que el perfil hace algo.
            wanted = {"max_fps": "0", "balanced": "0", "ultra": "3"}.get(mode)
            if mode == "auto":
                wanted = "0" if (fps_avg is not None and fps_avg < MIN_SMOOTH_FPS and current != "0") else None
            advice = {"0": "apagar", "3": "poner al máximo"}
            if wanted is not None and wanted != current:
                decisions.append(
                    f"Recomendación para este modo: {advice[wanted]} el trazado de rayos, que ahora está en "
                    f"{current}. Hazlo en el menú de gráficos del juego.")
            else:
                decisions.append(f"Trazado de rayos en {current}: coincide con lo que pide este modo.")
            warnings.append(
                "Phantom Blade Zero no obedece los cambios hechos en su archivo de ajustes (probado: "
                "NEXUS escribió el trazado de rayos y el juego arrancó con su propio valor). En este "
                "juego NEXUS solo recomienda; los gráficos se cambian desde su menú.")
            return changes, decisions, warnings
        target, reason = None, ""
        if mode == "max_fps":
            target, reason = "0", "MAX FPS: trazado de rayos apagado (medido: de ~48 a ~78 FPS en 4K)"
        elif mode == "balanced":
            target, reason = "0", "Equilibrado: el trazado de rayos al máximo costó ~30 FPS y 2 GB de VRAM"
        elif mode == "ultra":
            target, reason = "3", "ULTRA: trazado de rayos al máximo (es lo que más FPS cuesta en este juego)"
        elif mode == "auto":
            if current != "0" and fps_avg is not None and fps_avg < MIN_SMOOTH_FPS:
                target = "0"
                reason = f"FPS medidos: {fps_avg} de media, por debajo de {MIN_SMOOTH_FPS}; se apaga el trazado de rayos"
                decisions.append(f"Medido: {fps_avg} FPS de media con trazado de rayos en {current}; se apaga.")
            elif current != "0" and fps_avg is None:
                decisions.append(
                    "Trazado de rayos activo y aún sin FPS medidos suficientes: se deja como está. "
                    "Tras una partida, AUTO AI decidirá con la medición.")
            else:
                decisions.append("Trazado de rayos: se deja como está (los FPS medidos no piden cambiarlo).")
        if target is not None and current != target:
            changes.append(Change(f"own:{PBZ_SECTION}", PBZ_RAYTRACING, "Trazado de rayos (ajuste propio del juego)",
                                  current, target, reason))
    return changes, decisions, warnings
