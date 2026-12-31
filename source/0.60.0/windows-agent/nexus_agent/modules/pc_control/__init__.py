"""NEXUS PC Control"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from nexus_agent.core.audit import AuditLog
from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleHealth, ModuleState, NexusModule

from . import metrics
from .actions import AppLauncher, ConfirmationError, PowerController
from .away import INTERVALS, AwayMode


class PowerRequest(BaseModel):
    action: Literal["shutdown", "restart", "sleep"]


class PowerConfirm(BaseModel):
    token: str


class AwayRequest(BaseModel):
    enabled: bool
    interval_minutes: int = 15


class CoolingRequest(BaseModel):
    enabled: bool
    controls: list[str] = []
    points: list[list[int]] | None = None


# De dónde salen los datos de cada tarjeta (campo `source` de metrics.gpus()).
GPU_SOURCES = {"nvml": "NVML", "windows": "Windows", "windows+lhm": "Windows y sensores"}


def gpu_summary(report: dict) -> str:
    """«Tarjetas gráficas: 2 (NVML: 1, Windows: 1)»: cuántas hay y quién da sus datos."""
    cards = report.get("gpus") or []
    if not report.get("available") or not cards:
        return report.get("detail") or "Windows no informa de ninguna tarjeta gráfica"
    counts: dict[str, int] = {}
    for card in cards:
        name = GPU_SOURCES.get(card.get("source"), str(card.get("source") or "?"))
        counts[name] = counts.get(name, 0) + 1
    return f"tarjetas gráficas: {len(cards)} ({', '.join(f'{name}: {n}' for name, n in counts.items())})"


class PCControlModule(NexusModule):
    id = "pc_control"
    name = "NEXUS PC Control"
    stage = 2
    description = (
        "Monitorización real de CPU, GPU (NVIDIA, AMD e Intel), RAM, almacenamiento y procesos; "
        "acciones con confirmación."
    )

    def __init__(
        self,
        settings: Settings | None = None,
        power: PowerController | None = None,
        launcher: AppLauncher | None = None,
        away: AwayMode | None = None,
    ) -> None:
        self._settings = settings
        self._power = power
        self._launcher = launcher
        self._away = away
        self._service_client = None

    # Dependencias perezosas: no se toca el disco hasta que hacen falta.
    @property
    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = Settings.from_env()
        return self._settings

    @property
    def power(self) -> PowerController:
        if self._power is None:
            self._power = PowerController(AuditLog(self.settings.audit_log_path))
        return self._power

    @property
    def away(self) -> AwayMode:
        if self._away is None:
            self._away = AwayMode(self.settings.data_dir / "away-mode.json",
                                  AuditLog(self.settings.audit_log_path))
        return self._away

    def start(self) -> None:
        self.away.start()

    def stop(self) -> None:
        if self._away is not None:
            self._away.stop()

    @property
    def launcher(self) -> AppLauncher:
        if self._launcher is None:
            self._launcher = AppLauncher(
                self.settings.data_dir / "allowed_apps.json",
                AuditLog(self.settings.audit_log_path),
            )
        return self._launcher

    def _away_sleep(self):
        """Con el modo viaje activo, «suspender» pasa por él: así deja puesto el despertador."""
        if self.away.enabled:
            return lambda: self.away.release()
        return None

    def _service_call(self, op: str, args: dict | None = None) -> dict:
        from nexus_service.client import ServiceClient, ServiceError, ServiceUnavailable

        try:
            return (self._service_client or ServiceClient()).call(op, **(args or {}))
        except ServiceError as exc:
            raise HTTPException(400, str(exc))
        except ServiceUnavailable as exc:
            raise HTTPException(503, str(exc))

    def probe(self) -> ModuleHealth:
        metrics.memory()  # si psutil falla, el registro lo marca como error
        gpu = metrics.gpus()
        return ModuleHealth(ModuleState.READY, f"CPU/RAM/discos operativos; {gpu_summary(gpu)}")

    def router(self) -> APIRouter:
        r = APIRouter()

        r.add_api_route("/status", metrics.status, methods=["GET"])
        r.add_api_route("/cpu", lambda: metrics.cpu(), methods=["GET"])
        r.add_api_route("/memory", metrics.memory, methods=["GET"])
        r.add_api_route("/gpu", metrics.gpus, methods=["GET"])
        r.add_api_route("/storage", metrics.storage, methods=["GET"])
        r.add_api_route("/cooling", metrics.cooling, methods=["GET"])
        r.add_api_route("/applications", metrics.applications, methods=["GET"])

        @r.get("/hardware")
        def hardware_inventory(force: bool = False) -> dict:
            """Inteligencia de hardware: cada dato con su fuente, fecha y confianza. Solo lee; no envía nada."""
            from . import hardware
            return hardware.inventory(force=force)

        @r.get("/processes")
        def processes(
            limit: int = Query(15, ge=1, le=200),
            sort: Literal["memory", "cpu"] = "memory",
        ) -> list[dict]:
            return metrics.processes(limit=limit, sort=sort)

        @r.get("/apps")
        def allowed_apps() -> dict:
            return {
                "config_file": str(self.launcher.config_path),
                "apps": self.launcher.allowed(),
            }

        @r.post("/apps/{name}/launch")
        def launch_app(name: str) -> dict:
            try:
                return self.launcher.launch(name)
            except PermissionError as exc:
                raise HTTPException(403, str(exc))
            except FileNotFoundError as exc:
                raise HTTPException(404, str(exc))

        @r.get("/cooling/control")
        def cooling_control() -> dict:
            """Ventiladores que NEXUS puede gobernar y la curva en uso."""
            return self._service_call("cooling.status")

        @r.post("/cooling/control")
        def cooling_configure(body: CoolingRequest) -> dict:
            result = self._service_call("cooling.configure", {
                "enabled": body.enabled, "controls": body.controls, "points": body.points})
            AuditLog(self.settings.audit_log_path).record(
                "pc_control", "cooling.configure", enabled=body.enabled, controls=len(body.controls))
            return result

        @r.get("/power/wake")
        def power_wake() -> dict:
            """Datos para encender el PC por red (Wake-on-LAN) desde el móvil."""
            from nexus_agent.modules.security_core import network

            return {
                "targets": network.wake_targets(),
                "note": (
                    "El paquete de encendido solo llega dentro de la red de casa. "
                    "Suspendido responde mejor que apagado del todo."
                ),
            }

        @r.post("/power/request")
        def power_request(body: PowerRequest) -> dict:
            return self.power.request(body.action)

        @r.post("/power/confirm")
        def power_confirm(body: PowerConfirm) -> dict:
            try:
                result = self.power.confirm(body.token, sleep_via=self._away_sleep())
            except ConfirmationError as exc:
                raise HTTPException(403, str(exc))
            return result

        @r.get("/power/away")
        def away_status() -> dict:
            """Modo viaje: el PC duerme y se despierta solo cada cierto tiempo."""
            return self.away.status()

        @r.post("/power/away")
        def away_set(body: AwayRequest) -> dict:
            if not body.enabled:
                return self.away.disable()
            if body.interval_minutes not in INTERVALS:
                raise HTTPException(422, f"Intervalos admitidos: {', '.join(map(str, INTERVALS))} minutos")
            return self.away.enable(body.interval_minutes)

        @r.post("/power/away/hold")
        def away_hold() -> dict:
            return self.away.hold()

        @r.post("/power/away/release")
        def away_release() -> dict:
            return self.away.release()

        @r.post("/power/cancel")
        def power_cancel() -> dict:
            return self.power.cancel()

        return r


MODULE = PCControlModule()
