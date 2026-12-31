"""Variables del motor que un juego de Unreal lleva escritas en su ejecutable.

Solo lectura: se buscan en el .exe los NOMBRES de las variables de consola (texto normal,
sin cifrar). No se modifica, no se desensambla ni se ejecuta nada. Sirve aunque los paquetes
del juego estén cifrados, y descubre también las variables propias de cada juego.
"""

from __future__ import annotations

import mmap
import re
from pathlib import Path

from .ue_baseline import BASELINE

STANDARD = ("r", "sg", "fx", "foliage", "grass", "landscape", "t", "a", "p", "au", "net", "slate", "wp", "s")
# Cualquier prefijo corto en minúsculas: así salen también las variables propias de cada juego.
_WIDE = re.compile(rb"(?<![A-Za-z0-9_.]\x00)((?:[a-z]\x00){1,10}\.\x00(?:[A-Za-z0-9_.]\x00){2,80})\x00\x00")
_NAME = re.compile(r"^[a-z]{1,10}\.[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+){0,6}$")
MAX_EXE = 2 << 30

# Variables estándar de Unreal que más pesan en el rendimiento. Que existan en el ejecutable no
# significa que el juego las obedezca: eso se prueba y se mide en cada juego.
TUNABLE = {
    "r.RayTracing.ForceAllRayTracingEffects": ("Trazado de rayos (todos los efectos)", "Ray tracing", "0"),
    "r.Lumen.HardwareRayTracing": ("Lumen con trazado de rayos por hardware", "Ray tracing", "0"),
    "r.ScreenPercentage": ("Escala de resolución (%)", "Escala de resolución", "75"),
    "r.VolumetricFog": ("Niebla volumétrica", "Efectos", "0"),
    "r.VolumetricCloud": ("Nubes volumétricas", "Efectos", "0"),
    "r.Shadow.MaxResolution": ("Resolución máxima de sombras", "Sombras", "1024"),
    "r.Shadow.Virtual.Enable": ("Sombras virtuales", "Sombras", "0"),
    "r.ViewDistanceScale": ("Distancia de dibujado", "Distancia de dibujado", "0.8"),
    "r.MotionBlurQuality": ("Desenfoque de movimiento", "Posprocesado", "0"),
    "r.DepthOfFieldQuality": ("Profundidad de campo", "Posprocesado", "0"),
    "r.BloomQuality": ("Resplandor", "Posprocesado", "2"),
    "r.SSR.Quality": ("Reflejos en pantalla", "Reflejos", "1"),
    "r.Lumen.Reflections.Allow": ("Reflejos de Lumen", "Reflejos", "0"),
    "r.AmbientOcclusionLevels": ("Oclusión ambiental", "Iluminación global", "0"),
    "r.Streaming.PoolSize": ("Memoria de texturas (MB)", "Calidad de texturas", "3000"),
    "r.MaxAnisotropy": ("Filtrado anisotrópico", "Calidad de texturas", "8"),
    "foliage.DensityScale": ("Densidad de vegetación", "Vegetación", "0.6"),
}
# 0.43: lo que AUTO AI prueba sola por Engine.ini, una variable por partida, en un juego de Unreal que ignora
# su archivo de ajustes (p. ej. Phantom Blade Zero). Solo las que existen en el ejecutable del juego. Los
# valores son bajadas moderadas; apagar algo del todo va al final de su grupo. Nada de trazado de rayos.
# (variable, valor, nombre, grupo, tipo de ajuste para «No tocar» si el nombre no lo dice, niveles que baja)
EXPLORE = (
    ("r.Shadow.Virtual.ResolutionLodBiasDirectional", "0", "Resolución de las sombras del sol", "Sombras", "Sombras", 1),
    ("r.Shadow.Virtual.ResolutionLodBiasLocal", "1", "Resolución de las sombras de las luces", "Sombras", "Sombras", 1),
    ("r.Shadow.Virtual.SMRT.RayCountDirectional", "4", "Suavizado de las sombras", "Sombras", "Sombras", 1),
    ("r.Shadow.MaxResolution", "1024", "Resolución máxima de sombras", "Sombras", "Sombras", 1),
    ("r.Shadow.DistanceScale", "0.8", "Distancia de las sombras", "Sombras", "Sombras", 1),
    ("r.ContactShadows", "0", "Sombras de contacto", "Sombras", "Sombras", 1),
    ("r.ScreenPercentage", "85", "Escala de resolución (%)", "Escala de resolución", "Escala de resolución", 1),
    ("r.VolumetricFog.GridPixelSize", "16", "Detalle de la niebla volumétrica", "Niebla y volumétricos", "Efectos", 1),
    ("r.VolumetricFog.GridSizeZ", "64", "Profundidad de la niebla volumétrica", "Niebla y volumétricos", "Efectos", 1),
    ("r.LightShaftQuality", "0", "Rayos de luz", "Niebla y volumétricos", "Efectos", 1),
    ("r.VolumetricFog", "0", "Niebla volumétrica", "Niebla y volumétricos", "Efectos", 2),
    ("r.VolumetricCloud", "0", "Nubes volumétricas", "Niebla y volumétricos", "Efectos", 2),
    ("r.ViewDistanceScale", "0.8", "Distancia de dibujado", "Distancia de dibujado", "Distancia de dibujado", 1),
    ("r.StaticMeshLODDistanceScale", "1.25", "Distancia de detalle de los objetos", "Distancia de dibujado",
     "Distancia de dibujado", 1),
    ("r.SkeletalMeshLODBias", "1", "Detalle de los personajes a lo lejos", "Distancia de dibujado",
     "Distancia de dibujado", 1),
    ("foliage.DensityScale", "0.6", "Densidad de vegetación", "Vegetación", "Distancia de dibujado", 1),
    ("grass.densityScale", "0.6", "Densidad de la hierba", "Vegetación", "Distancia de dibujado", 1),
    ("grass.CullDistanceScale", "0.8", "Distancia de la hierba", "Vegetación", "Distancia de dibujado", 1),
    ("foliage.LODDistanceScale", "0.8", "Distancia de detalle de la vegetación", "Vegetación", "Distancia de dibujado", 1),
    ("r.MotionBlurQuality", "0", "Desenfoque de movimiento", "Posprocesado", "Efectos", 1),
    ("r.DepthOfFieldQuality", "1", "Profundidad de campo", "Posprocesado", "Efectos", 1),
    ("r.BloomQuality", "2", "Resplandor", "Posprocesado", "Efectos", 1),
    ("r.LensFlareQuality", "0", "Destellos de lente", "Posprocesado", "Efectos", 1),
    ("r.SceneColorFringeQuality", "0", "Aberración cromática", "Posprocesado", "Efectos", 1),
    ("r.SSR.Quality", "1", "Reflejos en pantalla", "Reflejos", "Reflejos", 1),
    ("r.Lumen.Reflections.DownsampleFactor", "2", "Resolución de los reflejos de Lumen", "Reflejos", "Reflejos", 1),
    ("r.Lumen.Reflections.Allow", "0", "Reflejos de Lumen", "Reflejos", "Reflejos", 2),
)
_EXPLORE = {row[0].lower(): row for row in EXPLORE}
VALUE = re.compile(r"^-?\d{1,6}(\.\d{1,4})?$")
# Nombre comprensible de los niveles de calidad propios de cada juego (p. ej. gq.LightingQualityLevel).
OWN_NAMES = {"Shadow": "Sombras", "Lighting": "Iluminación", "Effect": "Efectos", "Reflection": "Reflejos",
             "PostProcess": "Posprocesado", "AmbientOcclusion": "Oclusión ambiental",
             "ViewDistance": "Distancia de dibujado", "SceneDetail": "Detalle de escena"}


