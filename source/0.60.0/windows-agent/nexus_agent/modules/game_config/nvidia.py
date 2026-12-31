"""Controlador NVIDIA: el código está ahora en `gpu_driver/nvidia.py` (0.40, método común a los tres
fabricantes). Este módulo lo reexporta tal cual para no romper importaciones ni pruebas.
"""

from .gpu_driver.nvidia import *  # noqa: F401,F403
from .gpu_driver.nvidia import (  # noqa: F401  (nombres que no exporta el asterisco)
    _IDS,
    _Binary,
    _Value,
    _text,
    _version,
)
