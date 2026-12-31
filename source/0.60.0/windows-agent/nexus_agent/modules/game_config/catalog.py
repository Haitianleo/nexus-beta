"""Catálogo de ajustes gráficos de un juego y su estado.

Estados de un ajuste, que nunca se mezclan:

- DETECTADO: NEXUS encontró un posible ajuste gráfico.
- MODIFICABLE: además existe un mecanismo válido para cambiarlo.
- ACEPTADO: NEXUS lo cambió en ESTE juego y el juego conservó el valor.
- VERIFICADO: además se midió que el cambio produce un efecto real (FPS).

Y un cuarto resultado posible tras probar: SOLO_MENU, cuando se comprobó que el
juego ignora los cambios externos. Lo que funcionó en otro juego del mismo motor
solo sirve de pista («conocido del motor»); nunca cuenta como verificado.
"""

from __future__ import annotations

import re
from pathlib import PureWindowsPath

from . import menu_learning, presets, scales, schema, ue_settings_save

# Texto: se cambia solo el valor pedido. «registro»: preferencias de Unity (registry_store.py).
WRITABLE_FORMATS = ("ini", "cfg", "json", "yaml", "toml", "xml", "kv", "registro")

DETECTED, MODIFIABLE, VERIFIED, MENU_ONLY = "DETECTADO", "MODIFICABLE", "VERIFICADO", "SOLO_MENU"
ACCEPTED = "ACEPTADO"
SETTING_STATES = (DETECTED, MODIFIABLE, ACCEPTED, VERIFIED, MENU_ONLY)
WRITABLE_SAVE_TYPES = ("BoolProperty", "FloatProperty", "IntProperty", "StrProperty")

