"""NEXUS Security Core"""

from __future__ import annotations

import base64
import io
import json
import socket

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from nexus_agent.core.audit import AuditLog
from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleHealth, ModuleState, NexusModule

from nexus_agent.core import local, readonly

from . import network
from .devices import SCOPES, DeviceStore, PairingError, PairingManager
from .keys import TlsIdentity, ensure_tls_identity, has_tls_identity


class PairingStart(BaseModel):
    scopes: list[str] | None = None


class PairingComplete(BaseModel):
    code: str
    device_name: str


class ScopesUpdate(BaseModel):
    scopes: list[str]


def qr_svg(payload: str) -> str:
    import segno

    out = io.BytesIO()
    segno.make(payload, error="m").save(out, kind="svg", scale=6, border=2)
    return out.getvalue().decode()


class SecurityCoreModule(NexusModule):
    id = "security_core"
    name = "NEXUS Security Core"
    stage = 5
    description = (
        "Emparejamiento por QR, autenticación de dispositivos, permisos por función "
        "y cifrado TLS."
    )

    def __init__(self, settings: Settings | None = None, store: DeviceStore | None = None,
                 audit: AuditLog | None = None, identity_factory=ensure_tls_identity) -> None:
        self._settings = settings
        self._store = store
        self._audit = audit
        self._identity_factory = identity_factory
        self._pairing: PairingManager | None = None
        self.remote_enabled = False  # lo activa `serve --remote`
        self.allowed_hosts: frozenset[str] = frozenset()   # direcciones de red que valen como Host (`serve --remote`)
        self._local_token: str | None = None

    @property
    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = Settings.from_env()
        return self._settings

    @property
    def store(self) -> DeviceStore:
        if self._store is None:
            self._store = DeviceStore(self.settings.data_dir / "security" / "devices.json")
        return self._store

    @property
    def audit(self) -> AuditLog:
        if self._audit is None:
            self._audit = AuditLog(self.settings.audit_log_path)
        return self._audit

    @property
    def pairing(self) -> PairingManager:
        if self._pairing is None:
            self._pairing = PairingManager(self.store)
        return self._pairing

    @property
    def local_token(self) -> str:
        """Token que debe traer quien cambie algo desde este PC. Está en un archivo que solo lee el usuario."""
        if self._local_token is None:
            try:
                self._local_token = local.ensure(self.settings.data_dir)
            except OSError as exc:
                # Sin poder guardarlo nadie podrá leerlo: los cambios desde este PC quedan cerrados, no abiertos.
                import secrets

                self._local_token = secrets.token_urlsafe(32)
                self.audit.record("security_core", "local_token.unwritable", reason=str(exc)[:200])
        return self._local_token

    def identity(self) -> TlsIdentity:
        return self._identity_factory(self.settings.data_dir / "security")

    def fingerprint(self) -> str | None:
        """Huella del certificado. En una lectura (GET) no se crea nada: si el certificado aún no existe (lo crea
        el agente al arrancar), no hay huella que dar."""
        if (readonly.active() and self._identity_factory is ensure_tls_identity
                and not has_tls_identity(self.settings.data_dir / "security")):
            return None
        return self.identity().fingerprint

    def pairing_payload(self, code: str) -> str:
        """Contenido del QR: dónde está el agente, cómo reconocerlo y el código."""
        data = {
            "v": 1,
            "name": socket.gethostname(),
            "hosts": [a["address"] for a in network.local_addresses()],
            "port": self.settings.port,
            "fp": self.identity().fingerprint,
            "code": code,
        }
        encoded = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode())
        return "nexus://pair?d=" + encoded.decode().rstrip("=")

    def probe(self) -> ModuleHealth:
        devices = len(self.store.list())
        mode = "acceso remoto activo (TLS)" if self.remote_enabled else "solo local"
        return ModuleHealth(ModuleState.READY, f"{devices} dispositivo(s) emparejado(s); {mode}")

    def router(self) -> APIRouter:
        r = APIRouter()

        @r.post("/pairing/start")
        def pairing_start(body: PairingStart) -> dict:
            try:
                started = self.pairing.start(body.scopes)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            payload = self.pairing_payload(started["code"])
            self.audit.record("security_core", "pairing.start", scopes=started["scopes"])
            return {**started, "qr_payload": payload, "qr_svg": qr_svg(payload),
                    "remote_enabled": self.remote_enabled}

        @r.post("/pairing/complete")
        def pairing_complete(body: PairingComplete, request: Request) -> dict:
            remote = request.client.host if request.client else None
            try:
                device, token = self.pairing.complete(body.code, body.device_name)
            except PairingError as exc:
                self.audit.record("security_core", "pairing.complete", outcome="rechazado",
                                  remote=remote, reason=str(exc))
                raise HTTPException(403, str(exc))
            self.audit.record("security_core", "pairing.complete", device=device["id"],
                              name=device["name"], remote=remote, scopes=device["scopes"])
            return {"device": device, "token": token, "agent": socket.gethostname()}

        @r.get("/whoami")
        def whoami(request: Request) -> dict:
            return getattr(request.state, "principal", None) or {"id": "sin-autenticacion"}

        @r.get("/status")
        def status() -> dict:
            return {
                "remote_enabled": self.remote_enabled,
                "port": self.settings.port,
                "addresses": network.local_addresses(),
                "tailscale": network.tailscale_status(),
                "wake_on_lan": network.wake_on_lan_status(),
                "tls_fingerprint_sha256": self.fingerprint(),
            }

        @r.get("/scopes")
        def scopes() -> dict:
            return SCOPES

        @r.get("/devices")
        def devices() -> list[dict]:
            return self.store.list()

        @r.delete("/devices/{device_id}")
        def revoke(device_id: str) -> dict:
            if not self.store.revoke(device_id):
                raise HTTPException(404, "Dispositivo desconocido")
            self.audit.record("security_core", "device.revoke", device=device_id)
            return {"revoked": device_id}

        @r.put("/devices/{device_id}/scopes")
        def set_scopes(device_id: str, body: ScopesUpdate) -> dict:
            try:
                device = self.store.set_scopes(device_id, body.scopes)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            if device is None:
                raise HTTPException(404, "Dispositivo desconocido")
            self.audit.record("security_core", "device.scopes", device=device_id,
                              scopes=device["scopes"])
            return device

        @r.get("/audit")
        def audit(limit: int = Query(100, ge=1, le=5000)) -> list[dict]:
            return self.audit.read(limit)

        return r


MODULE = SecurityCoreModule()
