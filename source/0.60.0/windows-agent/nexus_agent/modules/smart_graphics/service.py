"""SMART GRAPHICS: analizar, planificar, aplicar y restaurar por juego.

Garantías:
- Solo se edita el archivo de configuración de usuario del juego. Nunca se
  tocan ejecutables, memoria ni archivos del juego.
- Juegos con antitrampas: solo recomendaciones, no se escribe nada.
- No se escribe con el juego abierto (el juego sobrescribiría el archivo al salir).
- Antes del primer cambio se guarda una copia exacta del archivo original;
  restaurar la devuelve byte a byte.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from nexus_agent.core.audit import AuditLog

from . import game_specific
from .planner import MODES, SG_GROUPS, build_plan, _fmt_level
from .ue_config import SCALABILITY, UEConfig


class GraphicsError(Exception):
    pass


class GraphicsService:
    def __init__(
        self,
        library,
        data_dir: Path,
        audit: AuditLog,
        display_provider=lambda: None,
        vram_provider=lambda: None,
        history_provider=lambda game_id: None,
        local_appdata: Path | None = None,
    ) -> None:
        self.library = library
        self.root = Path(data_dir) / "graphics"
        self.audit = audit
        self._display = display_provider
        self._vram = vram_provider
        self._history = history_provider
        self.local_appdata = Path(local_appdata or os.environ.get("LOCALAPPDATA", ""))
        # El archivo que se edita lo encuentra el detector de configuraciones, el mismo de toda la app.
        from nexus_agent.modules.game_config import detector, discovery

        locations = discovery.Locations.for_local_appdata(self.local_appdata) if local_appdata else discovery.Locations()
        self.detector = detector.Detector(data_dir, locations)
        # ¿Autorizó el usuario a cambiar el archivo de ajustes de este juego aunque tenga antitrampas?
        # Lo decide Universal Game Configuration; por defecto, no.
        self.anticheat_allowed = lambda game_id: False
        # «No tocar»: ajustes que la persona fijó en un juego. Lo decide Universal Game Configuration.
        self.locked_key = lambda game_id, key: False
        self.quality_floor = None
        # Objetivo de FPS de la persona en un juego: (número o None, interruptor). También lo decide
        # Universal Game Configuration; por defecto, los Hz de la pantalla y encendido.
        self.fps_target = lambda game_id: (None, True)

    # ---- rutas propias

    def _backup_path(self, game_id: str) -> Path:
        return self.root / "backups" / game_id / "GameUserSettings.ini"

    def _profile_path(self, game_id: str) -> Path:
        return self.root / "profiles" / f"{game_id}.json"

    def active_profile(self, game_id: str) -> dict | None:
        path = self._profile_path(game_id)
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return {"mode": data["mode"], "mode_name": data["mode_name"],
                "applied_at": data["applied_at"]}

    # ---- análisis

    def _game(self, game_id: str):
        try:
            return self.library.get(game_id)
        except KeyError:
            raise GraphicsError(f"Juego desconocido: {game_id}")

    def _read(self, config_path: Path) -> tuple[UEConfig, dict, dict, str | None]:
        config = UEConfig.load(config_path)
        scalability: dict[str, int | None] = {}
        for key in SG_GROUPS:
            raw = config.get(SCALABILITY, key)
            try:
                scalability[key] = None if raw is None else int(float(raw))
            except ValueError:
                scalability[key] = None
        section = config.settings_section()
        keys = ("ResolutionSizeX", "ResolutionSizeY", "LastUserConfirmedResolutionSizeX",
                "LastUserConfirmedResolutionSizeY", "bUseVSync", "FrameRateLimit",
                "FullscreenMode", "bUseDynamicResolution", "bUseHDRDisplayOutput")
        settings = {k: config.get(section, k) if section else None for k in keys}
        return config, scalability, settings, section

    def analyze(self, game_id: str) -> dict:
        game = self._game(game_id)
        config_path = self.detector.unreal_user_settings(game)
        anticheat = game.anticheat()
        result = {
            "game": {"id": game.id, "name": game.name},
            "engine": self.detector.engine(game),
            "config_file": str(config_path) if config_path else None,
            "anticheat": anticheat,
            "running": game.id in self.library.running(),
            "active_profile": self.active_profile(game.id),
            "has_backup": self._backup_path(game.id).is_file(),
            "hardware": {"vram_gb": self._vram(), "display": self._display()},
        }
        if config_path is None:
            result["external_config"] = False
            result["reason"] = (
                "No se encontró un archivo de configuración compatible: los gráficos "
                "de este juego solo se pueden ajustar desde su propio menú."
            )
            return result
        config, scalability, settings, section = self._read(config_path)
        known = game_specific.identify(config)
        # Ajustes que solo entiende este juego: se enseñan tal cual están.
        result["own_settings"] = game_specific.own_settings(config)
        result["known_game"] = ({"name": known["name"], "evidence": known["evidence"]}
                                if known else None)
        result["external_config"] = True
        authorized = anticheat is not None and bool(self.anticheat_allowed(game.id))
        result["apply_allowed"] = anticheat is None or authorized
        result["anticheat_authorized"] = authorized
        result["reason"] = (
            f"El juego usa {anticheat}: NEXUS solo muestra recomendaciones y no "
            "modifica ningún archivo." if anticheat and not authorized else ""
        )
        result["settings_section"] = section
        result["current"] = {"scalability": scalability, "settings": settings}
        return result

    def plan(self, game_id: str, mode: str) -> dict:
        info = self.analyze(game_id)
        if not info.get("external_config"):
            raise GraphicsError(info["reason"])
        fps_target, fps_limit_enabled = self.fps_target(game_id)
        plan = build_plan(
            mode,
            info["current"]["scalability"],
            info["current"]["settings"],
            info["hardware"]["vram_gb"],
            info["hardware"]["display"],
            self._history(game_id),
            fps_target=fps_target,
            fps_limit_enabled=fps_limit_enabled,
        )
        # Ajustes propios de juegos que ya se midieron (p. ej. trazado de rayos).
        config = UEConfig.load(Path(info["config_file"]))
        extra, extra_decisions, extra_warnings = game_specific.plan_changes(
            config, mode, self._history(game_id))
        known = game_specific.identify(config)
        if known and not known["standard_groups_effective"]:
            # Medido: en este juego los grupos estándar no cambian los FPS. No se
            # tocan, para no dar a entender que el perfil hace algo que no hace.
            skipped = [c for c in plan["changes"] if c["section"] == "scalability"]
            if skipped:
                plan["changes"] = [c for c in plan["changes"] if c["section"] != "scalability"]
                plan["decisions"] = [
                    "Los grupos estándar de calidad se dejan como están: en este juego no "
                    "mostraron efecto medible."]
        plan["changes"] = [c.to_dict() for c in extra] + plan["changes"]
        plan["changes"] = [c for c in plan["changes"] if not self.locked_key(game_id, c["key"])]
        if self.quality_floor:
            allowed = []
            for item in plan["changes"]:
                if item["section"] == "scalability":
                    if item["current"] is None:
                        continue
                    current = item["current"].split(" ")[0]
                    floor = self.quality_floor(game_id, info["config_file"], SCALABILITY, item["key"], current, mode)
                    if floor is None:
                        continue
                    value = max(floor, int(item["target"].split(" ")[0]))
                    if value == int(current):
                        continue
                    item["target"] = _fmt_level(value)
                allowed.append(item)
            plan["changes"] = allowed
        plan["decisions"] = extra_decisions + plan["decisions"]
        plan["warnings"] = extra_warnings + plan["warnings"]
        if known and not known.get("obeys_file", True):
            # Juego que ignora su archivo: no se escribe nada, tampoco pantalla ni V-Sync.
            plan["changes"] = []
            plan["apply_allowed"] = False
        if extra or extra_warnings:
            plan["not_configurable"] = [n for n in plan["not_configurable"]
                                        if not n.startswith("Ray tracing")]
        plan["own_settings"] = info.get("own_settings", [])
        plan["known_game"] = info.get("known_game")
        plan["game"] = info["game"]
        plan["config_file"] = info["config_file"]
        plan["apply_allowed"] = info["apply_allowed"] and plan.get("apply_allowed", True)
        display = info["hardware"]["display"]
        if display and display.get("is_gaming_display") is False:
            plan["warnings"].insert(0, (
                f"La TV de juego no está activa en Windows: el plan se ha calculado para "
                f"{display['name']} ({display['width']}x{display['height']} a "
                f"{display['refresh_hz']} Hz). Actívala antes de aplicar si vas a jugar en ella."
            ))
        if not info["apply_allowed"]:
            plan["warnings"].insert(0, info["reason"])
        return plan

    # ---- aplicar / restaurar

    def apply(self, game_id: str, mode: str) -> dict:
        game = self._game(game_id)
        plan = self.plan(game_id, mode)
        if not plan["apply_allowed"]:
            raise GraphicsError(plan["warnings"][0])
        if game.id in self.library.running():
            raise GraphicsError(
                f"{game.name} está abierto: ciérralo antes de aplicar, porque el "
                "juego sobrescribe su configuración al salir."
            )
        config_path = Path(plan["config_file"])
        if not os.access(config_path, os.W_OK):
            raise GraphicsError(f"El archivo es de solo lectura: {config_path}")
        if not plan["changes"]:
            self._save_profile(game.id, plan)
            return {**plan, "applied": False,
                    "detail": "La configuración ya coincide con este modo"}

        config, _, _, section = self._read(config_path)
        backup = self._backup_path(game.id)
        if not backup.is_file():  # solo el original: no se pisa con estados intermedios
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(config_path.read_bytes())
        for change in plan["changes"]:
            target = change["target"].split(" ")[0]  # "2 (Alto)" -> "2"
            if change["section"] == "scalability":
                config.set(SCALABILITY, change["key"], target)
            elif change["section"].startswith("own:"):
                config.set(change["section"][4:], change["key"], target)
            elif section is None:
                raise GraphicsError("El archivo no tiene sección de ajustes de pantalla")
            else:
                config.set(section, change["key"], target)
        config.save(config_path)
        self._save_profile(game.id, plan)
        self.audit.record(
            "smart_graphics", "apply", game=game.id, mode=mode, file=str(config_path),
            changes={c["key"]: [c["current"], c["target"]] for c in plan["changes"]},
        )
        return {**plan, "applied": True, "backup": str(backup)}

    def _save_profile(self, game_id: str, plan: dict) -> None:
        path = self._profile_path(game_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "mode": plan["mode"],
            "mode_name": plan["mode_name"],
            "applied_at": datetime.now(timezone.utc).isoformat(),
            "changes": plan["changes"],
            "decisions": plan["decisions"],
        }, indent=2, ensure_ascii=False), encoding="utf-8")

    def restore(self, game_id: str, *, merge=None) -> dict:
        game = self._game(game_id)
        backup = self._backup_path(game.id)
        if not backup.is_file():
            return {"restored": False, "detail": "No hay copia original de este juego"}
        if game.id in self.library.running():
            raise GraphicsError(f"{game.name} está abierto: ciérralo antes de restaurar.")
        config_path = self.detector.unreal_user_settings(game)
        if config_path is None:
            raise GraphicsError("No se encuentra el archivo de configuración del juego")
        if merge is None or not merge(config_path, backup):
            tmp = config_path.with_name(config_path.name + ".nexus-tmp")
            tmp.write_bytes(backup.read_bytes())
            os.replace(tmp, config_path)
        backup.unlink()
        self._profile_path(game.id).unlink(missing_ok=True)
        self.audit.record("smart_graphics", "restore", game=game.id, file=str(config_path))
        return {"restored": True, "file": str(config_path)}

    @staticmethod
    def modes() -> dict:
        return MODES