# (categoría, patrón sobre el nombre de la clave). El orden importa: gana el primero.
# Los patrones se prueban con el nombre tal cual y con sus palabras separadas («bUseHDRDisplayOutput» →
# «b Use HDR Display Output», «FSR4Sharpness» → «FSR 4 Sharpness»). Revisado el 20-11-2026 con los
# nombres reales de Phantom Blade Zero, SILENT HILL: Townfall y Halloween: The Game.
CATEGORIES = [
    ("Ray tracing", r"ray.?trac|rtx|pathtrac|lumen.*hardware|\brt(gi|ao|shadows|reflections)\b"),
    ("Latencia", r"reflex|low.?(input.?)?latency|anti.?lag|xell"),
    ("Generación de fotogramas", r"frame.?(to.?)?gen|fg.?mode|\bfg\b|dlss.?g\b|afmf|fluid.?motion"),
    ("DLSS", r"dlss|\bngx\b"),
    ("FSR", r"\bfsr\b|fidelityfx|superres"),
    ("XeSS", r"xess"),
    ("HDR", r"high.?dynamic.?range|auto.?exposure"),
    ("Escala de resolución", r"\bdrs\b|drsenabled|drsframerate|dynamic.?resolution"),
    ("Resolución", r"window.?borders|refresh.?rate|stereo(scop|.?3d|.?convergence)|screenmanager.?window.?position"),
    ("Límite de FPS", r"max.?variable.?fps|frame.?rate.?(target|setting|cap)|fps.?target"),
    ("Latencia", r"future.?frame.?rendering|render.?ahead|pre.?rendered.?frames"),
    ("Brillo", r"contrast"),
    ("Antialiasing", r"\bdlaa\b|nvidia.?dlaa"),
    ("Iluminación", r"additional.*lights|enlighten"),
    ("Distancia de dibujado", r"undergrowth|grass|culling.?preset|significance.?quality"),
    ("Efectos", r"sharpness|shader.?quality|lens.?distortion|water.?quality|settings.?water|ui.?blur|volumetric.?cloud"),
    ("Calidad general", r"setting.?quality|performance.?mode|graphics.?preset|^video.?preset$"),
    ("Memoria de vídeo", r"clamp.?gpu.?memory|vram.?enabled"),
    ("API gráfica", r"\bdx(11|12)(enabled)?\b|direct.?x.?version|graphics.?api|render.?backend"),
    # La resolución de las sombras es un ajuste de sombras, no la resolución de la pantalla.
    ("Sombras", r"shadow\w*[ ._]?(map)?[ ._]?(resolution|res\b|size)"),
    ("Escala de resolución", r"resolution.?(scale|quality)|render.?scale|screen.?percentage|upscal|dynamic.?res|pssr"),
    ("Resolución", r"resolution|screen.?(width|height)|^(width|height)$|fullscreen|window.?mode|display.?mode|setres|"
                   r"display.?monitor|aspect.?ratio|\bmonitor\b"),
    ("Brillo", r"gamma|bright"),
    ("Cámara", r"\bfov|field.?of.?view|letterbox"),
    ("Sincronización vertical", r"v.?sync|vertical.?sync"),
    ("Límite de FPS", r"frame.?(rate.?)?limit|fps.?(limit|cap|max)|max.?fps|target.?frame"),
    ("Texturas", r"textur|anisotrop|mip"),
    ("Sombras", r"shadow|sombra|\bombres?\b|schatten|csm.?quality|csm.?cascade|阴影|影の品質"),
    ("Texturas", r"纹理|テクスチャ"),
    ("Reflejos", r"reflejos?|reflets?|reflexionen|spiegelung|反射"),
    ("Iluminación", r"iluminacion|eclairage|beleuchtung|光照"),
    ("Oclusión ambiental", r"oclusion.?ambiental|occlusion.?ambiante|umgebungsverdeckung"),
    ("Antialiasing", r"suavizado.?de.?bordes|kantenglattung|multisample|mat_aaquality"),
    ("Efectos", r"efectos|effets|effekte|particulas|shader.?quality"),
    ("Geometría y detalle", r"model.?detail|detalle.?de.?modelos|r_rootlod"),
    ("Distancia de dibujado", r"distancia.?de.?dibujado|distance.?d.affichage|sichtweite"),
    ("Reflejos", r"reflect|\bssr\b"),
    ("Iluminación", r"global.?illum|\bgi\b|lighting|\blight\b|lumen|volumetric.?light"),
    ("Oclusión ambiental", r"ambient.?occ|\bssao\b|\bhbao\b|\bgtao\b|\bao\b"),
    ("Antialiasing", r"anti.?alias|\b(aa|taa|fxaa|smaa|msaa)\b"),
    ("Geometría y detalle", r"\bmesh\b|scene.?detail|detail.?(level|mode|quality)|geometr|tessellat"),
    ("Materiales", r"material"),
    ("Pelo", r"\bhair|groom"),
    ("Distancia de dibujado", r"view.?dist|draw.?dist|\blod\b|foliage|landscape|terrain|vegetation"),
    ("Efectos", r"effect|post.?process|particle|bloom|motion.?blur|depth.?of.?field|\bdof\b|shading|fog|volumetric|"
                r"film.?grain|chromatic|vignet|lens.?flare|sharpen|tone.?map"),
    ("HDR", r"hdr"),
    ("Calidad general", r"(graphics|overall|quality).?(quality|level|preset|profile)|^quality$|scalability"),
]
_COMPILED = [(name, re.compile(pattern, re.I)) for name, pattern in CATEGORIES]
# Palabras que delatan que la clave no es un ajuste aunque suene a gráfico. «Input» es de mandos y
# teclado, salvo en «LowInputLatency» (baja latencia).
_NOISE = re.compile(r"^last|benchmark|confirmed|desired|verify|version|culture|language|crash|telemetry|"
                    r"safezone|onbattery|mobile|inmenu|backgrounded|controller|input(?!.?latency)|audio|volume|"
                    r"subtitle|tutorial|^b?first", re.I)
# Corta un nombre en palabras: minúscula→Mayúscula, fin de siglas («HDRDisplay»), letras↔números y . _ -
_SPLIT = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])|[._\-]")

FRIENDLY = {
    "sg.resolutionquality": "Escala de resolución", "sg.viewdistancequality": "Distancia de dibujado",
    "sg.antialiasingquality": "Antialiasing", "sg.shadowquality": "Sombras",
    "sg.globalilluminationquality": "Iluminación global", "sg.reflectionquality": "Reflejos",
    "sg.postprocessquality": "Posprocesado", "sg.texturequality": "Calidad de texturas",
    "sg.effectsquality": "Efectos", "sg.foliagequality": "Vegetación", "sg.shadingquality": "Sombreado",
    "sg.landscapequality": "Terreno", "resolutionsizex": "Resolución (ancho)",
    "resolutionsizey": "Resolución (alto)", "busevsync": "Sincronización vertical",
    "frameratelimit": "Límite de FPS", "fullscreenmode": "Modo de pantalla",
    "busedynamicresolution": "Resolución dinámica", "busehdrdisplayoutput": "HDR",
    "hdrdisplayoutputnits": "HDR: brillo máximo (nits)",
}


def categorize(key: str) -> str | None:
    if _NOISE.search(key):
        return None
    key = schema.fold_label(key) if not key.isascii() else key
    spaced = _SPLIT.sub(" ", key)
    for name, pattern in _COMPILED:
        if pattern.search(key) or pattern.search(spaced):
            return name
    return None


