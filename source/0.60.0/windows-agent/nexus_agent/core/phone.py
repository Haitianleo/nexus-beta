"""Funciones del teléfono apagadas (la Beta, que arranca con «serve --no-phone»).

En la Beta el agente solo escucha en este PC y no arranca la transmisión ni el acceso
remoto, aunque se hubieran encendido en una versión anterior. La app del teléfono llegará
en una versión próxima; hasta entonces la interfaz enseña «Próximamente».
"""

from __future__ import annotations

import os

ENV = "NEXUS_NO_PHONE"
OFF_TEXT = "Las funciones del teléfono llegarán en una próxima versión de NEXUS."


def off() -> bool:
    return os.environ.get(ENV) == "1"
