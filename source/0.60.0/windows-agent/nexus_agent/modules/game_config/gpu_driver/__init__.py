"""Método «controlador de la gráfica», común a NVIDIA, AMD e Intel (0.40).

- `nvidia.py`: perfiles por juego con NVAPI (el de siempre, sin cambios de comportamiento).
- `intel.py`: ajustes por juego con IGCL (`ControlLib.dll`, que viene con el controlador de Intel).
- `amd.py`: ajustes de toda la gráfica con ADLX, a través de la pieza aparte `nexus-amd.exe`;
  como no son por juego, NEXUS los pone al abrir el juego y los quita al cerrarlo.

El contrato está en `base.py`.
"""

from __future__ import annotations

from .base import (AMD, GAME, INTEL, NO_CARD, NVIDIA, SESSION, DriverError, GpuDriver, choose, has_vendor,
                   main_card, real_adapters)

__all__ = ["AMD", "GAME", "INTEL", "NO_CARD", "NVIDIA", "SESSION", "DriverError", "GpuDriver", "choose",
           "has_vendor", "main_card", "real_drivers", "real_adapters", "method_name"]


def method_name(vendor: str | None) -> str:
    """«Controlador NVIDIA», «Controlador AMD» o «Controlador Intel» (el nombre del método en las tablas)."""
    return f"Controlador {vendor}" if vendor else "Controlador de la gráfica"


def real_drivers(data_dir=None, adapters=real_adapters) -> dict:
    """Los controladores de AMD e Intel de verdad (el de NVIDIA lo lleva aparte el servicio)."""
    from .amd import AmdDriver
    from .intel import IntelDriver

    return {AMD: AmdDriver(data_dir, adapters=adapters), INTEL: IntelDriver()}
