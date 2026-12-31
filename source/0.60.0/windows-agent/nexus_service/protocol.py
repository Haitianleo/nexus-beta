"""Protocolo entre el agente y NEXUS Service.

Transporte: tubería con nombre local (no accesible por red). Una petición por
conexión: una línea JSON `{"op": ..., "args": {...}}` y una línea JSON de
respuesta `{"ok": true, "result": ...}` o `{"ok": false, "error": ..., "detail": ...}`.
"""

from __future__ import annotations

import json

PIPE_NAME = r"\\.\pipe\nexus-service"
MAX_MESSAGE_BYTES = 64 * 1024

# Lista cerrada de operaciones. Todo lo que no esté aquí se rechaza.
OPERATIONS = (
    "service.info",
    "sensors.read",
    "fps.measure",
    "fps.stop",
    "fps.status",
    "cooling.status",
    "cooling.configure",
)

MAX_PIDS = 16


class ProtocolError(ValueError):
    pass


def encode(message: dict) -> bytes:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def decode_request(raw: bytes) -> tuple[str, dict]:
    """Valida forma y tipos de una petición. Lanza ProtocolError si no es válida."""
    try:
        message = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ProtocolError("La petición no es JSON válido")
    if not isinstance(message, dict) or not isinstance(message.get("op"), str):
        raise ProtocolError("Falta el campo 'op'")
    args = message.get("args", {})
    if not isinstance(args, dict):
        raise ProtocolError("'args' debe ser un objeto")
    return message["op"], args


def pid_list(args: dict, key: str) -> list[int]:
    """Lista de PID acotada y de enteros positivos: nunca texto ni rutas."""
    value = args.get(key, [])
    if (not isinstance(value, list) or len(value) > MAX_PIDS
            or not all(isinstance(p, int) and not isinstance(p, bool) and 0 < p < 2**31
                       for p in value)):
        raise ProtocolError(f"'{key}' debe ser una lista de hasta {MAX_PIDS} PID")
    return value
