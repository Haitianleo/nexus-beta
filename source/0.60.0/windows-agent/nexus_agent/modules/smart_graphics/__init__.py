"""NEXUS Smart Graphics AI"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from nexus_agent.core.audit import AuditLog
from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleHealth, ModuleState, NexusModule

from .service import GraphicsError, GraphicsService

Mode = Literal["auto", "ultra", "balanced", "max_fps"]


class ApplyRequest(BaseModel):
    mode: Mode = "auto"
    confirm: bool = False


def _real_display() -> dict | None:
    """Pantalla de juego (la TV) o, si no está activa, la principal."""
    from nexus_agent.modules.smart_display import MODULE as display

    try:
        service = display.service
        tv = service.gaming_display()
        target = tv or next((d for d in service.displays() if d.primary), None)
    except Exception:
        return None
    if target is None:
        return None
    return {"name": f"{target.manufacturer or ''} {target.name or target.device}".strip(),
            "is_gaming_display": tv is not None,
            "width": target.current.width, "height": target.current.height,
            "refresh_hz": target.current.refresh_hz,
            # ¿admite HDR esa pantalla? (None si Windows no lo dice). Para ofrecer el HDR automático por juego.
            "hdr": getattr(getattr(target, "hdr", None), "supported", None)}


def _real_vram_gb() -> float | None:
    from nexus_agent.modules.pc_control import metrics

    gpus = metrics.gpus()["gpus"]
    return round(gpus[0]["vram_total_bytes"] / 2**30, 1) if gpus else None


class SmartGraphicsModule(NexusModule):
    id = "smart_graphics"
    name = "NEXUS Smart Graphics AI"
    stage = 4
    description = (
        "Optimización gráfica por juego editando su archivo de configuración "
        "documentado, con copia de seguridad y restauración."
    )

    def __init__(self, service: GraphicsService | None = None) -> None:
        self._service = service

    @property
    def service(self) -> GraphicsService:
        if self._service is None:
            from nexus_agent.modules.game_center import MODULE as game_center

            settings = Settings.from_env()
            self._service = GraphicsService(
                game_center.library,
                settings.data_dir,
                AuditLog(settings.audit_log_path),
                display_provider=_real_display,
                vram_provider=_real_vram_gb,
                history_provider=lambda game_id: game_center.recorder.summary(game_id),
            )
        return self._service

    def probe(self) -> ModuleHealth:
        games = self.service.library.games()
        supported = sum(
            1 for g in games if self.service.analyze(g.id).get("apply_allowed")
        )
        return ModuleHealth(
            ModuleState.READY,
            f"{supported} de {len(games)} juegos admiten ajuste automático (Unreal Engine)",
        )

    def router(self) -> APIRouter:
        r = APIRouter()

        def guarded(fn):
            try:
                return fn()
            except GraphicsError as exc:
                raise HTTPException(409, str(exc))

        @r.get("/modes")
        def modes() -> dict:
            return self.service.modes()

        @r.get("/games/{game_id}/analysis")
        def analysis(game_id: str) -> dict:
            return guarded(lambda: self.service.analyze(game_id))

        @r.get("/games/{game_id}/plan")
        def plan(game_id: str, mode: Mode = "auto") -> dict:
            return guarded(lambda: self.service.plan(game_id, mode))

        @r.post("/games/{game_id}/apply")
        def apply(game_id: str, body: ApplyRequest) -> dict:
            if not body.confirm:
                raise HTTPException(
                    400, "Modificar la configuración del juego requiere confirm=true"
                )
            return guarded(lambda: self.service.apply(game_id, body.mode))

        @r.post("/games/{game_id}/restore")
        def restore(game_id: str) -> dict:
            return guarded(lambda: self.service.restore(game_id))

        return r


MODULE = SmartGraphicsModule()
