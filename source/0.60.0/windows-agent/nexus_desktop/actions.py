"""Lo que pide un botón de un aviso de Windows (nexus-ai://…) cuando NEXUS ya está abierta.

Windows abre otra copia de nexus-desktop.exe con la dirección; esa copia la deja aquí, avisa a la
ventana abierta y se cierra. La ventana la recoge (una sola vez) y la hace.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from nexus_agent.core.config import Settings
from nexus_desktop import toasts

MAX_AGE = 120          # segundos: un botón pulsado hace más no se ejecuta ya


def _file() -> Path:
    return Settings.from_env().data_dir / "desktop-action.json"


def from_argv(argv) -> str | None:
    return next((a for a in (toasts.parse_action(arg) for arg in argv) if a), None)


def leave(action: str) -> None:
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"action": action, "at": time.time()}), encoding="utf-8")


def take() -> str | None:
    path = _file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or time.time() - float(data.get("at") or 0) > MAX_AGE:
        return None
    return toasts.parse_action("nexus-ai://" + str(data.get("action") or ""))
