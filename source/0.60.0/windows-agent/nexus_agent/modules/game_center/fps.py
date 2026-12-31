"""Compatibilidad: el medidor de FPS vive en nexus_service.fps (lo usan tanto el
servicio con privilegios como, de reserva, el propio agente)."""

from nexus_service.fps import (  # noqa: F401
    NOT_INSTALLED,
    PERMISSION_HELP,
    SESSION_NAME,
    FpsMeter,
    decoded_lines,
    frame_stats,
)