def explore(names) -> list[dict]:
    """Las variables de EXPLORE que este juego lleva en su ejecutable, con el nombre tal como lo escribe él."""
    lower = {n.lower(): n for n in names}
    return [{"cvar": lower[cvar.lower()], "value": value, "name": name, "group": group, "drop": drop}
            for cvar, value, name, group, _category, drop in EXPLORE if cvar.lower() in lower]


def explore_category(cvar: str) -> str | None:
    row = _EXPLORE.get(cvar.lower())
    return row[4] if row else None


def explore_drop(cvar: str, value) -> int | None:
    """Niveles de calidad que baja una de estas pruebas (el valor de una escala no es un nivel)."""
    row = _EXPLORE.get(str(cvar).lower())
    return row[5] if row and str(value) == row[1] else None


def label(cvar: str) -> str:
    """Nombre de una variable del motor que entiende cualquiera, sin el nombre técnico."""
    low = cvar.lower()
    known = next((name for key, (name, _c, _v) in TUNABLE.items() if key.lower() == low), None)
    if known:
        return known
    if low in _EXPLORE:
        return _EXPLORE[low][2]
    own = next((name for word, name in OWN_NAMES.items() if word.lower() in low), None)
    if own:
        return own
    from .locks import category_of           # tarde: locks importa catalog, que no depende de aquí
    return category_of(cvar) or "Ajuste gráfico del juego"


def described(cvar: str, value) -> str:
    """«Sombras (gq.ShadowQualityLevel=1)»: la Beta quita el paréntesis técnico al enseñarlo."""
    return f"{label(cvar)} ({cvar}={value})"


def main_executable(executables: list[Path]) -> Path | None:
    usable = [p for p in executables if p.is_file()]
    return max(usable, key=lambda p: p.stat().st_size) if usable else None


def scan(exe: Path) -> list[str]:
    """Nombres de variables de consola (UTF-16) que aparecen en el ejecutable."""
    if exe.stat().st_size > MAX_EXE:
        return []
    names = set()
    with exe.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for match in _WIDE.finditer(data):
            name = match.group(1).decode("utf-16-le", "ignore")
            if _NAME.match(name) and len(name) <= 90:
                names.add(name)
    return sorted(names)


def summarize(names: list[str], project: str = "") -> dict:
    """Qué se encontró: variables propias del juego y las estándar que más pesan."""
    lower = {n.lower(): n for n in names}
    counts: dict[str, int] = {}
    for name in names:
        counts[name.split(".")[0]] = counts.get(name.split(".")[0], 0) + 1
    # Propias del juego: las que no están en la lista común del motor y cuyo prefijo agrupa varias
    # variables (una suelta suele ser ruido o una variable del motor de otra versión).
    known = {n.lower() for n in BASELINE}
    own = [n for n in names if n.lower() not in known]
    groups: dict[str, int] = {}
    for name in own:
        key = ".".join(name.split(".")[:2]) if name.split(".")[0] in STANDARD else name.split(".")[0]
        groups[key] = groups.get(key, 0) + 1
    custom = [n for n in own if groups[".".join(n.split(".")[:2]) if n.split(".")[0] in STANDARD
                                      else n.split(".")[0]] >= 3]
    quality = [n for n in custom if re.search(r"(Quality|QualityLevel|DetailLevel|DistanceLevel|Level)$", n)]
    tunable = [{"cvar": lower[k.lower()], "name": label, "category": category, "suggested": value}
               for k, (label, category, value) in TUNABLE.items() if k.lower() in lower]
    return {"total": len(names), "custom": custom[:200], "quality": quality[:60], "tunable": tunable,
            "explore": explore(names)}
