"""Cálculo de la configuración gráfica para cada modo.

Función pura: recibe el estado actual, el hardware real y (si existe) el
historial medido, y devuelve los cambios con el motivo de cada uno. No toca
disco. Las reglas son deliberadamente explícitas para poder explicarlas.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

MODES = {
    "auto": "AUTO AI",
    "ultra": "ULTRA QUALITY",
    "balanced": "BALANCED",
    "max_fps": "MAX FPS",
}
LEVEL_NAMES = {0: "Bajo", 1: "Medio", 2: "Alto", 3: "Épico"}

# Grupos de escalabilidad estándar de Unreal (sg.*) y a qué opción corresponden.
SG_GROUPS = {
    "sg.TextureQuality": "Calidad de texturas",
    "sg.ShadowQuality": "Sombras",
    "sg.GlobalIlluminationQuality": "Iluminación global",
    "sg.ReflectionQuality": "Reflejos",
    "sg.PostProcessQuality": "Posprocesado (incluye oclusión ambiental)",
    "sg.AntiAliasingQuality": "Antialiasing",
    "sg.EffectsQuality": "Efectos y calidad volumétrica",
    "sg.ViewDistanceQuality": "Distancia de dibujado",
    "sg.FoliageQuality": "Vegetación",
    "sg.ShadingQuality": "Sombreado",
    "sg.LandscapeQuality": "Terreno",
}
MIN_SMOOTH_FPS = 55  # por debajo de esto AUTO AI baja calidad
HEAVY_GROUPS = ("sg.ShadowQuality", "sg.GlobalIlluminationQuality", "sg.ReflectionQuality")

# Opciones que el archivo estándar de Unreal no expone: cada juego las guarda a
# su manera, así que no se tocan desde fuera.
NOT_CONFIGURABLE = [
    "DLSS, FSR o XeSS y su modo (ajústalo en el menú del juego; lo que admite "
    "depende de tu tarjeta gráfica)",
    "Ray tracing (cada juego lo guarda en claves propias)",
    "NVIDIA Reflex (se activa en el menú del juego si lo ofrece)",
    "Escala de resolución de renderizado (sg.ResolutionQuality): su significado "
    "cambia según el escalador que use el juego, así que se deja como está",
    "HDR dentro del juego",
]


@dataclass
class Change:
    section: str  # "scalability" o "settings"
    key: str
    label: str
    current: str | None
    target: str
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)


def texture_cap(vram_gb: float | None, height: int | None) -> tuple[int, str]:
    """Nivel máximo de texturas que la VRAM permite sin riesgo de saturarla."""
    if vram_gb is None:
        return 2, "VRAM desconocida: se usa un nivel conservador"
    height = height or 1080
    if height >= 2160:
        level = 3 if vram_gb >= 12 else 2 if vram_gb >= 8 else 1
    elif height >= 1440:
        level = 3 if vram_gb >= 8 else 2 if vram_gb >= 6 else 1
    else:
        level = 3 if vram_gb >= 6 else 2 if vram_gb >= 4 else 1
    return level, f"{vram_gb:.0f} GB de VRAM a {height}p"


def _fmt_level(level: int) -> str:
    return f"{level} ({LEVEL_NAMES[level]})"


def build_plan(
    mode: str,
    scalability: dict[str, int | None],
    settings: dict[str, str | None],
    vram_gb: float | None,
    display: dict | None,
    history: dict | None = None,
    fps_target: float | None = None,
    fps_limit_enabled: bool = True,
) -> dict:
    # fps_target: el objetivo de FPS que puso la persona en este juego (None = los Hz de la pantalla).
    # fps_limit_enabled: su interruptor. Apagado, el límite de FPS del juego no se toca.
    if mode not in MODES:
        raise ValueError(f"Modo desconocido: {mode}. Usa uno de {', '.join(MODES)}")

    height = display["height"] if display else None
    cap, cap_reason = texture_cap(vram_gb, height)
    warnings: list[str] = []
    decisions: list[str] = []

    # ---- niveles de calidad por grupo
    if mode == "ultra":
        levels = {k: (3, "ULTRA: máxima calidad") for k in SG_GROUPS}
        if cap < 3:
            warnings.append(
                f"Texturas en Épico con {cap_reason} puede saturar la VRAM y causar "
                "tirones; BALANCED las deja en un nivel seguro."
            )
    elif mode == "max_fps":
        levels = {k: (1, "MAX FPS: mínimo coste de GPU") for k in SG_GROUPS}
        levels["sg.TextureQuality"] = (cap, f"Las texturas cuestan VRAM, no FPS ({cap_reason})")
        levels["sg.AntiAliasingQuality"] = (2, "Antialiasing en Alto: coste bajo, evita dientes de sierra")
    else:  # balanced y auto parten de la misma base
        levels = {k: (2, "Equilibrio entre calidad y fluidez") for k in SG_GROUPS}
        levels["sg.TextureQuality"] = (cap, f"Límite seguro de texturas: {cap_reason}")

    if mode == "auto":
        # Auditoría de la Beta (26-11-2026): AUTO AI parte de lo que el juego YA tiene y solo cambia algo con un
        # motivo (texturas por encima de lo que cabe en la VRAM, o FPS medidos). Antes imponía una base fija
        # aunque no hubiera mediciones. Solo cuando el juego no dice su valor se usa la base como referencia.
        known = {k: scalability.get(k) for k in SG_GROUPS if isinstance(scalability.get(k), int)}
        for key, current in known.items():
            levels[key] = (current, "Se deja como está: no hay un motivo medido para cambiarlo")
        if known.get("sg.TextureQuality") is not None and known["sg.TextureQuality"] > cap:
            levels["sg.TextureQuality"] = (cap, f"Límite seguro de texturas: {cap_reason}")
        decisions.append(f"Parte de los ajustes actuales del juego; texturas limitadas por VRAM ({cap_reason})."
                         if known else f"Base equilibrada; texturas limitadas por VRAM ({cap_reason}).")
        unknown_heavy = [k for k in HEAVY_GROUPS if k not in known]
        if vram_gb and vram_gb >= 10 and height and height <= 1440 and unknown_heavy:
            for key in unknown_heavy:
                levels[key] = (3, f"{vram_gb:.0f} GB de VRAM a {height}p dejan margen para Épico")
            decisions.append("La resolución es moderada para esta GPU: sombras, iluminación y reflejos suben a Épico.")
        samples = (history or {}).get("samples", 0)
        if samples >= 12:
            vram_used = (history.get("vram_used_bytes") or {}).get("max")
            vram_total = history.get("vram_total_bytes")
            gpu_avg = (history.get("gpu_usage_percent") or {}).get("avg")
            fps = history.get("fps") or {}
            fps_avg = fps.get("avg") if fps.get("samples", 0) >= 12 else None
            adjusted = False

            # Texturas: las decide la VRAM medida.
            if vram_used and vram_total and vram_used / vram_total >= 0.92:
                level = max(1, levels["sg.TextureQuality"][0] - 1)
                pct = round(vram_used / vram_total * 100)
                levels["sg.TextureQuality"] = (level, f"El historial muestra la VRAM al {pct} %: se baja un nivel")
                decisions.append(f"Medido: pico de VRAM del {pct} % en {samples} muestras; se reducen las texturas.")
                adjusted = True

            # Sombras, iluminación y reflejos: los deciden los FPS medidos o,
            # si no hay FPS, el uso de GPU.
            def shift(delta: int, reason: str) -> None:
                for key in HEAVY_GROUPS:
                    levels[key] = (max(1, min(3, levels[key][0] + delta)), reason)

            refresh = display["refresh_hz"] if display else None
            if fps_avg is not None:
                if fps_avg < MIN_SMOOTH_FPS:
                    shift(-1, f"FPS medidos: {fps_avg} de media, por debajo de {MIN_SMOOTH_FPS}")
                    decisions.append(f"Medido: {fps_avg} FPS de media; se bajan sombras, iluminación y reflejos.")
                    adjusted = True
                elif refresh and fps_avg >= 0.95 * refresh and gpu_avg is not None and gpu_avg < 85:
                    shift(+1, f"FPS medidos: {fps_avg}, al límite de {refresh} Hz con la GPU al {gpu_avg} %")
                    decisions.append(f"Medido: {fps_avg} FPS con margen de GPU; se sube la calidad.")
                    adjusted = True
            elif gpu_avg is not None and gpu_avg < 70:
                shift(+1, f"El historial muestra la GPU al {gpu_avg} % de media: hay margen")
                decisions.append(f"Medido: GPU al {gpu_avg} % de media en {samples} muestras; se sube la calidad.")
                adjusted = True
            if not adjusted:
                decisions.append(f"Medido en {samples} muestras: sin motivo para cambiar la base.")
            if fps_avg is None:
                decisions.append("El historial no incluye FPS: el reajuste usa solo uso de GPU y VRAM.")
        else:
            decisions.append(
                "Aún no hay historial medido de este juego; tras una sesión de juego, "
                "AUTO AI lo usará para reajustar."
            )

    changes: list[Change] = []
    for key, label in SG_GROUPS.items():
        target, reason = levels[key]
        current = scalability.get(key)
        if current != target:
            changes.append(Change(
                "scalability", key, label,
                None if current is None else _fmt_level(current) if current in LEVEL_NAMES else str(current),
                _fmt_level(target), reason,
            ))

    # ---- pantalla: resolución, V-Sync y límite de FPS
    def want(key: str, label: str, target: str, reason: str, same=None) -> None:
        current = settings.get(key)
        equal = same(current) if same else current == target
        if not equal:
            changes.append(Change("settings", key, label, current, target, reason))

    if display:
        res_reason = f"Resolución actual de {display['name']}"
        for axis, value in (("X", display["width"]), ("Y", display["height"])):
            want(f"ResolutionSize{axis}", f"Resolución ({axis})", str(value), res_reason)
            # Unreal descarta la resolución si no coincide con la última confirmada.
            want(f"LastUserConfirmedResolutionSize{axis}", f"Resolución confirmada ({axis})",
                 str(value), res_reason)
    else:
        warnings.append("No se pudo leer la pantalla: no se cambian resolución ni límite de FPS.")

    vsync = mode != "max_fps"
    want("bUseVSync", "V-Sync", str(vsync),
         "Sin tearing; no se puede confirmar que la pantalla tenga VRR activo" if vsync
         else "MAX FPS: menor latencia de entrada (puede aparecer tearing)")

    if not fps_limit_enabled:
        limit = None                    # objetivo apagado: se queda el límite que tenga el juego
    elif mode == "max_fps":
        limit, limit_reason = 0.0, "MAX FPS: sin límite de fotogramas"
    elif display:
        hz = float(display["refresh_hz"])
        if fps_target:
            limit = float(fps_target)
            limit_reason = f"Tu objetivo de FPS para este juego: {limit:.0f}"
        else:
            limit = hz
            limit_reason = f"Límite igual a los {display['refresh_hz']} Hz de la pantalla (no pusiste un objetivo)"
        if vsync and limit > hz:
            # Con V-Sync la pantalla manda: pedir más solo dejaría un objetivo imposible.
            warnings.append(
                f"Con V-Sync el juego no pasa de {hz:.0f} Hz: el límite de FPS se deja en {hz:.0f}, "
                f"no en tu objetivo de {limit:.0f}."
            )
            limit_reason = (f"Tu objetivo es {limit:.0f} FPS, pero con V-Sync el juego no pasa de los "
                            f"{hz:.0f} Hz de la pantalla")
            limit = hz
    else:
        limit = None
    if limit is not None:
        def same_limit(current: str | None) -> bool:
            try:
                return current is not None and abs(float(current) - limit) < 0.01
            except ValueError:
                return False

        want("FrameRateLimit", "Límite de FPS", f"{limit:.6f}", limit_reason, same_limit)

    return {
        "mode": mode,
        "mode_name": MODES[mode],
        "changes": [c.to_dict() for c in changes],
        "decisions": decisions,
        "warnings": warnings,
        "not_configurable": NOT_CONFIGURABLE,
    }
