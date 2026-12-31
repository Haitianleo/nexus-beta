"""NEXUS Game Center"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from nexus_agent.core.audit import AuditLog
from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleHealth, ModuleState, NexusModule

from .anticheat_db import AnticheatKnowledge
from .library import Game, GameLibrary, default_scanners, launcher_name, same_folder
from .registry import WindowsRegistry
from .scanners import ManualError
from .fps import FpsMeter
from .service_fps import ServiceFpsMeter
from .recorder import PerformanceRecorder, _foreground_pid, default_sampler

from .presence import notification_state, presence


class ManualGame(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    exe: str = Field(min_length=4, max_length=1024)           # ruta completa del .exe
    install_dir: str | None = Field(default=None, max_length=1024)


class GameCenterModule(NexusModule):
    id = "game_center"
    name = "NEXUS Game Center"
    stage = 4
    description = (
        "Biblioteca de juegos de todos tus lanzadores, detección de juego activo e historial "
        "de rendimiento."
    )

    def __init__(
        self,
        library: GameLibrary | None = None,
        recorder: PerformanceRecorder | None = None,
        audit: AuditLog | None = None,
        profile_reader=None,
        anticheat: AnticheatKnowledge | None = None,
    ) -> None:
        self._library = library
        self._recorder = recorder
        self._audit = audit
        self._profile_reader = profile_reader
        self._anticheat = anticheat
        self._own_library = library is None          # la biblioteca real del agente (no una de prueba)
        # Lo que hay que hacer justo antes de abrir un juego desde NEXUS (lo pone game_config: los ajustes
        # del controlador de AMD para la partida). Un fallo ahí nunca impide abrir el juego.
        self.before_launch = None

    @property
    def anticheat(self) -> AnticheatKnowledge:
        """Antitrampas que no se ven en la carpeta del juego: lista pública y servicios del sistema."""
        if self._anticheat is None:
            self._anticheat = AnticheatKnowledge(Settings.from_env().data_dir, registry=WindowsRegistry())
        return self._anticheat

    @property
    def library(self) -> GameLibrary:
        if self._library is None:
            # Las portadas de Epic se guardan en <datos>/covers la primera vez que se piden.
            data_dir = Settings.from_env().data_dir
            self._library = GameLibrary(default_scanners(data_dir / "covers", data_dir),
                                        anticheat_lookup=self.anticheat.lookup)
        return self._library

    def _manual(self):
        """El escáner de los juegos añadidos a mano (404 si esta biblioteca no lo lleva)."""
        scanner = self.library.scanner("manual")
        if scanner is None:
            raise HTTPException(404, "Esta biblioteca no admite juegos añadidos a mano.")
        return scanner

    @property
    def recorder(self) -> PerformanceRecorder:
        if self._recorder is None:
            data_dir = Settings.from_env().data_dir
            self._recorder = PerformanceRecorder(
                self.library, data_dir / "history",
                # NEXUS Service mide; el medidor local queda de reserva
                fps_meter=ServiceFpsMeter(local=FpsMeter(data_dir / "tools" / "presentmon")),
                foreground_pid=_foreground_pid if sys.platform == "win32" else None,
            )
        return self._recorder

    @property
    def audit(self) -> AuditLog:
        if self._audit is None:
            self._audit = AuditLog(Settings.from_env().audit_log_path)
        return self._audit

    def _graphics_profile(self, game_id: str) -> dict | None:
        if self._profile_reader is None:
            # Perfil gráfico activo: lo guarda SMART GRAPHICS.
            from nexus_agent.modules.smart_graphics import MODULE as graphics

            self._profile_reader = graphics.service.active_profile
        return self._profile_reader(game_id)

    def describe(self, game: Game, running: dict[str, list[dict]]) -> dict:
        procs = running.get(game.id, [])
        return {
            "id": game.id,
            "name": game.name,
            "launcher": game.launcher,
            "launcher_name": launcher_name(game.launcher),
            "install_dir": str(game.install_dir),
            "cover_url": (
                f"/api/v1/{self.id}/games/{game.id}/cover" if self.library.has_cover(game) else None
            ),
            "running": bool(procs),
            "processes": [{"pid": p["pid"], "name": p["name"]} for p in procs],
            "anticheat": game.anticheat(),
            "detection": game.detection(),
            "graphics_profile": self._graphics_profile(game.id),
        }

    def _last_sample(self, game_id: str) -> dict | None:
        """Última muestra, solo si es reciente: una de una sesión anterior no vale
        como dato en vivo."""
        rows = self.recorder.history(game_id, 1)
        if not rows:
            return None
        age = datetime.now(timezone.utc) - datetime.fromisoformat(rows[-1]["ts"])
        return rows[-1] if age.total_seconds() <= 3 * self.recorder.interval else None

    def probe(self) -> ModuleHealth:
        games = self.library.games()
        by_launcher: dict[str, int] = {}
        for g in games:
            by_launcher[g.launcher] = by_launcher.get(g.launcher, 0) + 1
        text = ", ".join(f"{n} de {name}" for name, n in by_launcher.items()) or "ninguno"
        meter = self.recorder.fps_meter
        status = meter.status() if meter else {"available": False}
        fps = (f"FPS medidos por {'NEXUS Service' if status.get('source') == 'service' else 'el agente'}"
               if status.get("available") else "sin medidor de FPS")
        failed = self.library.failed_scanners()
        if failed:
            # Un lanzador que no se pudo leer no esconde los demás, pero se dice cuál fue y por qué.
            broken = ", ".join(f"{name} ({reason})" for name, reason in failed.items())
            return ModuleHealth(ModuleState.READY,
                                f"Juegos detectados: {text}; {fps}; lanzadores que no se pudieron leer: {broken}")
        return ModuleHealth(ModuleState.READY, f"Juegos detectados: {text}; {fps}")

    def start(self) -> None:
        self.recorder.start()
        if self._own_library:
            self.anticheat.start()             # la lista de antitrampas se refresca en segundo plano

    def stop(self) -> None:
        self.recorder.stop()
        if self._anticheat is not None:
            self._anticheat.stop()

    def router(self) -> APIRouter:
        r = APIRouter()

        def find(game_id: str) -> Game:
            try:
                return self.library.get(game_id)
            except KeyError:
                raise HTTPException(404, f"Juego desconocido: {game_id}")

        @r.get("/games")
        def games() -> list[dict]:
            running = self.library.running()
            return [self.describe(g, running) for g in self.library.games()]

        @r.get("/recent")
        def recent() -> dict:
            games = {g.id: g for g in self.library.games()}
            latest = self.recorder.latest_recorded(games)
            game = games.get(latest) or next(iter(games.values()), None)
            return {"recorded": bool(latest), "game": self.describe(game, self.library.running()) if game else None}

        @r.post("/games/refresh")
        def refresh() -> dict:
            """Vuelve a leer los lanzadores ahora (la lista se guarda unos segundos). Solo lee."""
            found = self.library.refresh()
            return {"games": len(found), "failed": self.library.failed_scanners()}

        @r.get("/launchers")
        def launchers() -> list[dict]:
            """Los lanzadores que NEXUS mira en este PC y cuántos juegos encontró en cada uno."""
            found = self.library.games()
            failed = self.library.failed_scanners()
            return [{"id": s.launcher, "name": launcher_name(s.launcher),
                     "games": sum(1 for g in found if g.launcher == s.launcher),
                     "error": failed.get(s.launcher)} for s in self.library.scanners]

        @r.post("/games/manual")
        def add_manual(body: ManualGame) -> dict:
            """Añade a mano un juego que ningún lanzador conoce. Solo desde el propio PC (permiso admin)."""
            scanner = self._manual()
            try:
                added = scanner.add(body.name, body.exe, body.install_dir)
            except ManualError as exc:
                raise HTTPException(409, str(exc))
            listed = {g.id: g for g in self.library.refresh()}
            if added.id not in listed:
                # Su carpeta ya es la de otro juego de la biblioteca: no se guarda dos veces.
                scanner.remove(added.id)
                self.library.invalidate()
                other = next((g.name for g in listed.values() if same_folder(g.install_dir, added.install_dir)), None)
                raise HTTPException(409, f"Ese juego ya está en tu biblioteca: {other}." if other
                                    else "Ese juego ya está en tu biblioteca.")
            self.audit.record("game_center", "manual.add", game=added.id, name=added.name, exe=added.launch_uri)
            return self.describe(listed[added.id], self.library.running())

        @r.delete("/games/manual/{game_id}")
        def remove_manual(game_id: str) -> dict:
            if not self._manual().remove(game_id):
                raise HTTPException(404, f"Juego desconocido: {game_id}")
            self.library.invalidate()
            self.audit.record("game_center", "manual.remove", game=game_id)
            return {"removed": game_id}

        @r.get("/games/{game_id}")
        def game(game_id: str) -> dict:
            return self.describe(find(game_id), self.library.running())

        @r.get("/games/{game_id}/cover")
        def cover(game_id: str, landscape: bool = False):
            game = find(game_id)
            path = self.library.cover(game, landscape=True) if landscape else self.library.cover(game)
            if path is None:
                raise HTTPException(404, "Sin portada en la caché local del lanzador")
            return FileResponse(path)

        @r.get("/active")
        def active() -> dict:
            running = self.library.running()
            return {
                "games": [
                    {**self.describe(g, running), "last_sample": self._last_sample(g.id)}
                    for g in self.library.games() if g.id in running
                ],
                "metrics": default_sampler(),
                "fps_meter": (
                    self.recorder.fps_meter.status() if self.recorder.fps_meter else None
                ),
            }

        @r.get("/notifications")
        def notifications() -> dict:
            """Si Windows está silenciando ahora los avisos emergentes (solo lectura)."""
            return notification_state()

        @r.get("/games/{game_id}/presence")
        def game_presence(game_id: str, shared: bool = False) -> dict:
            """¿El juego está en pantalla y con el foco? Lo consulta la transmisión
            antes de enviar imagen y durante la sesión."""
            target = find(game_id)
            pids = {p["pid"] for p in self.library.running().get(target.id, [])}
            return {"game": target.id, **presence(pids, shared=shared),
                    "notifications": notification_state()}

        @r.post("/games/{game_id}/launch")
        def launch(game_id: str) -> dict:
            target = find(game_id)
            if not target.launch_uri:
                raise HTTPException(409, "NEXUS no sabe cómo abrir este juego: ábrelo desde su lanzador.")
            if self.before_launch is not None:
                try:
                    self.before_launch(target.id)
                except Exception:
                    pass
            try:
                self.library.launch(target)
            except OSError as exc:
                raise HTTPException(409, f"Windows no pudo abrir el juego: {exc}")
            self.audit.record("game_center", "launch", game=target.id, name=target.name)
            return {"launched": target.id, "via": target.launch_uri}

        @r.get("/games/{game_id}/history")
        def history(game_id: str, limit: int = Query(720, ge=1, le=20000)) -> list[dict]:
            find(game_id)
            return self.recorder.history(game_id, limit)

        @r.get("/games/{game_id}/summary")
        def summary(game_id: str) -> dict:
            find(game_id)
            return self.recorder.summary(game_id)

        return r


MODULE = GameCenterModule()
