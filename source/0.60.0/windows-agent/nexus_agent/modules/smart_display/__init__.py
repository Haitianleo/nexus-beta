"""NEXUS Smart Display AI"""

from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from nexus_agent.core.audit import AuditLog
from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleHealth, ModuleState, NexusModule

from .backend import DisplayError, WinDisplayBackend
from .service import DisplayNotFound, DisplayService
from .tv_mode import TvMode


class ApplyRequest(BaseModel):
    confirm: bool = False
    device: str | None = None


class TvModeRequest(BaseModel):
    confirm: bool = False
    width: int | None = None
    height: int | None = None
    refresh_hz: int | None = None


class SmartDisplayModule(NexusModule):
    id = "smart_display"
    name = "NEXUS Smart Display AI"
    stage = 3
    description = (
        "Detección de modos reales de la TV (resolución, Hz, HDR) y perfiles con "
        "confirmación y restauración."
    )

    def __init__(self, service: DisplayService | None = None) -> None:
        self._service = service
        self._tv_mode: TvMode | None = None

    @property
    def tv_mode(self) -> TvMode:
        if self._tv_mode is None:
            service = self.service
            self._tv_mode = TvMode(
                service, service.state_path.parent / "tv_mode_topology.bin", service.audit)
        return self._tv_mode

    @property
    def service(self) -> DisplayService:
        if self._service is None:
            settings = Settings.from_env()
            self._service = DisplayService(
                WinDisplayBackend(),
                settings.data_dir / "display" / "saved_state.json",
                AuditLog(settings.audit_log_path),
                gaming_display_hint=os.environ.get("NEXUS_GAMING_DISPLAY", "TCL"),
            )
        return self._service

    def probe(self) -> ModuleHealth:
        try:
            displays = self.service.displays()
        except DisplayError as exc:
            return ModuleHealth(ModuleState.UNAVAILABLE, str(exc))
        tv = self.service.gaming_display()
        if tv:
            tv_text = f"TV de juego: {tv.manufacturer} {tv.name} ({tv.current.label()})"
        elif self.service.inactive_gaming_display():
            tv_text = "TV de juego conectada pero no activa en Windows (Win+P)"
        else:
            tv_text = f"TV de juego ('{self.service.hint}') no detectada"
        return ModuleHealth(ModuleState.READY, f"{len(displays)} pantalla(s) activa(s); {tv_text}")

    def router(self) -> APIRouter:
        r = APIRouter()

        def guarded(fn):
            try:
                return fn()
            except DisplayNotFound as exc:
                raise HTTPException(404, str(exc))
            except DisplayError as exc:
                raise HTTPException(409, str(exc))

        @r.get("/displays")
        def displays() -> dict:
            return guarded(self.service.overview)

        @r.get("/modes")
        def modes(device: str | None = None) -> dict:
            return guarded(lambda: self.service.modes(device))

        @r.get("/profiles")
        def profiles(device: str | None = None) -> list[dict]:
            return guarded(lambda: [p.to_dict() for p in self.service.profiles(device)])

        @r.get("/check")
        def check(device: str | None = None) -> dict:
            return guarded(lambda: self.service.check(device))

        @r.post("/profiles/{profile_id}/apply")
        def apply(profile_id: str, body: ApplyRequest) -> dict:
            if not body.confirm:
                raise HTTPException(
                    400, "Cambiar el modo de pantalla es una acción crítica: envía confirm=true"
                )
            return guarded(lambda: self.service.apply_profile(profile_id, body.device))

        @r.get("/tv_mode")
        def tv_mode_status() -> dict:
            return guarded(self.tv_mode.status)

        @r.post("/tv_mode/on")
        def tv_mode_on(body: TvModeRequest) -> dict:
            if not body.confirm:
                raise HTTPException(
                    400, "Activar la TV cambia las pantallas de Windows: envía confirm=true")
            return guarded(lambda: self.tv_mode.on(body.width, body.height, body.refresh_hz))

        @r.post("/tv_mode/off")
        def tv_mode_off() -> dict:
            return guarded(self.tv_mode.off)

        @r.post("/keep")
        def keep() -> dict:
            return guarded(self.service.keep)

        @r.post("/restore")
        def restore() -> dict:
            return guarded(self.service.restore)

        return r


MODULE = SmartDisplayModule()