def friendly_name(key: str, category: str) -> str:
    known = FRIENDLY.get(key.lower())
    if known:
        return known
    words = re.sub(r"(?<=[a-z])(?=[A-Z])|[._\-]", " ", key.split(".")[-1] if "." in key else key).strip()
    return f"{category}: {words}" if words else category


def build_settings(files: list[dict], knowledge: dict, write_allowed: dict) -> list[dict]:
    """Une lo leído de los archivos con lo que se sabe del motor y de este juego.

    `write_allowed` = {'allowed': bool, 'reason': str}: si NEXUS podría escribir en
    los archivos de ajustes del jugador de este juego (antitrampas, etc.).
    """
    settings = []
    links = menu_learning.links(knowledge.get("visual_menu", {}))
    verified = knowledge.get("verified", {})          # clave -> evidencia (solo de ESTE juego)
    accepted = knowledge.get("accepted", {})          # conservado por el juego, sin efecto medido aún
    menu_only = knowledge.get("menu_only", {})        # clave -> evidencia de que el juego la ignora (en su .ini)
    menu_only_save = knowledge.get("menu_only_save", {})   # lo mismo, comprobado en su guardado de ajustes
    records = knowledge.get("option_evidence", {})
    tracked = {row["key"] for row in records.values()}
    file_ignored = knowledge.get("file_ignored")      # el juego pisa su archivo entero
    engine_known = knowledge.get("engine_known", {})  # clave -> pista del motor
    labels = knowledge.get("labels", {})              # clave -> opción del menú aprendida comparando
    observed = knowledge.get("observed", {})          # clave -> valores vistos al cambiar el menú del juego
    # Un .txt junto a un .json del mismo nombre es la copia para leer a mano (p. ej. PBZSettings.txt de
    # un lector de ajustes): se usa el .json y no se repite cada ajuste dos veces.
    as_json = {(str(PureWindowsPath(i["path"]).parent).lower(), PureWindowsPath(i["path"]).stem.lower())
               for i in files if i.get("format") == "json"}
    for item in files:
        if item.get("opaque") or item.get("error"):
            continue
        path = PureWindowsPath(item["path"])
        if path.suffix.lower() == ".txt" and (str(path.parent).lower(), path.stem.lower()) in as_json:
            continue
        writable_format = item["format"] in WRITABLE_FORMATS
        user_file = item["role"] == "ajustes del jugador"
        read_only = str(item["role"]).startswith("solo lectura")
        # Guardado de AJUSTES gráficos del juego (nunca la partida): se reconoce por lo que tiene dentro,
        # grupos de calidad conocidos, no por el nombre. Se puede cambiar un valor en el sitio.
        settings_save = item["format"] == "gvas" and item.get("save_status") == "settings"
        in_save = item["format"] == "gvas"
        for entry in item["entries"]:
            key = entry["key"]
            if schema.private(entry["section"], key) or key.startswith("GstInput."):
                continue
            category = categorize(key)
            caption = entry.get("caption")
            if not category and caption and entry.get("choices") and not _NOISE.search(key):
                category = categorize(caption)
            hint = engine_known.get(key.lower())
            learned_label = labels.get(key)
            location = schema.identity(item["path"], entry["section"], key)
            link = links.get(location) if user_file and not hint and "choices" not in entry else None
            scoped = knowledge.get("observed_locations")
            seen = (scoped.get(schema.identity(item["path"], entry["section"], key))
                    if scoped is not None else observed.get(key))
            if schema.scoped(entry["section"], key):
                category = categorize(entry["section"]) or category
            if category is None and hint is None and learned_label is None and not seen and not link:
                if not (entry.get("choices") and schema.graphics_context(entry["section"], key)):
                    continue
                category = "Opción gráfica sin identificar"
            # Qué valores se sabe que admite: motor, propio archivo o lo aprendido mirando. Sin eso no se escribe.
            scale = None if in_save else scales.for_setting(
                {"key": key, "value": entry["value"], "section": entry["section"],
                 "slider": entry.get("slider"), "choices": entry.get("choices"),
                 "known_values": (hint or {}).get("values")}, item["entries"], seen)
            events = knowledge.get("preset_events", {}).get(location, [])
            if events and not hint and not in_save and "choices" not in entry and not scales.boolean_values(entry):
                levels = presets.inferred(events, entry["value"])
                # No inventar una dirección numérica que podría ser la inversa.
                scale = {"values": levels, "source": scales.PRESET} if levels else None
            if link and not in_save:
                levels = menu_learning.ordered(link["events"], entry["value"])
                scale = {"values": levels, "source": scales.MENU} if levels else None
                if levels:
                    category = link["category"]
                    caption = link["label"]
            category = category or (hint["category"] if hint else "Aprendido en el menú del juego")
            state, evidence, method, risk = DETECTED, "", None, "sin evaluar"
            line = "valor en el guardado de ajustes del juego (mismo tamaño)" if in_save else \
                "línea del archivo de ajustes del jugador"
            save_ok = settings_save and write_allowed["allowed"] and entry.get("type") in WRITABLE_SAVE_TYPES
            proof = records.get(location, {})
            ignored = knowledge.get("ignored_files", {}).get(str(item["path"]).casefold()) or file_ignored
            rejected = (menu_only_save if settings_save else menu_only).get(key) if key not in tracked else None
            if proof.get("bucket") in ("menu_only", "menu_only_save"):
                rejected = proof["text"]
            if read_only:
                # Archivo de un mod o fuera de las rutas oficiales del motor: se lee, nunca se escribe.
                evidence = f"Archivo de {item['role']}: NEXUS lo lee pero no lo cambia"
                risk = "ninguno: no se escribe"
            elif rejected or (ignored and not settings_save):
                # «El juego ignora su archivo» habla del .ini: su guardado de ajustes es justo lo que sí lee.
                state = MENU_ONLY
                evidence = rejected or ignored
                risk = "ninguno: no se escribe"
            elif proof.get("bucket") in ("verified", "accepted") and (save_ok or not in_save):
                state = VERIFIED if proof["bucket"] == "verified" else ACCEPTED
                evidence = proof["text"]
                method, risk = line, "bajo: con copia y restaurar"
            elif key not in tracked and key in verified and (save_ok or not in_save):
                state, evidence = VERIFIED, verified[key]
                method, risk = line, "bajo: con copia y restaurar"
            elif key not in tracked and key in accepted and (save_ok or not in_save):
                state, evidence = ACCEPTED, accepted[key]
                method, risk = line, "bajo: con copia y restaurar"
            elif save_ok:
                state = MODIFIABLE
                evidence = ("Valor del guardado de ajustes del juego; NEXUS puede cambiarlo sin tocar nada más. "
                            "Sin verificar en este juego")
                method, risk = "valor en el guardado de ajustes del juego (mismo tamaño)", "bajo: con copia y restaurar"
            elif user_file and writable_format and hint and write_allowed["allowed"]:
                state = MODIFIABLE
                evidence = f"Conocido del motor ({hint['note']}); sin verificar en este juego"
                method, risk = "línea del archivo de ajustes del jugador", "bajo: con copia y restaurar"
            elif user_file and writable_format and scale and write_allowed["allowed"]:
                state = MODIFIABLE
                evidence = (f"Valores {scales.SOURCE_TEXT[scale['source']]} ({', '.join(scale['values'])}); "
                            "sin verificar en este juego")
                method, risk = "valor del archivo de ajustes del jugador", "bajo: con copia y restaurar"
            elif hint:
                evidence = f"Conocido del motor ({hint['note']}); " + (
                    write_allowed["reason"] if not write_allowed["allowed"] else "sin mecanismo de escritura probado")
            else:
                evidence = "Nombre con aspecto de ajuste gráfico; sin comprobar que el juego lo use"
            settings.append({
                "key": key, "section": entry["section"],
                "name": learned_label["option"] if learned_label else caption or friendly_name(key, category),
                "learned_values": (learned_label or {}).get("values"),
                "value_type": entry.get("type"),
                "role": item["role"],
                "category": category, "value": entry["value"],
                "known_values": (hint or {}).get("values"),
                "scale": scale,
                "observations": seen or [],
                "preset_source": entry.get("preset_source"),
                "preset_transitions": len(events),
                "menu_transitions": len(link["events"]) if link else 0,
                "declared_values": [v for v, _ in entry.get("choices", [])],
                "file": item["path"], "format": item["format"],
                # Grupo de calidad de Unreal al que corresponde un valor de un guardado de ajustes
                # (p. ej. «Shadows» → sg.ShadowQuality): para escribirlo junto al del .ini.
                "group": ue_settings_save.group_of(key) if settings_save else None,
                "readable": True, "state": state, "evidence": evidence,
                "method": method, "risk": risk,
            })
    order = {VERIFIED: 0, ACCEPTED: 1, MODIFIABLE: 2, MENU_ONLY: 3, DETECTED: 4}
    settings.sort(key=lambda s: (order[s["state"]], s["category"], s["key"]))
    return settings
