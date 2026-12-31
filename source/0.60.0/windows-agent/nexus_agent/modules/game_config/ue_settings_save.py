"""¿Es este .sav un guardado de AJUSTES GRÁFICOS? Sirve para cualquier juego de Unreal.

Muchos juegos de Unreal ignoran su GameUserSettings.ini: al arrancar leen sus grupos de
calidad de un guardado propio (.sav) y vuelven a escribir el .ini con esos valores. Para
que la optimización dure hay que cambiar también el .sav.

Se mira lo que tiene dentro: un .sav cuenta como guardado de ajustes gráficos si el lector
GVAS lo entiende entero y guarda al menos DOS grupos de calidad conocidos (sombras, reflejos,
texturas, iluminación, posprocesado…) o TRES ajustes gráficos reconocibles. El nombre solo
sirve para descartar: una partida o un perfil («SaveGameSlot1», «ProfileData») no se toca
aunque lleve alguna opción gráfica, ni nada de más de 128 KB.

Lo que no se entiende (cifrado, comprimido o con formato propio) queda «no reconocido»,
con el motivo. Nunca se adivina qué byte es qué.
"""

from __future__ import annotations

import math
import re
from collections import Counter

from . import ue_save

# Un guardado de ajustes ocupa unos pocos KB; las partidas, cientos.
MAX_SETTINGS_BYTES = 128 * 1024
MIN_GROUPS = 2          # al menos dos grupos de calidad (sombras, texturas…)
MIN_GRAPHIC = 3         # o al menos tres ajustes gráficos reconocibles (trazado de rayos, escalador…)
# Partidas y perfiles: aunque lleven alguna opción gráfica, no son el sitio de los ajustes.
PROGRESS = re.compile(r"(?i)slot|savegame|save_?\d|\dgamesave|gamesave\d|autosave|checkpoint|campaign|progress|profile|cached|world|"
                      r"character|player\d")

# Grupo de calidad de Unreal (clave del .ini) ← nombres que usan los juegos en sus guardados,
# ya en minúsculas, sin «sg.», sin separadores y sin «quality/level/setting(s)/detail» al final.
GROUPS = {
    "sg.ShadowQuality": {"shadow", "shadows"},
    "sg.TextureQuality": {"texture", "textures", "texturedetail"},
    "sg.ReflectionQuality": {"reflection", "reflections"},
    "sg.GlobalIlluminationQuality": {"globalillumination", "gi", "lighting", "illumination"},
    "sg.PostProcessQuality": {"postprocess", "postprocessing", "postfx"},
    "sg.EffectsQuality": {"effects", "effect", "visualeffects", "vfx", "particles"},
    "sg.FoliageQuality": {"foliage", "vegetation", "grass"},
    "sg.ViewDistanceQuality": {"viewdistance", "drawdistance"},
    "sg.AntiAliasingQuality": {"antialiasing", "aa"},
    "sg.ShadingQuality": {"shading", "materials", "material"},
    "sg.LandscapeQuality": {"landscape", "terrain"},
}
_BY_NAME = {name: group for group, names in GROUPS.items() for name in names}
_SUFFIX = re.compile(r"(quality|level|setting|settings|detail)$")
# Escala de los grupos de calidad de Unreal: 0 bajo · 1 medio · 2 alto · 3 épico · 4 cinemático.
SCALE = re.compile(r"[0-4]")


def group_of(key: str) -> str | None:
    """Grupo de calidad de Unreal que guarda esta clave, o None si no es uno."""
    if re.fullmatch(r"sg\.[A-Za-z]+Quality", key):
        return key                                    # también los propios del juego, como sg.FogQuality
    plain = re.sub(r"[^a-z]", "", key.lower().removeprefix("sg."))
    plain = _SUFFIX.sub("", plain)
    return _BY_NAME.get(plain)


def entropy(raw: bytes) -> float:
    """Bits por byte: cerca de 8 = cifrado o comprimido."""
    if not raw:
        return 0.0
    counts = Counter(raw)
    total = len(raw)
    return -sum(n / total * math.log2(n / total) for n in counts.values())


def classify(name: str, raw: bytes) -> dict:
    """{'status', 'reason', 'groups'} de un .sav.

    status: «settings» (guardado de ajustes gráficos que NEXUS entiende), «other» (guardado de
    Unreal sin grupos de calidad: partida, perfil…) o «unrecognized» (se enseña como «No reconocido»).
    groups: {grupo del .ini: entrada del guardado} de los grupos de calidad encontrados.
    """
    if PROGRESS.search(name):
        return {"status": "other", "reason": "por su nombre es una partida o un perfil, no ajustes: no se toca.",
                "groups": {}}
    if not raw.startswith(ue_save.MAGIC):
        bits = entropy(raw)
        if bits >= 7.5:
            why = (f"no es un guardado estándar de Unreal y parece cifrado o comprimido ({bits:.1f} bits por "
                   "byte). NEXUS no lo interpreta ni lo escribe.")
        else:
            why = "no es un guardado estándar de Unreal, sino un formato propio del juego. NEXUS no lo interpreta ni lo escribe."
        return {"status": "unrecognized", "reason": why, "groups": {}}
    try:
        parsed = ue_save.read(raw)
    except ValueError as exc:
        return {"status": "unrecognized", "reason": f"guardado de Unreal que no se pudo leer ({exc}).", "groups": {}}
    from .catalog import categorize          # aquí dentro: catalog también usa este módulo

    groups: dict[str, dict] = {}
    for entry in parsed["entries"]:
        group = group_of(entry["key"])
        if group and group not in groups:
            groups[group] = entry
    graphic = sum(1 for e in parsed["entries"] if categorize(e["key"]))
    if len(groups) < MIN_GROUPS and graphic < MIN_GRAPHIC:
        return {"status": "other", "reason": "guardado de Unreal sin ajustes gráficos reconocibles.", "groups": {}}
    if len(raw) > MAX_SETTINGS_BYTES:
        return {"status": "other", "reason": "demasiado grande para ser solo de ajustes: no se toca.", "groups": {}}
    if parsed["skipped"]:
        # Hay propiedades que el lector no entiende: se lee, pero no se escribe nada en él.
        return {"status": "unrecognized", "groups": groups,
                "reason": f"guardado de ajustes con partes que NEXUS no entiende ({', '.join(parsed['skipped'][:3])}): "
                          "se lee, pero no se escribe."}
    return {"status": "settings", "groups": groups,
            "reason": f"guardado de ajustes gráficos ({graphic} ajustes, {len(groups)} grupos de calidad)."}


def writable_value(entry: dict, target: str) -> bool:
    """¿Se puede poner `target` (escala 0-4 de Unreal) en esta entrada sin adivinar nada?

    Solo si el guardado usa la misma escala (un número del 0 al 4) y el valor nuevo ocupa
    exactamente lo mismo. Si guarda palabras («High») u otra escala, no se escribe.
    """
    if entry.get("type") not in ("IntProperty", "StrProperty", "ByteProperty"):
        return False
    if not SCALE.fullmatch(str(entry.get("value", ""))) or not SCALE.fullmatch(str(target)):
        return False
    return ue_save.can_write(entry["type"], str(entry["value"]), str(target))
