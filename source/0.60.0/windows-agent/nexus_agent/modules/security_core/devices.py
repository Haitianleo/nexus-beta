"""Dispositivos emparejados y emparejamiento por código de un solo uso.

El token de cada dispositivo se entrega una única vez, al emparejar; en disco
solo se guarda su hash SHA-256, así que el archivo no sirve para suplantarlo.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

# Permisos por función.
SCOPES = {
    "monitor": "Consultar estado, métricas, juegos y perfiles (solo lectura)",
    "games": "Iniciar juegos",
    "graphics": "Aplicar y restaurar perfiles gráficos",
    "display": "Cambiar y restaurar el modo de pantalla",
    "apps": "Abrir aplicaciones de la lista blanca",
    "streaming": "Ver la pantalla del PC y controlarlo a distancia (transmisión)",
    "power": "Apagar, reiniciar o suspender el PC",
    "admin": "Gestionar dispositivos, emparejamiento y registro",
}
DEFAULT_SCOPES = ["monitor", "games", "graphics", "display"]


class PairingError(Exception):
    pass


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def validate_scopes(scopes: list[str]) -> list[str]:
    unknown = sorted(set(scopes) - set(SCOPES))
    if unknown:
        raise ValueError(f"Permisos desconocidos: {', '.join(unknown)}")
    return sorted(set(scopes))


class DeviceStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self) -> list[dict]:
        if not self.path.is_file():
            return []
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, devices: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(devices, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def public(device: dict) -> dict:
        return {k: v for k, v in device.items() if k != "token_sha256"}

    def list(self) -> list[dict]:
        return [self.public(d) for d in self._load()]

    def add(self, name: str, scopes: list[str]) -> tuple[dict, str]:
        token = secrets.token_urlsafe(32)
        device = {
            "id": secrets.token_hex(8),
            "name": name.strip()[:64] or "Dispositivo",
            "scopes": validate_scopes(scopes),
            "paired_at": datetime.now(timezone.utc).isoformat(),
            "token_sha256": _hash(token),
        }
        with self._lock:
            devices = self._load()
            devices.append(device)
            self._save(devices)
        return self.public(device), token

    def authenticate(self, token: str) -> dict | None:
        digest = _hash(token)
        for device in self._load():
            if secrets.compare_digest(device["token_sha256"], digest):
                return self.public(device)
        return None

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            devices = self._load()
            kept = [d for d in devices if d["id"] != device_id]
            if len(kept) == len(devices):
                return False
            self._save(kept)
            return True

    def set_scopes(self, device_id: str, scopes: list[str]) -> dict | None:
        scopes = validate_scopes(scopes)
        with self._lock:
            devices = self._load()
            for device in devices:
                if device["id"] == device_id:
                    device["scopes"] = scopes
                    self._save(devices)
                    return self.public(device)
        return None


class PairingManager:
    """Un único código vigente: caduca, es de un solo uso y se anula tras varios fallos."""

    MAX_FAILURES = 5

    def __init__(self, store: DeviceStore, ttl_seconds: float = 300, clock=time.monotonic) -> None:
        self.store = store
        self.ttl = ttl_seconds
        self._clock = clock
        self._pending: dict | None = None
        self._lock = threading.Lock()

    def start(self, scopes: list[str] | None = None) -> dict:
        scopes = validate_scopes(scopes if scopes is not None else DEFAULT_SCOPES)
        code = secrets.token_urlsafe(18)
        with self._lock:
            self._pending = {"code": code, "scopes": scopes,
                             "expires": self._clock() + self.ttl, "failures": 0}
        return {"code": code, "scopes": scopes, "expires_in_seconds": self.ttl}

    def complete(self, code: str, device_name: str) -> tuple[dict, str]:
        with self._lock:
            pending = self._pending
            if pending is None:
                raise PairingError("No hay ningún emparejamiento en curso")
            if self._clock() > pending["expires"]:
                self._pending = None
                raise PairingError("El código de emparejamiento ha caducado")
            if not secrets.compare_digest(pending["code"], code):
                pending["failures"] += 1
                if pending["failures"] >= self.MAX_FAILURES:
                    self._pending = None
                raise PairingError("Código de emparejamiento incorrecto")
            self._pending = None  # un solo uso
        return self.store.add(device_name, pending["scopes"])
