"""Cliente de NEXUS Service para el agente (solo biblioteca estándar)."""

from __future__ import annotations

import errno
import json
import time

from .protocol import MAX_MESSAGE_BYTES, PIPE_NAME, encode

ERROR_PIPE_BUSY = 231


class ServiceUnavailable(Exception):
    """El servicio no está instalado, no está en marcha o no responde."""


class ServiceError(Exception):
    """El servicio respondió con un error (operación rechazada o fallida)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


class ServiceClient:
    def __init__(self, pipe_name: str = PIPE_NAME, busy_retry_seconds: float = 2.0) -> None:
        self.pipe_name = pipe_name
        self._busy_retry = busy_retry_seconds

    def _open(self):
        deadline = time.monotonic() + self._busy_retry
        while True:
            try:
                return open(self.pipe_name, "r+b", buffering=0)
            except FileNotFoundError:
                raise ServiceUnavailable("NEXUS Service no está en marcha")
            except PermissionError:
                raise ServiceUnavailable("Este usuario no tiene acceso a NEXUS Service")
            except OSError as exc:
                # todas las instancias de la tubería ocupadas: reintento breve. open() no da el código de
                # Windows (ERROR_PIPE_BUSY) sino errno EINVAL: con varias llamadas a la vez se veía así.
                busy = getattr(exc, "winerror", None) == ERROR_PIPE_BUSY or exc.errno == errno.EINVAL
                if busy and time.monotonic() < deadline:
                    time.sleep(0.05)
                    continue
                raise ServiceUnavailable(f"No se pudo conectar con NEXUS Service: {exc}")

    def call(self, op: str, **args):
        try:
            with self._open() as pipe:
                pipe.write(encode({"op": op, "args": args}))
                data = b""
                while not data.endswith(b"\n") and len(data) < MAX_MESSAGE_BYTES:
                    chunk = pipe.read(65536)
                    if not chunk:
                        break
                    data += chunk
        except ServiceUnavailable:
            raise
        except OSError as exc:
            raise ServiceUnavailable(f"NEXUS Service cortó la conexión: {exc}")
        try:
            reply = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ServiceUnavailable("Respuesta de NEXUS Service no reconocida")
        if not reply.get("ok"):
            raise ServiceError(reply.get("error", "error"), reply.get("detail", ""))
        return reply.get("result")

    def available(self) -> bool:
        try:
            self.call("service.info")
            return True
        except (ServiceUnavailable, ServiceError):
            return False
