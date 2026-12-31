"""NEXUS Game Streaming: transmisión del PC al iPhone con Sunshine, gestionado
por NEXUS. El usuario no abre ni configura Sunshine: lo enciende y lo apaga
desde NEXUS, y desde NEXUS acepta los dispositivos.

Lo que sigue siendo externo, y se dice tal cual en el estado:
  - La app NEXUS del iPhone trae su propio cliente; Moonlight es opcional.
  - El mando a través de la transmisión necesita un controlador de mando
    virtual en Windows, que NEXUS no instala.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from nexus_agent.core import phone
from nexus_agent.core.audit import AuditLog
from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleHealth, ModuleState, NexusModule

from .pairing import HTTP_PORT, HTTPS_PORT, UNIQUE_ID, PairingFailed, pair_client
from .sunshine import (
    FIREWALL_RULE, STREAM_TCP_PORTS, STREAM_UDP_PORTS, SunshineError, SunshineHost,
    find_sunshine, firewall_rule_present,
)

_PAIRING_ID = re.compile(r"^[0-9a-fA-F]{32}$")
_CLIENT_ID = re.compile(r"^[0-9A-Za-z-]{8,64}$")
MOONLIGHT_NOTE = (
    "La app NEXUS del iPhone trae su propio reproductor y se empareja sola: abre la pestaña "
    "«Jugar». Este apartado solo hace falta para otros clientes compatibles (por ejemplo "
    "Moonlight): al tocar «NEXUS» en ellos muestran un PIN que se escribe aquí."
)


class PairRequest(BaseModel):
    pin: str = Field(pattern=r"^[0-9]{4}$")
    name: str = Field("iPhone", min_length=1, max_length=40)
    pairing_id: str | None = None


class ClientRequest(BaseModel):
    uuid: str


class DiagnosticsReport(BaseModel):
    """Lo que el cliente del iPhone mide y registra durante una sesión."""

    app_version: str = Field("", max_length=20)
    phase: str = Field("", max_length=200)
    stats: dict = Field(default_factory=dict)
    video: dict = Field(default_factory=dict)
    log: list[str] = Field(default_factory=list, max_length=80)


class NewClientRequest(BaseModel):
    name: str = Field("iPhone", min_length=1, max_length=40, pattern=r"^[^<>\"\\]+$")


def gamepad_summary(status: dict | None) -> dict:
    """Resume si un mando puede llegar al juego a través de la transmisión."""
    if not isinstance(status, dict):
        return {"available": None, "driver": None,
                "detail": "Se sabrá cuando la transmisión esté activa."}
    for key, label in (("virtualhid", "Virtual HID de Sunshine"), ("vigembus", "ViGEmBus")):
        driver = status.get(key) or {}
        if driver.get("installed") and driver.get("version_compatible"):
            return {"available": True, "driver": label,
                    "detail": f"{label} {driver.get('version', '')}".strip()}
    return {
        "available": False, "driver": None,
        "detail": ("Windows no tiene un controlador de mando virtual compatible, así que el "
                   "mando (también los controles táctiles de la app) no llegará al juego. La imagen, el sonido, el "
                   "teclado y el ratón táctil sí funcionan. NEXUS no instala controladores "
                   "sin tu permiso."),
    }


class GameStreamingModule(NexusModule):
    id = "game_streaming"
    name = "NEXUS Game Streaming"
    stage = 7
    description = "Transmisión del PC al iPhone con Sunshine, gestionado por NEXUS."

    def __init__(self, settings: Settings | None = None, host: SunshineHost | None = None,
                 firewall=firewall_rule_present, addresses=None, pairer=pair_client) -> None:
        self._settings = settings
        self._host = host
        self._host_given = host is not None
        self._firewall = firewall
        self._pairer = pairer
        self._addresses = addresses
        self._firewall_cache: tuple[float, bool | None] | None = None
        self._live_cache: tuple[float, dict] | None = None
        self._lock = threading.Lock()
        self._diagnostics: list[dict] = []

    # ---- piezas
    @property
    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = Settings.from_env()
        return self._settings

    @property
    def work(self) -> Path:
        return self.settings.data_dir / "streaming"

    @property
    def host(self) -> SunshineHost | None:
        if self._host is None and not self._host_given:
            exe = find_sunshine(self.settings.data_dir)
            if exe is not None:
                self._host = SunshineHost(exe, self.work)
        return self._host

    @property
    def audit(self) -> AuditLog:
        return AuditLog(self.settings.audit_log_path)

    # ---- preferencia: ¿arrancar la transmisión junto con el agente?
    def _prefs_path(self) -> Path:
        return self.work / "nexus-streaming.json"

    def enabled(self) -> bool:
        try:
            return bool(json.loads(self._prefs_path().read_text(encoding="utf-8")).get("enabled"))
        except (OSError, ValueError):
            return False  # apagada mientras el usuario no la encienda

    def _set_enabled(self, value: bool) -> None:
        self.work.mkdir(parents=True, exist_ok=True)
        self._prefs_path().write_text(json.dumps({"enabled": value}), encoding="utf-8")

    # ---- ciclo de vida
    def probe(self) -> ModuleHealth:
        host = self.host
        if host is None:
            return ModuleHealth(ModuleState.UNAVAILABLE, "Esta instalación no incluye Sunshine")
        if host.running():
            return ModuleHealth(ModuleState.READY, "Transmisión activa")
        return ModuleHealth(ModuleState.READY, "Transmisión apagada")

    def start(self) -> None:
        if phone.off():
            return                       # Beta: la transmisión llega en una versión próxima
        if self.host is not None and self.enabled():
            try:
                self.host.start()
            except SunshineError:
                pass  # queda reflejado en el estado (last_error)

    def stop(self) -> None:
        if self._host is not None:
            self._host.stop()

    # ---- estado
    def _firewall_state(self) -> bool | None:
        now = time.monotonic()
        if self._firewall_cache is None or now - self._firewall_cache[0] > 30:
            self._firewall_cache = (now, self._firewall())
        return self._firewall_cache[1]

    def _local_addresses(self) -> list[dict]:
        if self._addresses is not None:
            return self._addresses()
        from nexus_agent.modules.security_core.network import local_addresses

        return local_addresses()

    def _live(self) -> dict:
        """Datos que solo Sunshine conoce. Se guardan un segundo para que la
        interfaz pueda consultar a menudo sin cargar a Sunshine."""
        host = self.host
        now = time.monotonic()
        with self._lock:
            if self._live_cache is not None and now - self._live_cache[0] < 1.0:
                return self._live_cache[1]
        live: dict = {"responding": False}
        try:
            api = host.api()
            live["version"] = api.request("GET", "/api/config").get("version")
            live["responding"] = True
            live["pending"] = [
                {"id": p.get("id"), "name": p.get("name") or p.get("client_name") or ""}
                for p in api.request("GET", "/api/pin").get("pairings", [])
                if isinstance(p, dict) and _PAIRING_ID.match(str(p.get("id", "")))
            ]
            live["clients"] = [
                {"uuid": c.get("uuid"), "name": c.get("name") or "Sin nombre"}
                for c in api.request("GET", "/api/clients/list").get("named_certs", [])
                if isinstance(c, dict)
            ]
            live["virtual_input"] = api.request("GET", "/api/virtual-input/status")
        except SunshineError:
            pass
        with self._lock:
            self._live_cache = (now, live)
        return live

    def status(self) -> dict:
        host = self.host
        if host is None:
            return {"installed": False, "running": False, "enabled": False,
                    "note": "Esta instalación de NEXUS no incluye Sunshine."}
        running = host.running()
        live = self._live() if running else {}
        firewall = self._firewall_state()
        result = {
            "installed": True,
            "running": running,
            "responding": bool(live.get("responding")),
            "starting": running and not live.get("responding"),
            "enabled": self.enabled(),
            "version": live.get("version"),
            "host_name": "NEXUS",
            "addresses": self._local_addresses(),
            "ports": {"tcp": list(STREAM_TCP_PORTS), "udp": list(STREAM_UDP_PORTS)},
            "firewall_rule": firewall,
            "pending_pairings": live.get("pending", []),
            "clients": live.get("clients", []),
            "gamepad": gamepad_summary(live.get("virtual_input")),
            "last_error": host.last_error or (
                "Sunshine se cerró inesperadamente." if host.exited_unexpectedly() else ""),
            "client_note": MOONLIGHT_NOTE,
            "limits": [
                "Mientras Windows muestre un aviso de permisos de administrador, la imagen "
                "se detiene: Sunshine se ejecuta sin privilegios.",
                "La transmisión funciona con la sesión de Windows iniciada.",
            ],
        }
        if firewall is False:
            result["firewall_note"] = (
                f"Falta la regla «{FIREWALL_RULE}» del firewall: el teléfono no podrá conectar. "
                "La crea el instalador de NEXUS.")
        return result

    def _forget_live(self) -> None:
        with self._lock:
            self._live_cache = None

    def _require_host(self) -> SunshineHost:
        if self.host is None:
            raise HTTPException(503, "Esta instalación de NEXUS no incluye Sunshine")
        return self.host

    # ---- API
    def router(self) -> APIRouter:
        router = APIRouter()

        @router.get("/status")
        def status() -> dict:
            return self.status()

        @router.post("/start")
        def start() -> dict:
            if phone.off():
                raise HTTPException(409, phone.OFF_TEXT)
            host = self._require_host()
            try:
                host.start()
            except SunshineError as exc:
                self.audit.record("api", "streaming.start", "error", detail=str(exc))
                raise HTTPException(500, str(exc)) from exc
            # No se espera a que esté listo: Sunshine tarda unos 25 s en probar los
            # codificadores de la gráfica. El estado indica "starting" mientras tanto.
            self._set_enabled(True)
            self._forget_live()
            self.audit.record("api", "streaming.start")
            return self.status()

        @router.post("/stop")
        def stop() -> dict:
            host = self._require_host()
            host.stop()
            self._set_enabled(False)
            self._forget_live()
            self.audit.record("api", "streaming.stop")
            return self.status()

        @router.post("/pair")
        def pair(request: PairRequest) -> dict:
            host = self._require_host()
            try:
                api = host.api()
                pairing_id = request.pairing_id
                if pairing_id is None:
                    pending = api.request("GET", "/api/pin").get("pairings", [])
                    if len(pending) != 1:
                        raise HTTPException(409, (
                            "No hay ninguna solicitud de emparejamiento pendiente. Toca el PC "
                            "«NEXUS» en Moonlight para que muestre el PIN."
                            if not pending else
                            "Hay varias solicitudes pendientes: elige el dispositivo."))
                    pairing_id = str(pending[0].get("id", ""))
                if not _PAIRING_ID.match(pairing_id):
                    raise HTTPException(422, "Solicitud de emparejamiento no válida")
                # Sunshine responde cuando el dispositivo termina el intercambio.
                reply = api.request("POST", "/api/pin", {
                    "pairing_id": pairing_id, "pin": request.pin, "name": request.name},
                    timeout=20)
            except SunshineError as exc:
                self.audit.record("api", "streaming.pair", "error", detail=str(exc))
                raise HTTPException(502, str(exc)) from exc
            ok = reply.get("status") is True
            self._forget_live()
            self.audit.record("api", "streaming.pair", "ok" if ok else "rechazado",
                              device=request.name)
            if not ok:
                raise HTTPException(400, (
                    "No se completó el emparejamiento: el PIN no coincide o el dispositivo "
                    "dejó de esperar. Vuelve a tocar «NEXUS» en Moonlight e inténtalo de nuevo."))
            return {"paired": True, "name": request.name}

        @router.post("/client")
        def new_client(request: NewClientRequest) -> dict:
            """Identidad para que la app de NEXUS transmita: el agente empareja el
            cliente con Sunshine por su cuenta (sin PIN) y devuelve la clave."""
            host = self._require_host()
            try:
                identity = self._pairer(host.api(), request.name)
            except (SunshineError, PairingFailed) as exc:
                self.audit.record("api", "streaming.client", "error", detail=str(exc))
                raise HTTPException(502, str(exc)) from exc
            self._forget_live()
            self.audit.record("api", "streaming.client", device=request.name)
            password = secrets.token_urlsafe(18)
            return {
                "name": identity.name,
                "identity_p12": base64.b64encode(identity.pkcs12(password)).decode(),
                "identity_password": password,
                "server_cert_pem": identity.server_cert_pem.decode("ascii"),
                "unique_id": UNIQUE_ID,
                "http_port": HTTP_PORT,
                "https_port": HTTPS_PORT,
                "host_name": "NEXUS",
            }

        @router.post("/diagnostics")
        def report(diagnostics: DiagnosticsReport) -> dict:
            # Solo en memoria: sirve para ver desde el PC qué le pasa al cliente.
            entry = diagnostics.model_dump()
            entry["log"] = [str(line)[:300] for line in entry["log"]]
            entry["received_at"] = time.strftime("%H:%M:%S")
            with self._lock:
                self._diagnostics.append(entry)
                del self._diagnostics[:-120]
            return {"stored": True}

        @router.get("/diagnostics")
        def diagnostics(limit: int = 20) -> list[dict]:
            with self._lock:
                return self._diagnostics[-max(1, min(limit, 120)):]

        @router.post("/clients/unpair")
        def unpair(request: ClientRequest) -> dict:
            host = self._require_host()
            if not _CLIENT_ID.match(request.uuid):
                raise HTTPException(422, "Identificador de dispositivo no válido")
            try:
                reply = host.api().request("POST", "/api/clients/unpair", {"uuid": request.uuid})
            except SunshineError as exc:
                raise HTTPException(502, str(exc)) from exc
            self._forget_live()
            self.audit.record("api", "streaming.unpair", device=request.uuid)
            return {"removed": reply.get("status") is True}

        return router


MODULE = GameStreamingModule()
