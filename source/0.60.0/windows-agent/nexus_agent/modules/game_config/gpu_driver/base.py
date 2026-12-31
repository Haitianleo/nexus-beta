"""Contrato común del método «controlador de la gráfica» (NVIDIA, AMD e Intel).

Cada fabricante ofrece su propia API pública y NEXUS las usa todas igual:

- `vendor`: "NVIDIA", "AMD" o "Intel".
- `scope`: `"game"` si el controlador guarda los ajustes por juego (NVIDIA, Intel) o `"session"` si
  solo los tiene para toda la gráfica (AMD): entonces NEXUS los pone al abrir el juego y los quita
  al cerrarlo («modo partida»).
- `read(executables)`: lo que el controlador tiene ahora, sin escribir nada.
- `snapshot(executables, key)`: cómo está UN ajuste, con lo necesario para dejarlo igual. Se guarda
  en disco antes de cambiar nada.
- `write(executables, key, value)`: cambia UN ajuste y lo relee: `{before, after, confirmed}`.
- `restore(executables, key, before)`: lo deja como estaba: `{after, restored}`.
- `allowed(key, value)`: lista cerrada de ajustes y valores.
- `begin(executables)` / `end(executables, state)`: lo que es común a todo el juego o a toda la
  partida y también hay que dejar como estaba (Intel: si el juego usa ajustes propios o los
  generales; AMD: cómo estaba la gráfica entera antes de la partida).
- `info()`: si la biblioteca del fabricante cargó, su versión o su error (para el diagnóstico).

Nada de esto toca el juego: lo aplica el controlador. Lo que un controlador no admite se dice con
`available: False` o `supported: False` y su motivo; nunca se inventa un valor.
"""

from __future__ import annotations

NVIDIA, AMD, INTEL = "NVIDIA", "AMD", "Intel"
GAME, SESSION = "game", "session"
# Identificadores PCI de fabricante (los mismos que usa pc_control.gpu_windows).
VENDOR_IDS = {0x10DE: NVIDIA, 0x1002: AMD, 0x1022: AMD, 0x8086: INTEL}
NO_CARD = "Windows no informa de ninguna tarjeta gráfica"


class DriverError(RuntimeError):
    """El controlador no pudo leer o cambiar un ajuste; el texto es para enseñarlo."""


class GpuDriver:
    """Base de los controladores de AMD e Intel (el de NVIDIA cumple el mismo contrato)."""

    vendor = ""
    scope = GAME
    #: ajuste -> {"label", "category"}: lo que este controlador puede llegar a cambiar
    settings: dict[str, dict] = {}

    def info(self) -> dict:
        raise NotImplementedError

    def read(self, executables: list[str]) -> dict:
        raise NotImplementedError

    def allowed(self, key: str, value) -> bool:
        raise NotImplementedError

    def snapshot(self, executables: list[str], key: str) -> dict:
        raise NotImplementedError

    def write(self, executables: list[str], key: str, value) -> dict:
        raise NotImplementedError

    def restore(self, executables: list[str], key: str, before: dict) -> dict:
        raise NotImplementedError

    def begin(self, executables: list[str]) -> dict | None:
        """Estado común (del juego o de la partida) que hay que recordar antes del primer cambio."""
        return None

    def end(self, executables: list[str], state: dict | None) -> list[str]:
        """Devuelve ese estado común a como estaba. Lista de lo que no se pudo dejar igual."""
        return []

    @staticmethod
    def conflict(wanted: dict) -> str:
        """Motivo por el que esos ajustes no pueden ir juntos ("" si pueden)."""
        return ""

    def describe(self, key: str, value) -> str:
        """Cómo se llama ese valor para la persona («Activado», «60 FPS»…)."""
        return str(value)


def real_adapters() -> list[dict]:
    """Las tarjetas que ve Windows (DXGI). Lista vacía si no se puede preguntar."""
    try:
        from nexus_agent.modules.pc_control import gpu_windows

        return gpu_windows.adapters()
    except Exception:  # sin Windows o sin DXGI: no hay con qué elegir
        return []


def has_vendor(adapters: list[dict], vendor: str) -> bool:
    """¿Hay alguna tarjeta de ese fabricante entre las que ve Windows?"""
    return any(isinstance(a, dict) and VENDOR_IDS.get(a.get("vendor_id")) == vendor for a in adapters or [])


def main_card(adapters: list[dict]) -> dict | None:
    """La tarjeta con la que se juega en este PC: la de más memoria de vídeo propia.

    Un portátil con gráfica integrada y dedicada, o un sobremesa con la integrada del procesador y
    una tarjeta aparte, juegan con la dedicada. Los adaptadores de software ya vienen filtrados.
    """
    cards = [a for a in adapters or [] if isinstance(a, dict) and a.get("vendor_id") in VENDOR_IDS]
    return max(cards, key=lambda a: int(a.get("dedicated_bytes") or 0), default=None)


def choose(adapters: list[dict], preference: str | None = None) -> dict:
    """Qué gráfica usa el juego y por qué se ha elegido esa.

    Con la preferencia de Windows del juego en «Alto rendimiento» (2) es la de alto rendimiento; si
    no, la dedicada con más memoria. En los dos casos es la misma tarjeta: la de más memoria propia.
    """
    card = main_card(adapters)
    if card is None:
        return {"vendor": None, "gpu": None, "chosen_by": "", "reason": NO_CARD}
    return {"vendor": VENDOR_IDS[card["vendor_id"]], "gpu": card.get("name"),
            "chosen_by": "windows_high_performance" if str(preference) == "2" else "most_vram", "reason": ""}


def setting_row(key: str, spec: dict, **extra) -> dict:
    """Una fila de `read()` con la misma forma que las de NVIDIA."""
    row = {"key": key, "label": spec["label"], "category": spec["category"], "value": None, "text": "Sin dato",
           "source": None, "set_by_user": False, "supported": False, "writable": False}
    row.update(extra)
    return row
