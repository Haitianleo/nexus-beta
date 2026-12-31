"""Configuración del agente (variables de entorno NEXUS_*)."""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PORT = 47800


def _default_data_dir() -> Path:
    # En la carpeta del usuario y no en %LOCALAPPDATA%: Windows redirige AppData
    # cuando el proceso nace de una aplicación empaquetada, y el agente acabaría
    # con datos distintos según desde dónde se arrancara.
    return Path.home() / ".nexus-ai"


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    data_dir: Path = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.data_dir is None:
            object.__setattr__(self, "data_dir", _default_data_dir())
        # Hasta que SECURITY CORE (ETAPA 5) aporte autenticación y cifrado,
        # el agente solo puede escuchar en loopback. No hay forma de saltarse esto.
        if not is_loopback(self.host):
            raise ValueError(
                f"Host '{self.host}' rechazado: sin SECURITY CORE el agente solo "
                "escucha en 127.0.0.1"
            )
        if not 1024 <= self.port <= 65535:
            raise ValueError(f"Puerto fuera de rango: {self.port}")

    @property
    def audit_log_path(self) -> Path:
        return self.data_dir / "logs" / "audit.jsonl"

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = os.environ.get("NEXUS_DATA_DIR")
        return cls(
            host=os.environ.get("NEXUS_HOST", "127.0.0.1"),
            port=int(os.environ.get("NEXUS_PORT", DEFAULT_PORT)),
            data_dir=Path(data_dir) if data_dir else None,
        )
