"""Lecturas que solo leen.

Mientras se atiende una petición GET (o HEAD), nada de NEXUS escribe: ni en los archivos de un juego, ni en el
controlador o en Windows, ni en la carpeta de datos. Lo que antes se resolvía «de paso» al consultar (medir lo
pendiente tras una partida, avanzar la guía, guardar un análisis) lo hace el bucle del agente al cerrarse el juego,
o una ruta que cambia algo y pide credenciales.

`api.app` abre el modo lectura alrededor de cada GET. Va en una variable de contexto, que acompaña a la petición
hasta el hilo donde se ejecuta. El código que guarda algo pregunta con `active()` y, si está en una lectura, no lo
hace; `blocked(qué)` además lo apunta, para que las pruebas vean cualquier intento de escribir que no debería existir.
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager

_READING: contextvars.ContextVar[bool] = contextvars.ContextVar("nexus_reading", default=False)
ATTEMPTS: list[str] = []          # escrituras intentadas dentro de una lectura (deberían ser cero)
SAFE_METHODS = frozenset({"GET", "HEAD"})


def active() -> bool:
    return _READING.get()


def blocked(what: str) -> bool:
    """True dentro de una lectura: quien llama no debe escribir. Queda apuntado como intento."""
    if not _READING.get():
        return False
    if len(ATTEMPTS) < 200:
        ATTEMPTS.append(what)
    return True


@contextmanager
def reading():
    token = _READING.set(True)
    try:
        yield
    finally:
        _READING.reset(token)
