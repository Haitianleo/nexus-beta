"""Perfiles de pantalla, calculados solo a partir de los modos que Windows enumera.

Un perfil cuyo requisito no se cumple (sin 4K, sin HDR...) se marca como no
disponible con el motivo; nunca se inventa un modo.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .backend import Mode

UHD = (3840, 2160)

TV_TIPS = [
    "Conecta el PC al puerto HDMI de la TV marcado para 4K a 120/144 Hz (HDMI 2.1).",
    "Usa un cable HDMI certificado Ultra High Speed (48 Gbps).",
    "Activa el Modo Juego de la TV para reducir la latencia.",
]


@dataclass
class Profile:
    id: str
    name: str
    description: str
    available: bool = False
    reason: str = ""
    mode: Mode | None = None
    hdr: bool | None = None  # None = no tocar el HDR
    tv_tips: list[str] = field(default_factory=lambda: list(TV_TIPS))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "available": self.available,
            "reason": self.reason,
            "mode": (
                {"width": self.mode.width, "height": self.mode.height,
                 "refresh_hz": self.mode.refresh_hz, "label": self.mode.label()}
                if self.mode else None
            ),
            "hdr": self.hdr,
            "tv_tips": self.tv_tips,
        }


def _area(mode: Mode) -> int:
    return mode.width * mode.height


def best_at(modes: list[Mode], resolution: tuple[int, int]) -> Mode | None:
    """Mayor frecuencia disponible a una resolución concreta."""
    matching = [m for m in modes if (m.width, m.height) == resolution]
    return max(matching, key=lambda m: m.refresh_hz, default=None)


def native(modes: list[Mode]) -> Mode | None:
    """Resolución del panel a su mayor frecuencia.

    Las TV 4K suelen anunciar además 4096x2160 (DCI) a baja frecuencia, que no es
    la resolución del panel: si hay 3840x2160 se prefiere; si no, la mayor.
    """
    if mode := best_at(modes, UHD):
        return mode
    return max(modes, key=lambda m: (_area(m), m.refresh_hz), default=None)


def reduced_fast(modes: list[Mode]) -> Mode | None:
    """Mayor resolución por debajo de la nativa (1440p, luego 1080p) que iguala o
    supera su frecuencia. Si no existe, la nativa."""
    top = native(modes)
    if top is None:
        return None
    for resolution in ((2560, 1440), (1920, 1080)):
        mode = best_at(modes, resolution)
        if mode and _area(mode) < _area(top) and mode.refresh_hz >= top.refresh_hz:
            return mode
    return top


def fastest(modes: list[Mode], max_height: int | None = None) -> Mode | None:
    """Mayor frecuencia (desde 1080p) y, dentro de ella, mayor resolución."""
    usable = [
        m for m in modes
        if m.height >= 1080 and (max_height is None or m.height <= max_height)
    ]
    return max(usable, key=lambda m: (m.refresh_hz, _area(m)), default=None)


def build_profiles(modes: list[Mode], hdr_supported: bool | None) -> list[Profile]:
    quality = Profile(
        "quality_4k", "TCL 4K Quality",
        "4K UHD a la mayor frecuencia que la conexión permite a esa resolución.",
    )
    if mode := best_at(modes, UHD):
        quality.available, quality.mode = True, mode
    else:
        quality.reason = "Esta pantalla no ofrece 3840x2160 en la conexión actual"

    high = Profile(
        "high_refresh", "TCL High Refresh",
        "Resolución reducida (1440p o 1080p) a alta frecuencia: FPS altos más "
        "alcanzables para la GPU que en 4K.",
    )
    if mode := reduced_fast(modes):
        high.available, high.mode = True, mode
    else:
        high.reason = "Sin modos disponibles"

    hdr = Profile(
        "hdr_gaming", "TCL HDR Gaming",
        "Resolución nativa a su mayor frecuencia con HDR de Windows activado.",
    )
    hdr.tv_tips = TV_TIPS + [
        "Calibra el HDR con la app 'Windows HDR Calibration' y usa el modo HDR de juego de la TV.",
    ]
    if hdr_supported is not True:
        hdr.reason = (
            "Windows indica que esta pantalla no admite HDR"
            if hdr_supported is False else "Windows no informa del estado HDR"
        )
    elif mode := native(modes):
        hdr.available, hdr.mode, hdr.hdr = True, mode, True
    else:
        hdr.reason = "Sin modos disponibles"

    comp = Profile(
        "competitive", "TCL Competitive Gaming",
        "La frecuencia más alta que ofrece la pantalla (1080p-1440p) y HDR "
        "desactivado: prioridad a FPS y latencia.",
    )
    if mode := fastest(modes, max_height=1440):
        comp.available, comp.mode = True, mode
        comp.hdr = False if hdr_supported else None
    else:
        comp.reason = "No hay modos entre 1080p y 1440p"

    return [quality, high, hdr, comp]
