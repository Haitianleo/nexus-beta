"""NEXUS Universal Game Configuration — FASE 1: descubrir y leer.

Para cada juego de la biblioteca investiga, sin modificar nada, cuatro métodos
de optimización, cada uno con su propio estado:

1. Archivos de ajustes del juego (motor, ubicaciones, formatos, catálogo).
2. Perfil del controlador NVIDIA para ese juego.
3. Preferencias gráficas de Windows para ese juego.
4. Lo que solo se puede cambiar desde el menú del juego.

Además diagnostica qué limita al juego con lo medido al jugar. FASE 2: escritura segura, un
cambio cada vez y siempre reversible:

- Archivos del juego: experimento de un solo ajuste que el verificador da por
  bueno solo cuando el juego se abrió, se cerró y conservó el valor.
- Controlador NVIDIA: lista cerrada de ajustes en el perfil propio del juego.
- Windows: la tarjeta gráfica preferida del juego.

De cada cambio se guarda cómo estaba antes, y todo se restaura desde aquí.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from nexus_agent.core import readonly
from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleHealth, ModuleState, NexusModule

from .coach import Coach
from .runtime import Monitor
from . import menu_learning, presets, schema, trial_history
from . import catalog, detector, diagnosis, discovery, engine_ini, engines, formats, guide, locks, optimizer, research, steam_launch, ue_exe, ue_pak, ue_save, ue_settings_save, verifier, windows_prefs
from . import quality, adaptive, doors, gameintel, gpu_driver, pcfit, priority, registry_store, risk, scales, sheets, steam_appinfo
from .gpu_driver import DriverError
from .knowledge import KnowledgeBase
from .nvidia import NvidiaError, NvidiaProfiles

# Indicio de prueba de rendimiento integrada en el juego (no los resultados que el
# propio juego guarda de su comprobación de hardware, tipo LastGPUBenchmark…).
# Bajones: si el 1 % más bajo queda por debajo de esta parte de la media, los FPS se consideran inestables.
UNSTABLE_RATIO = 0.6
FPS_TARGET_MIN, FPS_TARGET_MAX = 30, 500
OPTIMIZE_MODES = {"auto": "AUTO AI", "max_fps": "MAX FPS", "balanced": "BALANCED", "ultra": "ULTRA QUALITY"}
WRITABLE_NVIDIA = ("power_mode", "max_frame_rate", "vsync", "prerender_limit", "texture_filtering",
                   "threaded_optimization", "shader_cache_size")
GPU_CARDS_TTL = 30.0              # segundos: cada cuánto se vuelve a preguntar a Windows qué tarjetas hay
# «Modo partida» (AMD): si NEXUS puso los ajustes al abrir el juego y el juego no llega a verse abierto en
# este tiempo, se quitan; y si no se pudieron quitar, cada cuánto se vuelve a intentar.
SESSION_LAUNCH_GRACE = 180.0
SESSION_RETRY = 60.0
BENCHMARK_HINT = re.compile(r"^(?!last).*benchmark", re.I)
# Juegos con antitrampas: Engine.ini puede cambiar lo que el menú no deja (niebla, hierba…) y en un juego
# online eso puede verse como trampa. Por eso necesita un permiso aparte del del archivo de ajustes.
ENGINE_BLOCKED = "El juego usa {}: su Engine.ini solo se cambia con tu permiso aparte para Engine.ini."
# Un juego puede pasar a estar marcado con antitrampas cuando NEXUS ya le había cambiado algo (una lista
# nueva, un controlador del sistema, una actualización del juego). Nada se deshace solo.
ANTICHEAT_KEPT = ("NEXUS ha sabido que este juego usa {}. Lo que ya había cambiado en {} se queda como está: no se "
                  "deshace nada solo. Para cualquier cambio nuevo en sus archivos hace falta tu permiso, y "
                  "«Restaurar todo» lo devuelve todo a como estaba cuando quieras.")
GUIDE_PAUSED = ("La guía de ajustes está en pausa: NEXUS ha sabido que este juego usa {} y no cambia nada más en "
                "sus archivos sin tu permiso. Lo que estaba en prueba se queda como está; «Detener guía» lo "
                "devuelve a como estaba.")


def _replace_state(tmp, path):
    # Windows scanners sometimes keep a just-written state file open briefly.
    for delay in (0.02, 0.05, 0.1, 0.2, None):
        try:
            tmp.replace(path)
            break
        except PermissionError as exc:
            if delay is None or getattr(exc, "winerror", None) not in (5, 32):
                raise
            time.sleep(delay)


class ConfigError(Exception):
    """Un cambio que no se puede hacer, con el motivo para mostrarlo."""


# Archivos y secciones de Unreal donde lo que hay son variables del motor, no opciones del menú.
ENGINE_LEVEL_FILES = {"engine.ini", "scalability.ini", "game.ini", "deviceprofiles.ini"}
ENGINE_LEVEL_SECTIONS = {"systemsettings", "consolevariables", "/script/engine.renderersettings"}


def _operation(label: str, background: bool = False):
    """Marca una operación que cambia algo: el cierre ordenado espera a que termine y, con NEXUS cerrándose, no
    empieza (las de segundo plano se saltan en silencio; las pedidas por la persona lo dicen)."""
    import functools

    def wrap(method):
        @functools.wraps(method)
        def run(self, *args, **kwargs):
            from nexus_agent.core import lifecycle
            reason = lifecycle.current().blocked()
            if reason:
                if background:
                    return None
                raise ConfigError(reason)
            with self._ops_lock:
                self._ops.append(label)
            try:
                return method(self, *args, **kwargs)
            finally:
                with self._ops_lock:
                    self._ops.remove(label)
        return run
    return wrap


def _read_hardware() -> dict:
    from nexus_agent.modules.pc_control import hardware
    return hardware.inventory()


def _locked(method):
    """Una sola operación que escribe a la vez por servicio: comprobar el permiso y escribir van juntos, y dos
    peticiones a la vez (p. ej. «Optimizar» mientras AUTO AI actúa al cerrar el juego) no se pisan."""
    import functools

    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return run


class RiskConsentRequired(ConfigError):
    """Una modificación con aviso de riesgo (UNKNOWN, WARNING) que la persona aún no ha aceptado, o RESTRICTED."""

    def __init__(self, assessment: dict) -> None:
        self.assessment = assessment
        if assessment["level"] == "RESTRICTED":
            super().__init__(f"{assessment['name']}: hay evidencia de que el desarrollador de este juego prohíbe esta "
                             "modificación. NEXUS no la aplica.")
        else:
            super().__init__(f"{assessment['name']}: antes de aplicarla tienes que leer y aceptar su aviso de riesgo "
                             f"({assessment['level_name']}).")


class DriverRejected(ConfigError):
    """El controlador de la gráfica no aceptó un cambio (y NEXUS lo dejó como estaba)."""


def _same_value(seen, expected) -> bool:
    try:
        return float(seen) == float(expected)
    except (TypeError, ValueError):
        return str(seen) == str(expected)


class EngineVarRequest(BaseModel):
    cvar: str
    value: str
    confirm: bool = False
    accept_risk: bool = False    # la persona leyó y aceptó el aviso de riesgo de esta variable


class MenuReading(BaseModel):
    rows: list[tuple[str, str]]
    confirm: bool = False
    clear: bool = False


class LibraryAutoRequest(BaseModel):
    goal: str | None = None
    enabled: bool
    confirm: bool = False


class LearningRequest(BaseModel):
    enabled: bool


class LearningEraseRequest(BaseModel):
    game_id: str = ""            # vacío: todo lo aprendido
    confirm: bool = False


class RiskCheckRequest(BaseModel):
    section: str | None = None
    cvar: str
    value: str
    file: str = ""               # si es un ajuste de un archivo del juego (experimento), cuál


class RiskConsentRequest(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=500)   # modificaciones cuyo aviso acepta o retira
    accept: bool = True
    confirm: bool = False


class ExperimentRequest(BaseModel):
    section: str | None = None
    key: str
    value: str
    file: str = ""                # si el ajuste está en más de un archivo, en cuál probarlo
    confirm: bool = False
    anticheat_ack: bool = False   # confirmación expresa para un juego con antitrampas
    accept_risk: bool = False     # la persona aceptó el aviso de riesgo de este cambio (si lo necesita)


class NvidiaRequest(BaseModel):
    key: str
    value: int
    confirm: bool = False


class NvidiaRestoreRequest(BaseModel):
    key: str | None = None        # None = todos los ajustes cambiados por NEXUS en este juego


class GpuDriverRequest(BaseModel):
    key: str = Field(min_length=2, max_length=40)       # ajuste del controlador de la gráfica (NVIDIA, AMD o Intel)
    value: int
    confirm: bool = False


class GpuDriverRestoreRequest(BaseModel):
    key: str | None = Field(default=None, max_length=40)   # None = todo lo cambiado en el controlador para este juego


class LearnRequest(BaseModel):
    option: str = ""
    value: str = ""


class LabRequest(BaseModel):
    action: Literal["start", "stop"]
    session: str = Field(default="", max_length=32)
    target: int = Field(default=60, ge=30, le=240, strict=True)
    confirm: bool = Field(default=False, strict=True)


class CoachRequest(BaseModel):
    action: Literal["measure", "suggest", "close", "live", "keep", "undo"]
    goal: Literal["auto", "max_fps", "balanced", "ultra"] = "auto"
    confirm: bool = False


class OptimizeRequest(BaseModel):
    coached: bool = False
    mode: str = "auto"
    confirm: bool = False


class AllowRequest(BaseModel):
    allow: bool
    confirm: bool = False
    untested: bool = False      # solo la Dev: permiso para un juego con antitrampas que no es de Unreal


class LocksRequest(BaseModel):
    categories: list[str] = Field(default_factory=list, max_length=30)


class GuideStartRequest(BaseModel):
    confirm: bool = False


class GuideApplyRequest(BaseModel):
    ids: list[str] = []          # pasos de la guía que la persona marcó
    confirm: bool = False


class FpsTargetRequest(BaseModel):
    fps: int | None = None       # None = quitar el objetivo propio y usar los Hz de la pantalla
    enabled: bool = True         # interruptor: apagado, NEXUS no limita los FPS de este juego


class AutoRequest(BaseModel):
    confirm: bool = False
    goal: str = "auto"            # hasta dónde llega AUTO AI: auto, max_fps, balanced o ultra


class ConfigFileRequest(BaseModel):
    path: str = Field(min_length=3, max_length=1024)   # archivo de ajustes elegido a mano


class WindowsRequest(BaseModel):
    gpu_preference: int
    confirm: bool = False


class WindowsSettingRequest(BaseModel):
    key: str = Field(min_length=3, max_length=40)       # SwapEffectUpgradeEnable, VRROptimizeEnable o AutoHDREnable
    value: Literal["0", "1"]
    confirm: bool = False


ENGINE_FORCED = ("Este juego fuerza sus ajustes desde dentro: NEXUS probó un cambio de efecto evidente de todas las "
                 "formas que conoce y el juego no obedeció ninguna. AUTO AI no insiste por ahí.")
# Juegos de la Xbox app, PC Game Pass y Microsoft Store: sus ejecutables van cifrados en disco.
STORE_PROTECTED_EXE = ("El ejecutable de este juego lo protege la tienda (Xbox o Microsoft Store): NEXUS no puede "
                       "leer en él las variables del motor, y no intenta descifrarlo.")


class GameConfigService:
    def __init__(self, library, data_dir: Path, history=lambda game_id: [], locations=None,
                 nvidia=None, windows=windows_prefs.read, registry=discovery.unity_registry,
                 audit=None, windows_writer=None, graphics=None, pak_decoder=None,
                 gpu_drivers=None, gpu_adapters=None, clock=None, hardware=None) -> None:
        self.library = library
        self.root = Path(data_dir) / "game_config"
        self.knowledge = KnowledgeBase(data_dir)
        self._raw_history = history
        self._history = self._clean_history
        self._locations = locations or discovery.Locations()
        self.detector = detector.Detector(data_dir, self._locations, registry=registry)
        self._nvidia = nvidia if nvidia is not None else NvidiaProfiles()
        # Controladores de AMD e Intel (el de NVIDIA es self._nvidia) y las tarjetas que ve Windows. Quien
        # inyecta el de NVIDIA (las pruebas) es dueño del hardware: sin más, no se consulta nada real.
        injected = nvidia is not None
        self._gpu_adapters = gpu_adapters if gpu_adapters is not None else (
            (lambda: []) if injected else gpu_driver.real_adapters)
        self._gpu_drivers = gpu_drivers if gpu_drivers is not None else (
            {} if injected else gpu_driver.real_drivers(data_dir, self._gpu_adapters))
        self._gpu_cards: tuple[float, list] | None = None
        self._live_files = {}
        self._session_error = ""
        self._clock = clock or time.time
        self._windows = windows
        self._registry = registry
        self._audit = audit
        self._pak_decoder = pak_decoder  # descompresor de bloques Oodle (nexus-ooz); None = buscar el instalado
        self._graphics = graphics       # Smart Graphics: plan, aplicar y restaurar el archivo del juego
        # (fijar preferencia, restaurar entrada): inyectables en las pruebas
        writer = windows_writer or (windows_prefs.set_gpu_preference, windows_prefs.restore_entry,
                                    windows_prefs.set_values, windows_prefs.restore_value)
        self._windows_writer = tuple(writer[:2])
        # (cambiar claves de la cadena, devolver una clave a su valor): las otras opciones de Windows por
        # juego. Si quien inyecta el registro no las trae, esas opciones no se ofrecen (nunca el registro real).
        self._windows_values, self._windows_restore_value = (writer[2], writer[3]) if len(writer) >= 4 else (None, None)
        self._data_dir = Path(data_dir)
        self.notebook = research.Notebook(data_dir)
        self._session_floor = {}
        self._lock = threading.RLock()   # reentrante: AUTO AI llama a pasos que también lo usan
        self._ops: list[str] = []         # operaciones que escriben, en curso (las ve el cierre ordenado)
        self._ops_lock = threading.Lock()
        self._hardware = hardware or _read_hardware
        self.profiles = adaptive.ProfileStore(self.root)
        self.coach = Coach(self, ConfigError)
        if graphics is not None:
            graphics.quality_floor = self._quality_floor
            graphics.locked_key = self.is_locked_key    # «No tocar»: Smart Graphics tampoco lo cambia
            graphics.fps_target = self._fps_limit        # el objetivo de FPS es el límite que se escribe

    # ---- cambios aplicados por NEXUS (para poder deshacerlos)

    def _changes_path(self, game_id: str) -> Path:
        return self.root / "changes" / (re.sub(r"[^A-Za-z0-9_.-]", "_", game_id) + ".json")

    def _changes(self, game_id: str) -> dict:
        try:
            return json.loads(self._changes_path(game_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"nvidia": {}, "windows": None, "experiment": None}

    def _save_changes(self, game_id: str, data: dict) -> None:
        if readonly.blocked("changes.save"):
            return
        path = self._changes_path(game_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        _replace_state(tmp, path)

    def _backup_for(self, game_id, path, changes=None):
        """Dos archivos video.json en carpetas distintas requieren originales distintos."""
        folder = self._data_dir / "graphics" / "backups" / game_id
        if changes is None:
            changes = self._changes(game_id)
        names = changes.get("file_backups") or {}
        for name, source in names.items():
            if Path(source) == path and Path(name).name == name:
                return folder / name
        used = {name.casefold() for name in names}
        name = path.name
        index = 1
        while name.casefold() in used:
            index += 1
            name = f"{index}-{path.name}"
        return folder / name

    def _remember_backup(self, game_id: str, backup: Path, original: Path) -> None:
        """Apunta de qué archivo es cada copia de seguridad, para poder devolverla a su sitio."""
        changes = self._changes(game_id)
        changes.setdefault("file_backups", {})[backup.name] = str(original)
        self._save_changes(game_id, changes)

    # ---- variables del motor en el Engine.ini de usuario (Unreal)

    def _engine_overrides(self, game, report: dict, changes: dict) -> list[dict]:
        """Lo que se sabe hacer en este juego por Engine.ini, con su estado real ahora mismo."""
        if report.get("anticheat") and not changes.get("allow_engine_ini"):
            return []                        # juego con antitrampas: Engine.ini solo con su permiso aparte
        known = self.knowledge.for_game(game.id, report.get("engine") or {}).get("engine_overrides", [])
        locked = set(changes.get("locked") or [])
        known = [item for item in known if item.get("category") not in locked]     # «No tocar»
        path = self._engine_path(game, report) if known else None
        if path is None:
            return []
        applied = changes.get("engine_ini") or {}
        result = []
        for item in known:
            mine = (applied.get("items") or {}).get(item["id"]) or {}
            state = "VERIFICADO" if mine.get("verified") else "ACEPTADO" if mine.get("accepted") else "MODIFICABLE"
            result.append({**item, "path": str(path), "active": engine_ini.has(path, item["cvars"], doors.SECTIONS[self._engine_door(game.id)]), "state": state})
        return result

    def _check_engine(self, game, report: dict, changes: dict) -> None:
        """Tras jugar y cerrar: ¿obedeció el juego lo escrito en Engine.ini? ¿cambiaron los FPS?"""
        applied = changes.get("engine_ini") or {}
        pending = {k: v for k, v in (applied.get("items") or {}).items() if not v.get("checked")}
        if not pending or self._running(game.id) or readonly.active():   # una lectura no mide ni decide: lo hace el bucle
            return
        rows = [r for r in self._history(game.id) if r.get("ts", "") > applied["written_at"]]
        if not rows:
            return
        known = {i["id"]: i for i in
                 self.knowledge.for_game(game.id, report.get("engine") or {}).get("engine_overrides", [])}
        after = verifier.fps_stats(rows, minimum=verifier.QUICK_SAMPLES)
        before = applied.get("baseline") or {}
        learned = self.knowledge.learned(game.id)
        verdict = verifier.compare(before, after)
        concluded = {}
        for key, mine in pending.items():
            if mine.get("test") and verdict == verifier.UNCLEAR and before.get("enough"):
                # Todavía no está claro: no se decide a ciegas, se sigue midiendo en la próxima partida.
                name = ue_exe.described(mine["cvar"], mine["value"])
                if not after["samples"]:          # nada de juego real (solo cargas, menús o Alt+Tab)
                    mine["waiting"] = f"{name}: juega una partida para que NEXUS pueda medir este cambio."
                elif not after["enough"]:
                    mine["waiting"] = (f"{name}: la partida fue muy corta para medirlo; "
                                       "juega un poco más y NEXUS lo medirá al cerrar el juego.")
                else:
                    mine["waiting"] = (f"{name}: con {after['samples']} muestras la diferencia "
                                       "todavía no es clara; NEXUS sigue midiendo en tu próxima partida.")
                continue
            concluded[key] = mine
            mine.pop("waiting", None)
            mine["verdict"] = verdict
            if mine.get("test"):
                # Variable probada a mano: solo se puede confirmar si el propio juego la escribe en su archivo.
                label, expected = mine["cvar"], mine["value"]
                seen = next((x["value"] for x in report["settings"]
                             if x["key"].lower() == label.lower() and x.get("format") == "ini"
                             and Path(x["file"]).name.lower() != "engine.ini"), None)   # lo escrito por NEXUS no prueba nada
                confirmable = seen is not None
            else:
                rule = (known.get(key) or {}).get("accept_when")
                if not rule:
                    continue                   # sin forma de saber si el juego obedeció: no se afirma nada
                label, expected = rule["key"], rule["value"]
                seen = next((x["value"] for x in report["settings"] if x["key"] == rule["key"]
                             and Path(x["file"]).name.lower() == rule["file"].lower()), None)
                confirmable = True
            delta = None
            if before.get("enough") and after["enough"]:
                delta = round(after["fps_avg"] - before["fps_avg"], 1)
            accepted = (_same_value(seen, expected) if confirmable else None)
            mine.update(checked=True, accepted=accepted, fps_before=before.get("fps_avg"),
                        fps_after=after["fps_avg"], fps_delta=delta,
                        low_before=before.get("fps_1pct_low_avg"), low_after=after.get("fps_1pct_low_avg"),
                        before_measure=pcfit.measure([r for r in self._history(game.id)
                                                      if r.get("ts", "") <= applied["written_at"]][-120:]),
                        after_measure=pcfit.measure(rows))
            mine["evaluation"] = verifier.evaluate_change(before, after, applied.get("original"))
            mine["verified"] = bool(accepted and mine["evaluation"]["positive"])
            fps = (f"FPS: {before['fps_avg']} antes, {after['fps_avg']} después." if delta is not None
                   else "FPS: sin medición suficiente antes y después.")
            mine["message"] = (
                (f"El juego obedeció su Engine.ini: lo confirma su propio archivo ({label}={seen}). " if accepted
                 else f"El juego no obedeció su Engine.ini: su propio archivo no lo tiene ({label}={seen}). " if confirmable
                 else f"{ue_exe.described(label, expected)}: el juego no deja escrito este valor en ningún archivo, "
                      "así que no se puede confirmar que obedeció; solo vale la medición. ") + fps)
            if mine.get("test"):
                learned.setdefault("engine_tests", []).append({
                    "cvar": label, "value": expected, "accepted": accepted, "fps_before": before.get("fps_avg"),
                    "fps_after": after["fps_avg"], "fps_delta": delta,
                    "at": datetime.now(timezone.utc).isoformat(), "message": mine["message"]})
        changes.setdefault("news", []).extend(v["message"] for v in concluded.values() if v.get("message"))
        self.knowledge.save(game.id, learned)
        self._save_changes(game.id, changes)
        if concluded:
            self._record("engine_ini.checked", game=game.id,
                         items={k: v.get("accepted") for k, v in concluded.items()}, verdict=verdict)

    # ---- descubrir las variables del motor en el ejecutable y probarlas una a una

    def engine_vars(self, game_id: str) -> dict:
        """Variables de consola que el juego lleva en su ejecutable (solo lectura) y lo probado hasta ahora."""
        game = self._game(game_id)
        report = self.report(game.id)
        tests = self.knowledge.learned(game.id).get("engine_tests", [])
        base = {"available": False, "tests": tests, "pending": [], "engine_ini": {},
                "note": "Solo lectura: NEXUS lee nombres del ejecutable; no lo modifica ni lo desensambla."}
        if (report.get("engine") or {}).get("name") != "Unreal Engine":
            return {**base, "message": "Este método solo vale para juegos de Unreal Engine."}
        exe = ue_exe.main_executable(self._executables(game))
        if exe is None:
            return {**base, "message": "NEXUS no encontró el ejecutable del juego."}
        cache = self.root / "exe_vars" / (re.sub(r"[^A-Za-z0-9_.-]", "_", game.id) + ".json")
        stamp = [str(exe), exe.stat().st_size, int(exe.stat().st_mtime)]
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        if saved.get("stamp") != stamp:
            try:
                names = ue_exe.scan(exe)
            except (OSError, ValueError) as exc:
                if getattr(game, "launcher", "") == "xbox":
                    return {**base, "message": STORE_PROTECTED_EXE}
                return {**base, "message": f"No se pudo leer el ejecutable: {exc}"}
            saved = {"stamp": stamp, "names": names}
            if not readonly.active():                 # en una lectura se usa lo leído y no se guarda
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(saved), encoding="utf-8")
                self._record("engine_vars.scan", game=game.id, total=len(names))
        summary = ue_exe.summarize(saved["names"])
        path = self._engine_path(game, report)
        applied = (self._changes(game.id).get("engine_ini") or {}).get("items") or {}
        anticheat = game.anticheat()
        blocked = bool(anticheat) and not self.engine_writes_allowed(game.id)
        return {**base, **summary, "available": bool(saved["names"]), "exe": exe.name,
                "can_write": path is not None and not blocked,
                "blocked": ENGINE_BLOCKED.format(anticheat) if blocked else "",
                "engine_ini": engine_ini.read(path, doors.SECTIONS[self._engine_door(game.id)]) if path else {},
                "pending": [{"cvar": v["cvar"], "value": v["value"]} for v in applied.values()
                            if v.get("test") and not v.get("checked")],
                "message": (f"NEXUS encontró {summary['total']} variables del motor en {exe.name}, "
                            f"{len(summary['custom'])} propias de este juego." if saved["names"]
                            else STORE_PROTECTED_EXE if getattr(game, "launcher", "") == "xbox"
                            else "El ejecutable no deja ver nombres de variables (puede estar empaquetado).")}

    # ---- prueba de puertas (0.43): por dónde le entra a este juego una variable del motor (doors.py)

    def _clean_history(self, game_id: str) -> list[dict]:
        """Lo medido jugando, sin las partidas de la prueba de puertas (iban a media resolución)."""
        rows = self._raw_history(game_id)
        windows = self._changes(game_id).get("door_windows") or []
        if not windows:
            return rows
        return [r for r in rows if not any(start < r.get("ts", "") <= end for start, end in windows)]

    def _engine_door(self, game_id: str) -> str:
        door = (self.knowledge.learned(game_id).get("engine_door") or {}).get("id")
        return door if door in doors.ORDER else doors.SYSTEM

    def _engine_target(self, game, report: dict, door: str | None = None) -> tuple[Path | None, str]:
        return doors.target(door or self._engine_door(game.id), engine_ini.path_for(report["config_files"]),
                            getattr(game, "install_dir", None), (report.get("engine") or {}).get("project"))

    def _engine_path(self, game, report: dict) -> Path | None:
        return self._engine_target(game, report)[0]

    def _engine_blank(self, game, path: Path) -> dict:
        return {**engine_ini.snapshot(path, doors.SECTIONS[self._engine_door(game.id)]), "items": {}}

    def _move_engine(self, game, changes: dict) -> None:
        """Lo que NEXUS ya tenía escrito pasa a la puerta que el juego obedece."""
        saved = changes.get("engine_ini")
        path, section = self._engine_target(game, self.report(game.id))
        if not saved or path is None:
            return
        if str(path) == saved["path"] and (saved.get("section") or engine_ini.SECTION) == section:
            return
        items = saved.get("items") or {}
        engine_ini.restore(saved)
        fresh = {**engine_ini.snapshot(path, section), "items": {}}
        for key, mine in items.items():
            cvars = mine.get("cvars") or ({mine["cvar"]: mine["value"]} if mine.get("cvar") else None)
            if cvars:
                engine_ini.write(path, cvars, fresh)
                fresh["items"][key] = mine
        changes["engine_ini"] = fresh if fresh["items"] else None

    def _door_needed(self, game, report: dict) -> tuple[str, str] | None:
        """La sonda, si a este juego le toca la prueba: Unreal, ignora su archivo y aún no se sabe su puerta."""
        learned = self.knowledge.learned(game.id)
        if learned.get("engine_door") or learned.get("engine_forced"):
            return None
        counts = report["counts"]
        if counts[catalog.MODIFIABLE] + counts[catalog.ACCEPTED] + counts[catalog.VERIFIED]:
            return None
        found = self.engine_vars(game.id)
        if not found.get("available") or not found.get("can_write"):
            return None
        return doors.probe(self._exe_names(game))

    def _door_drop(self, game, changes: dict) -> bool:
        """Quita la sonda si está puesta. True si había una."""
        test = changes.get("door_test")
        if not test:
            return False
        engine_ini.restore(test["saved"])
        changes["door_test"] = None
        return True

    def _door_write(self, game, report: dict, changes: dict, test: dict, result: dict) -> str | None:
        """Pone la sonda por la siguiente puerta que exista. Sin puertas: el juego fuerza sus ajustes."""
        cvar, value = test["cvar"], test["value"]
        while test["index"] < len(doors.ORDER):
            door = doors.ORDER[test["index"]]
            path, section = self._engine_target(game, report, door)
            if path is not None:
                try:
                    saved = engine_ini.snapshot(path, section)
                    engine_ini.write(path, {cvar: value}, saved)
                except OSError as exc:
                    test["tried"].append({"door": door, "verdict": "no se pudo escribir", "error": str(exc)})
                else:
                    test.update(door=door, saved=saved, written_at=datetime.now(timezone.utc).isoformat())
                    changes["door_test"] = test
                    self._save_changes(game.id, changes)
                    self._record("engine_door.try", game=game.id, door=door, cvar=cvar, value=value)
                    result["door"] = {"door": door, "name": doors.NAMES[door], "cvar": cvar, "value": value}
                    return ("Prueba de puertas: NEXUS está probando otra forma de aplicar los ajustes en este juego "
                            f"({self._door_try(door)}) (técnico: {ue_exe.described(cvar, value)} por "
                            f"{doors.NAMES[door]}). Abre el juego, juega un par de minutos y ciérralo: en esa partida "
                            "la imagen se verá borrosa. Al cerrar, NEXUS mide y lo quita sola.")
            else:
                test["tried"].append({"door": door, "verdict": "no existe en este juego"})
            test.update(index=test["index"] + 1, repeat=False)
        learned = self.knowledge.learned(game.id)
        day = datetime.now(timezone.utc).strftime("%d-%m-%Y")
        learned["engine_forced"] = (f"Comprobado el {day}: NEXUS probó {ue_exe.described(cvar, value)} de todas las "
                                    "formas que conoce y el juego no obedeció ninguna.")
        learned["engine_doors_tried"] = test["tried"]
        self.knowledge.save(game.id, learned)
        changes["door_test"] = None
        self._save_changes(game.id, changes)
        self._record("engine_door.forced", game=game.id, tried=[t["door"] for t in test["tried"]])
        return ENGINE_FORCED

    @staticmethod
    def _door_try(door: str) -> str:
        """«intento 2 de 3»: lo que ve todo el mundo. El nombre de la puerta va aparte, como dato técnico."""
        return f"intento {doors.ORDER.index(door) + 1} de {len(doors.ORDER)}"

    def _door_pending(self, game, report: dict, goal: str) -> bool:
        """¿La próxima vez que AUTO AI siga en este juego hará la prueba de puertas (imagen borrosa una partida)?"""
        try:
            if goal == "ultra" or self._changes(game.id).get("door_test"):
                return False
            if not verifier.fps_stats(self._history(game.id)[-120:])["enough"]:
                return False                                   # antes hace falta una partida de referencia
            return self._door_needed(game, report) is not None
        except (ConfigError, OSError, KeyError):
            return False

    def _door_step(self, game, report: dict, goal: str, stats: dict, result: dict) -> str | None:
        """Un paso de la prueba de puertas. Devuelve el mensaje si AUTO AI tiene que esperar; None si sigue."""
        changes = self._changes(game.id)
        test = changes.get("door_test")
        if not test:
            probe = None if goal == "ultra" or not stats["enough"] else self._door_needed(game, report)
            if probe is None:
                return None
            assessment = self._assess_cvars(game, {probe[0]: probe[1]}, risk.cvar_id(probe[0], probe[1]),
                                            ue_exe.described(probe[0], probe[1]))
            if not risk.may_apply(changes.get("risk_consent") or {}, assessment):
                if assessment["level"] == risk.RESTRICTED:
                    return None
                result["risk_waiting"] = [assessment]
                return ("La prueba de puertas espera a que aceptes su aviso de riesgo: durante una partida pone la "
                        "imagen a media resolución para ver si el juego obedece.")
            gpu = pcfit.measure(verifier._playing(self._history(game.id)[-120:])).get("gpu_percent")
            test = {"cvar": probe[0], "value": probe[1], "baseline": {"fps": stats["fps_avg"], "gpu": gpu},
                    "tried": [], "index": 0, "repeat": False}
            return self._door_write(game, report, changes, test, result)
        rows = [r for r in self._raw_history(game.id) if r.get("ts", "") > test["written_at"]]
        after = verifier.fps_stats(rows)
        name, attempt = doors.NAMES[test["door"]], self._door_try(test["door"])
        if not after["enough"]:
            return (f"Prueba de puertas en marcha ({attempt}) (técnico: {name}). Abre el juego, juega un par de "
                    "minutos y ciérralo: en esa partida la imagen se verá borrosa. Al cerrar, NEXUS mide y lo quita "
                    "sola.")
        measured = {"fps": after["fps_avg"], "gpu": pcfit.measure(verifier._playing(rows)).get("gpu_percent")}
        engine_ini.restore(test["saved"])                          # la sonda, fuera: el archivo vuelve a como estaba
        end = max(datetime.now(timezone.utc).isoformat(), max(r.get("ts", "") for r in rows))
        changes.setdefault("door_windows", []).append([test["written_at"], end])
        outcome = doors.verdict(test["baseline"], measured)
        test["tried"].append({"door": test["door"], "verdict": outcome, "fps_before": test["baseline"]["fps"],
                              "fps_after": measured["fps"], "gpu_before": test["baseline"]["gpu"],
                              "gpu_after": measured["gpu"]})
        self._record("engine_door.result", game=game.id, door=test["door"], verdict=outcome,
                     fps_before=test["baseline"]["fps"], fps_after=measured["fps"])
        if outcome == doors.OBEYED:
            learned = self.knowledge.learned(game.id)
            learned["engine_door"] = {"id": test["door"], "name": name, "at": datetime.now(timezone.utc).isoformat(),
                                      "probe": f"{test['cvar']}={test['value']}",
                                      "fps_before": test["baseline"]["fps"], "fps_after": measured["fps"]}
            learned["engine_doors_tried"] = test["tried"]
            self.knowledge.save(game.id, learned)
            changes["door_test"] = None
            self._move_engine(game, changes)
            self._save_changes(game.id, changes)
            result["decisions"].append(
                f"Prueba de puertas: el {attempt} funcionó ({test['baseline']['fps']} → {measured['fps']} FPS con la "
                f"prueba puesta) (técnico: el juego obedece por {name}). La prueba ya está quitada; AUTO AI aplica "
                "los ajustes de esa forma desde ahora.")
            return None
        result["decisions"].append(
            f"Prueba de puertas: el {attempt} no funcionó, el juego no obedeció ({test['baseline']['fps']} → "
            f"{measured['fps']} FPS) (técnico: {name})."
            if outcome == doors.IGNORED or test.get("repeat") else
            f"Prueba de puertas: el {attempt} salió dudoso ({test['baseline']['fps']} → {measured['fps']} FPS) "
            f"(técnico: {name}); se repite una vez.")
        if outcome == doors.UNCLEAR and not test.get("repeat"):
            test["repeat"] = True
        else:
            test.update(index=test["index"] + 1, repeat=False)
        return self._door_write(game, report, changes, test, result)

    @_operation("Probando un ajuste del juego")
    @_locked
    def engine_try(self, game_id: str, cvar: str, value: str, accept_risk: bool = False) -> dict:
        """Prueba UNA variable del motor por Engine.ini. Con copia; se mide al abrir y cerrar el juego."""
        game = self._game(game_id)
        value = value.strip()
        if not ue_exe.VALUE.match(value):
            raise ConfigError("El valor tiene que ser un número.")
        found = self.engine_vars(game.id)
        names = {n.lower(): n for n in self._exe_names(game)}
        if cvar.strip().lower() not in names:
            raise ConfigError("Esa variable no está en el ejecutable de este juego.")
        cvar = names[cvar.strip().lower()]
        if self._running(game.id):
            raise ConfigError(f"Cierra {game.name} antes de probar una variable.")
        changes = self._changes(game.id)
        if changes.get("experiment"):
            raise ConfigError("Hay un experimento en marcha en este juego: termínalo o cancélalo antes.")
        if self._guide_active(changes):
            raise ConfigError("La guía de ajustes está en marcha en este juego: termínala o detenla antes.")
        if changes.get("door_test"):
            raise ConfigError("Hay una prueba de puertas en marcha: abre y cierra el juego para medirla antes.")
        if game.anticheat() and not self.engine_writes_allowed(game.id):   # el del archivo de ajustes no vale
            raise ConfigError(ENGINE_BLOCKED.format(game.anticheat()))
        assessment = self._assess_cvars(game, {cvar: value}, risk.cvar_id(cvar, value), ue_exe.described(cvar, value))
        if not risk.may_apply(changes.get("risk_consent") or {}, assessment):
            if assessment["level"] == risk.RESTRICTED or not accept_risk:
                raise RiskConsentRequired(assessment)
            self._store_consent(game, [assessment])
            changes = self._changes(game.id)
        if found["pending"]:
            raise ConfigError("Ya hay una variable en prueba: abre y cierra el juego para medirla antes de probar otra.")
        path = self._engine_path(game, self.report(game.id))
        if path is None:
            raise ConfigError("NEXUS no encontró la carpeta de configuración del juego.")
        saved = changes.get("engine_ini") or self._engine_blank(game, path)
        engine_ini.write(path, {cvar: value}, saved)
        saved["items"]["try:" + cvar.lower()] = {"name": cvar, "cvar": cvar, "value": value, "test": True}
        # Se compara con lo último jugado (la partida justo anterior), no con una mezcla de partidas viejas.
        history = self._history(game.id)
        previous = saved.get("written_at") or ""
        baseline = verifier.fps_stats([r for r in history if r.get("ts", "") > previous],
                                      minimum=verifier.QUICK_SAMPLES) if previous else {"enough": False}
        if not baseline["enough"]:
            baseline = verifier.fps_stats(history[-120:])
        saved.update(written_at=datetime.now(timezone.utc).isoformat(), baseline=baseline)
        changes["engine_ini"] = saved
        self._save_changes(game.id, changes)
        self._record("engine_vars.try", game=game.id, cvar=cvar, value=value)
        return self.engine_vars(game.id)

    def _exe_names(self, game) -> list[str]:
        cache = self.root / "exe_vars" / (re.sub(r"[^A-Za-z0-9_.-]", "_", game.id) + ".json")
        try:
            return json.loads(cache.read_text(encoding="utf-8")).get("names", [])
        except (OSError, ValueError):
            return []

    def _apply_engine(self, game, rows: list[dict], mode: str) -> str:
        changes = self._changes(game.id)
        known = {o["id"]: o for o in self._engine_overrides(game, self.report(game.id), changes)}
        path = Path(next(iter(known.values()))["path"])
        saved = changes.get("engine_ini") or self._engine_blank(game, path)
        on = [known[r["engine"]["id"]] for r in rows if r["engine"]["enable"]]
        off = [known[r["engine"]["id"]] for r in rows if not r["engine"]["enable"]]
        if off:
            # Este objetivo no las quiere: se quitan solo esas. Lo demás que NEXUS tenga ahí (por ejemplo,
            # ajustes aplicados con la guía) se queda, y lo que puso otro en el archivo, también.
            for item in off:
                saved["items"].pop(item["id"], None)
            for item in on:
                saved["items"][item["id"]] = {"name": item["name"], "cvars": dict(item["cvars"])}
            changes["engine_ini"] = saved
            self._rebuild_engine(game, changes)
            changes = self._changes(game.id)
            saved = changes.get("engine_ini") or self._engine_blank(game, path)
        else:
            for item in on:
                engine_ini.write(path, item["cvars"], saved)
                saved["items"][item["id"]] = {"name": item["name"], "cvars": dict(item["cvars"])}
        if saved["items"]:
            saved.update(written_at=datetime.now(timezone.utc).isoformat(), mode=mode,
                         baseline=verifier.fps_stats(self._history(game.id)[-120:]))
            changes["engine_ini"] = saved
        else:
            changes["engine_ini"] = None
        self._save_changes(game.id, changes)
        return "Engine.ini del juego: " + ", ".join(
            [f"{i['name']} → {i['on_text']}" for i in on] + [f"{i['name']} → {i['off_text']}" for i in off]) \
            + " (se comprobará al abrir y cerrar el juego)"

    def _write_save_rows(self, game, rows: list[dict]) -> list[str]:
        """Escribe en los guardados de ajustes (.sav) los grupos de calidad de la optimización.

        Por archivo y de una vez: se cambian en memoria solo los bytes de cada valor (mismo tamaño),
        se guarda una copia del original si aún no la hay, se escribe con un archivo temporal y se
        relee. Si algo no queda como se esperaba, el archivo vuelve a estar como antes.
        """
        if self._running(game.id):
            raise ConfigError(f"Cierra {game.name} antes de cambiar su guardado de ajustes.")
        by_file: dict[str, list[dict]] = {}
        for row in rows:
            by_file.setdefault(row["file"]["path"], []).append(row["file"])
        names = []
        for name, items in by_file.items():
            path = Path(name)
            if not self._locations.is_user_path(path) or path.suffix.lower() != ".sav":
                raise ConfigError(f"{path.name} no está en las carpetas de ajustes del jugador: no se toca.")
            original = path.read_bytes()
            if ue_settings_save.classify(path.name, original)["status"] != "settings":
                raise ConfigError(f"{path.name} ya no parece un guardado de ajustes: no se toca.")
            data = original
            for item in items:
                data, _ = ue_save.set_value(data, item["section"], item["key"], item["target"])
            backup = self._backup_for(game.id, path)
            if not backup.is_file():                 # solo el original: no se pisa con estados intermedios
                backup.parent.mkdir(parents=True, exist_ok=True)
                backup.write_bytes(original)
            self._remember_backup(game.id, backup, path)
            tmp = path.with_name(path.name + ".nexus-tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
            now = path.read_bytes()
            if any(ue_save.get_value(now, i["section"], i["key"]) != i["target"] for i in items):
                path.write_bytes(original)
                raise ConfigError(f"{path.name} no quedó como se esperaba: se ha dejado como estaba.")
            self._record("save_settings.write", game=game.id, file=path.name,
                         keys=[f"{i['key']}={i['before']}→{i['target']}" for i in items])
            names.append(re.sub(r"\d{10,}", "…", path.name))   # sin identificadores de cuenta
        return names

    def _restore_graphics(self, game):
        if self._changes(game.id).get("coach_files"):
            return self._graphics.restore(game.id, merge=lambda path, backup: self.coach.restore_keys(game, path, backup))
        return self._graphics.restore(game.id)

    def _restore_other_backups(self, game) -> list[str]:
        """Devuelve a su sitio las copias que no son el INI estándar (ese lo restaura Smart Graphics)."""
        changes = self._changes(game.id)
        folder = self._data_dir / "graphics" / "backups" / game.id
        restored = []
        for name, original in list(changes.get("file_backups", {}).items()):
            backup = folder / name
            if not backup.is_file() or name.lower() == "gameusersettings.ini":
                continue
            target = Path(original)
            if registry_store.is_registry(original):
                # Preferencias de Unity: la copia es la lista de valores de la clave; cada uno vuelve a lo que era.
                try:
                    registry_store.restore(backup, original)
                except registry_store.RegistryError as exc:
                    self._save_changes(game.id, changes)
                    raise OSError(str(exc))                  # la copia se queda: quien llama lo cuenta como problema
                backup.unlink()
                restored.append(f"{target.name} (registro)")
                changes["file_backups"].pop(name, None)
                continue
            if not self.coach.restore_keys(game, target, backup):
                tmp = target.with_name(target.name + ".nexus-tmp")
                tmp.write_bytes(backup.read_bytes())
                tmp.replace(target)
            backup.unlink()
            restored.append(target.name)
            changes["file_backups"].pop(name, None)
        self._save_changes(game.id, changes)
        return restored

    # ---- permiso del dueño para juegos con antitrampas

    def file_writes_allowed(self, game_id: str) -> bool:
        """¿Autorizó el usuario a cambiar el archivo de AJUSTES de este juego aunque use antitrampas?

        Solo abre el archivo de ajustes del jugador (el que el propio juego escribe). Nunca
        ejecutables, memoria, paquetes ni nada del antitrampas.
        """
        return bool(self._changes(game_id).get("allow_settings_file"))

    def _file_permission_untested(self, game) -> bool:
        """Juego con antitrampas que no es de Unreal: escribir en su archivo solo está probado en simulado (0.43)."""
        if not game.anticheat():
            return False
        return (engines.detect_engine(game.install_dir) or {}).get("name") != "Unreal Engine"

    def allow_file_writes(self, game_id: str, allow: bool, untested: bool = False) -> dict:
        game = self._game(game_id)
        restored = []
        if allow and not untested and self._file_permission_untested(game):
            raise ConfigError(f"En esta versión NEXUS no cambia el archivo de ajustes de {game.name}: en juegos con "
                              "antitrampas que no son de Unreal todavía no está probado con el juego real.")
        if not allow and game.anticheat() and self._changes(game.id).get("allow_settings_file"):
            # Al quitar el permiso, lo cambiado con él vuelve a como estaba (las mismas copias que «Restaurar todo»).
            if self._running(game.id):
                raise ConfigError(f"Cierra {game.name} antes de retirar el permiso.")
            if self._graphics is not None and self._restore_graphics(game).get("restored"):
                restored.append("Archivo de ajustes del juego")
            restored += [f"Guardado de ajustes del juego ({name})" for name in self._restore_other_backups(game)]
        changes = self._changes(game.id)
        changes["allow_settings_file"] = bool(allow)
        # Un permiso dado en una versión anterior no vale para estos juegos: hace falta este, que solo da la Dev.
        changes["allow_untested_file"] = bool(allow and untested)
        if not allow and changes.get("coach"):
            changes["coach"] = {"mode": "suggest", "status": "cancelled"}
            if (changes.get("batch") or {}).get("managed"):
                changes["batch"] = None
        self._save_changes(game.id, changes)
        self._record("anticheat.allow_settings_file", game=game.id, allow=bool(allow), anticheat=game.anticheat(),
                     restored=restored)
        return {**self.analyze(game.id), "restored": restored}

    def engine_writes_allowed(self, game_id: str) -> bool:
        """¿Autorizó el usuario, con un permiso aparte, a cambiar el Engine.ini de este juego con antitrampas?

        Va separado del permiso del archivo de ajustes porque Engine.ini puede cambiar lo que el menú no
        deja, y en un juego online eso puede verse como trampa. La decisión es del jugador.
        """
        return bool(self._changes(game_id).get("allow_engine_ini"))

    def allow_engine_writes(self, game_id: str, allow: bool) -> dict:
        game = self._game(game_id)
        changes = self._changes(game.id)
        restored = False
        if not allow and game.anticheat():
            if self._running(game.id):
                raise ConfigError(f"Cierra {game.name} antes de retirar el permiso para Engine.ini.")
            if self._guide_active(changes) and changes["guide"].get("route") == guide.ENGINE:
                self.guide_stop(game.id)                 # lo que estaba en prueba vuelve a como estaba
                changes = self._changes(game.id)
            if changes.get("engine_ini"):
                restored = self._drop_engine(game, changes)
                changes = self._changes(game.id)
        changes["allow_engine_ini"] = bool(allow)
        self._save_changes(game.id, changes)
        self._record("anticheat.allow_engine_ini", game=game.id, allow=bool(allow), anticheat=game.anticheat(),
                     restored=restored)
        return {**self.analyze(game.id), "engine_authorized": bool(allow), "restored": restored}

    def _anticheat_kept(self, game, report: dict, changes: dict) -> str:
        """Aviso para un juego con antitrampas que conserva cambios de NEXUS hechos sin el permiso de ahora.

        No toca el juego. La primera vez que se ve, además, queda como aviso (una sola vez por antitrampas).
        """
        anticheat = report.get("anticheat")
        if not anticheat:
            return ""
        kept = []
        if changes.get("engine_ini") and not changes.get("allow_engine_ini"):
            kept.append("su Engine.ini")
        profile = None
        if self._graphics is not None and not changes.get("allow_settings_file"):
            try:
                profile = self._graphics.active_profile(game.id)
            except Exception:
                profile = None
        if not changes.get("allow_settings_file") and (profile or changes.get("file_backups")):
            kept.append("su archivo de ajustes")
        if not kept:
            return ""
        message = ANTICHEAT_KEPT.format(anticheat, " y ".join(kept))
        if changes.get("anticheat_noticed") != anticheat:
            changes["anticheat_noticed"] = anticheat
            self._save_changes(game.id, changes)
            self._push_event(game, [message])
            self._record("anticheat.kept", game=game.id, anticheat=anticheat, kept=kept)
        return message

    def _frozen_by_anticheat(self, game, engine: bool) -> str | None:
        """El antitrampas del juego si NEXUS no tiene permiso para cambios nuevos en ese archivo
        (Engine.ini o el de ajustes). Con él, lo automático ni escribe ni deshace: espera."""
        anticheat = game.anticheat()
        if not anticheat:
            return None
        allowed = self.engine_writes_allowed(game.id) if engine else self.file_writes_allowed(game.id)
        return None if allowed else anticheat

    def _drop_engine(self, game, changes: dict) -> bool:
        """Lo que NEXUS escribió en el Engine.ini de un juego con antitrampas vuelve a como estaba."""
        try:
            engine_ini.restore(changes["engine_ini"])
        except OSError as exc:
            self._record("engine_ini.anticheat_restore", game=game.id, error=str(exc))
            return False
        changes["engine_ini"] = None
        self._save_changes(game.id, changes)
        self._record("engine_ini.anticheat_restore", game=game.id, anticheat=game.anticheat())
        return True

    # ---- «No tocar»: lo que la persona fija en un juego y NEXUS no cambia nunca

    def locked_categories(self, game_id: str) -> set[str]:
        return set(self._changes(game_id).get("locked") or [])

    def is_locked_key(self, game_id: str, key: str) -> bool:
        locked = self.locked_categories(game_id)
        return bool(locked) and locks.category_of(key) in locked

    @staticmethod
    def _external_lockable(report: dict) -> set[str]:
        """Tipos de ajuste del controlador y de Windows (los de la 0.40) que se pueden fijar en este juego."""
        found = set()
        methods = report.get("methods") or {}
        nvidia = methods.get("nvidia") or {}
        if nvidia.get("available") and report.get("can_write_nvidia"):
            found |= {s["category"] for s in nvidia.get("settings", []) if s["key"] in optimizer.NVIDIA_LOCKABLE}
        windows = methods.get("windows") or {}
        if windows.get("can_write_values"):
            found |= {category for key, category in windows_prefs.CATEGORIES.items()
                      if key != "AutoHDREnable" or windows.get("hdr_display")}
        return found

    def _lockable(self, game, report: dict, changes: dict) -> list[str]:
        """Tipos de ajuste de este juego que NEXUS puede llegar a cambiar (y los ya fijados)."""
        found = {s["category"] for s in report["settings"]} | self._external_lockable(report)
        found |= {item.get("category") for item in
                  self.knowledge.for_game(game.id, report.get("engine") or {}).get("engine_overrides", [])}
        found |= {locks.category_of(item.get("cvar") or "")
                  for item in ((changes.get("engine_ini") or {}).get("items") or {}).values()}
        # 0.43: también lo que AUTO AI probaría por Engine.ini, para poder fijarlo ANTES de que lo pruebe.
        found |= {locks.category_of(c[0]) for c in self._candidates(game, report)}
        return locks.ordered(found | set(changes.get("locked") or []))

    def set_locks(self, game_id: str, categories: list[str]) -> dict:
        """Fija lo que NEXUS no toca en este juego. Lo que ya había cambiado ahí vuelve a como estaba."""
        game = self._game(game_id)
        with self._lock:
            report = self.analyze(game.id)
            changes = self._changes(game.id)
            wanted = {locks.canonical(c) for c in categories if isinstance(c, str)}
            if wanted - set(self._lockable(game, report, changes)):
                raise ConfigError("Ese ajuste no existe en este juego.")
            before = set(changes.get("locked") or [])
            added = wanted - before
            if wanted != before and self._guide_active(changes):
                raise ConfigError("Detén la guía de ajustes antes de cambiar lo que NEXUS no toca.")
            if added and self._running(game.id):
                raise ConfigError(f"Cierra {game.name} antes: si NEXUS había cambiado ese ajuste, "
                                  "lo devuelve a como estaba.")
            group = (changes.get("experiment") or {}).get("group_items", [])
            if any(s["category"] in added for s in group):
                report = self.cancel_experiment(game.id)
            restored, problems = self._undo_locked(game, report, added) if added else ([], [])
            changes = self._changes(game.id)
            changes["locked"] = locks.ordered(wanted)
            self._save_changes(game.id, changes)
            self._record("locks.set", game=game.id, locked=changes["locked"], restored=restored, problems=problems)
        return {"locked": changes["locked"], "restored": restored, "problems": problems}

    def _own_writes_path(self) -> Path:
        return self._data_dir / "game_config" / "observed" / "_nexus.json"

    def _own_writes(self) -> dict:
        try:
            return json.loads(self._own_writes_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _note_own_write(self, path, section: str, key: str, *values) -> None:
        """Apunta los valores que NEXUS puso o quitó en una clave: así «aprender mirando» no los toma por
        cambios hechos por la persona en el menú del juego."""
        ledger = self._own_writes()
        ident = f"{path}|{section}|{key}"
        ledger[ident] = list(dict.fromkeys([*ledger.get(ident, []), *(str(v) for v in values if v is not None)]))[-12:]
        try:
            target = self._own_writes_path()
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
            tmp.replace(target)
        except OSError:
            pass

    def _write_one(self, path: Path, section: str, key: str, target: str, backup: Path) -> dict:
        result = verifier.write_one(path, section, key, target, backup)
        self._note_own_write(path, section, key, result.get("before"), target)
        return result

    @_locked
    def _observe(self, game, files: list[dict], changes: dict, partial=False) -> bool:
        """Compara los archivos de ajustes del jugador con como estaban la última vez. Lo que cambió sin que
        NEXUS lo escribiera lo cambió la persona en el menú del juego: se apunta la clave y sus dos valores.
        No se le pide nada a nadie. Devuelve True si aprendió algo."""
        if not self.profiles.enabled() or readonly.active():
            return False
        path = self._data_dir / "game_config" / "observed" / (re.sub(r"[^A-Za-z0-9_.-]", "_", game.id) + ".json")
        try:
            last = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            last = None
        mine = set()
        mine |= {s["key"].lower() for s in (changes.get("experiment") or {}).get("group_items", [])}
        mine |= {str((changes.get("experiment") or {}).get("key", "")).lower()}
        mine |= {str(step.get("key", "")).lower() for step in (changes.get("guide") or {}).get("steps") or []}
        own = self._own_writes()
        now, fresh, locations = (dict(last or {}) if partial else {}), {}, {}
        transitions = {}
        for item in files:
            # También las preferencias de Unity en el registro.
            if (item.get("role") != detector.ROLE_PLAYER or item.get("error")
                    or item.get("format") not in catalog.WRITABLE_FORMATS):
                continue
            count: dict = {}
            for entry in item["entries"]:
                count[(entry["section"], entry["key"])] = count.get((entry["section"], entry["key"]), 0) + 1
            for entry in item["entries"]:
                value = str(entry["value"])
                if count[(entry["section"], entry["key"])] != 1 or not schema.observable(
                        entry["section"], entry["key"], value) or research.NOISE.search(entry["key"]):
                    continue
                ident = f"{item['path']}|{entry['section']}|{entry['key']}"
                selector = entry.get("selector")
                section = entry["section"].rpartition(".")[0] if selector else entry["section"]
                labels = presets.selector_labels(section, selector or entry["key"], entry.get("choices"))
                now[ident] = value
                old = (last or {}).get(ident)
                by_nexus = old in own.get(ident, ()) and value in own.get(ident, ())   # lo puso o lo quitó NEXUS
                if (old is not None and old != value and entry["key"].lower() not in mine and not by_nexus
                        and not trial_history.owned(changes, item["path"], entry["section"], entry["key"])
                        and not research.NOISE.search(entry["key"])):
                    fresh.setdefault(entry["key"], []).extend([old, value])
                    locations[schema.identity(item["path"], entry["section"], entry["key"])] = [old, value]
                    transition = schema.identity(item["path"], section, selector or entry["key"])
                    transitions[transition] = [labels.get(old, old), labels.get(value, value)]
        if now != last:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_text(json.dumps(now, ensure_ascii=False), encoding="utf-8")
                _replace_state(tmp, path)
            except OSError:
                return False
        if not fresh:
            return False
        learned = self.knowledge.learned(game.id)
        presets.update(learned.setdefault("preset_events", {}), transitions)
        scoped = learned.setdefault("observed_locations", {})
        for location, values in locations.items():
            scoped[location] = list(dict.fromkeys([*scoped.get(location, []), *values]))[-16:]
        observed = learned.setdefault("observed", {})
        for key, values in fresh.items():
            observed[key] = list(dict.fromkeys([*observed.get(key, []), *values]))[-8:]
        self.knowledge.save(game.id, learned)
        self._record("observe.learned", game=game.id, keys=sorted(fresh)[:40])
        return True

    @staticmethod
    def _written_key(key: str, path: str, section=None) -> str:
        """La misma clave puede estar en el .ini y en el guardado de ajustes: la del .sav lleva su archivo."""
        if section is not None:
            return f"{key.casefold()}|{schema.identity(path, section, key)}"
        return f"{key.lower()}|{Path(path).name.lower()}" if str(path).lower().endswith(".sav") else key.lower()

    @classmethod
    def _note_written(cls, changes: dict, path: str, section: str, key: str, value, before=None) -> None:
        """Anota lo que NEXUS deja escrito en el archivo del juego (para poder deshacer solo eso)."""
        written = changes.setdefault("written", {})
        legacy = cls._written_key(key, path)
        old = written.get(legacy, {})
        if old.get("file") == str(path) and old.get("section") == section:
            written.pop(legacy, None)
        ident = cls._written_key(key, path, section)
        prior = written.get(ident, {})
        start = prior.get("original") if prior and prior.get("value") == before else before
        written[ident] = {
            "value": str(value), "original": start, "section": section, "file": str(path)}

    def _undo_locked(self, game, report: dict, categories: set[str]) -> tuple[list[str], list[str]]:
        """Lo que NEXUS había cambiado en esos tipos de ajuste vuelve a como estaba."""
        restored, problems = [], []
        changes = self._changes(game.id)
        # 1) Engine.ini: recetas conocidas, pruebas de AUTO AI y lo aplicado desde la guía
        known = {item["id"]: item for item in
                 self.knowledge.for_game(game.id, report.get("engine") or {}).get("engine_overrides", [])}
        items = (changes.get("engine_ini") or {}).get("items") or {}
        drop = [key for key, item in items.items()
                if (known[key]["category"] if key in known else locks.category_of(item.get("cvar") or "")) in categories]
        if drop:
            names = [items[key].get("name") or items[key].get("cvar") or key for key in drop]
            for key in drop:
                items.pop(key)
            try:
                self._rebuild_engine(game, changes)
                restored += [f"Engine.ini: {name}" for name in names]
            except OSError as exc:
                problems.append(f"Engine.ini: {exc}")
            changes = self._changes(game.id)
        # 2) archivo de ajustes: solo lo que escribió NEXUS y sigue tal cual lo dejó. Si la persona lo
        #    cambió después en el menú del juego, manda su elección y no se toca.
        folder = self._data_dir / "graphics" / "backups" / game.id
        written = changes.get("written") or {}
        for setting in report["settings"]:
            index = self._written_key(setting["key"], setting["file"], setting["section"])
            if index not in written:
                index = self._written_key(setting["key"], setting["file"])
            mine = written.get(index)
            if mine and mine.get("section") != setting["section"]:
                continue
            if setting["category"] not in categories or not mine or str(setting["value"]) != mine["value"]:
                continue
            if mine.get("file") and Path(mine["file"]) != Path(setting["file"]):
                continue
            backup = self._backup_for(game.id, Path(setting["file"]), changes)
            if not backup.is_file():
                continue
            try:
                original = verifier.read_value(backup, setting["section"], setting["key"])
                if original is None or str(original) == str(setting["value"]):
                    continue
                self._write_one(Path(setting["file"]), setting["section"], setting["key"], str(original), backup)
                written.pop(index, None)
                restored.append(f"{setting['name']}: {setting['value']} → {original}")
            except Exception as exc:          # un ajuste que no se deja devolver no impide fijar el resto
                problems.append(f"{setting['name']}: {exc}")
        if restored:
            changes["written"] = written
            self._save_changes(game.id, changes)
        # lo devuelto ya no es algo que NEXUS haya escrito y tenga que comprobar
        batch = changes.get("batch")
        if restored and batch and batch.get("items"):
            batch["items"] = [item for item in batch["items"] if locks.category_of(item.get("key") or "") not in categories]
            self._save_changes(game.id, changes)
        # 3) controlador y Windows: los ajustes de la 0.40 que NEXUS hubiera cambiado en esos tipos
        nvidia = (report.get("methods") or {}).get("nvidia") or {}
        for setting in nvidia.get("settings", []):
            if (setting["key"] in optimizer.NVIDIA_LOCKABLE and setting["category"] in categories
                    and setting["key"] in (self._changes(game.id).get("nvidia") or {})):
                try:
                    self.restore_nvidia(game.id, setting["key"])
                    restored.append(f"Controlador NVIDIA: {setting['label']}")
                except ConfigError as exc:
                    problems.append(f"{setting['label']}: {exc}")
        for key, category in windows_prefs.CATEGORIES.items():
            if category in categories:
                try:
                    if self._windows_restore_key(game, key):
                        restored.append(f"Windows: {optimizer.WINDOWS_NAMES[key]}")
                except (ConfigError, OSError) as exc:
                    problems.append(f"{optimizer.WINDOWS_NAMES[key]}: {exc}")
        return restored, problems

    # ---- AUTO AI para toda la biblioteca

    def _auto_one(self, game, goal: str = "auto") -> dict:
        """AUTO AI en un juego: investiga, aplica, decide sobre lo ya probado y deja la siguiente prueba."""
        entry = {"id": game.id, "name": game.name, "applied": [], "problems": [], "skipped": "", "explore": None}
        try:
            inventory = self.research_scan(game.id)["inventory"]
            entry["research"] = {"complete": inventory["complete"], "counts": inventory["counts"],
                                 "pending": len(inventory["pending"])}
            current = self._changes(game.id)
            if self._guide_active(current):
                entry["skipped"] = "La guía de ajustes está en marcha en este juego: AUTO AI espera a que termine."
                plan = self.optimize_plan(game.id, goal)
            elif current.get("experiment") and (not current["experiment"].get("auto")
                                                or current["experiment"].get("group_items")):
                entry["skipped"] = "Hay un experimento en marcha en este juego: no se toca."
                plan = self.optimize_plan(game.id, goal)
            else:
                self._profile(game)                              # configuración y medición de partida
                fit = self._auto_fit(game, goal, entry)
                held = {r["setting"] for r in (fit or {}).get("recommendations", [])
                        if r["status"] == pcfit.INCOMPATIBLE
                        or (r["status"] == pcfit.NOT_RECOMMENDED and r["confidence"] == "alta")}
                plan = self.optimize_apply(game.id, goal, hold=held)
                entry["applied"], entry["problems"] = plan.get("applied", []), plan.get("problems", [])
                entry["pc_held"] = plan.get("pc_held", [])
                # 0.43 (C): qué probar primero sale de lo que limita ESTE PC (medido, o estimado por el hardware).
                lim = priority.limits((fit or {}).get("pressures"), ((fit or {}).get("hardware") or {}).get("summary"))
                entry["explore"] = self._explore(game, goal, lim)
                if (self.report(game.id).get("engine") or {}).get("name") != "Unreal Engine":
                    entry["explore"] = self._explore_files(game, goal, lim)     # juegos que no son de Unreal
                lines = priority.explain(lim, (entry["explore"] or {}).get("order") or [])
                from_guides = sheets.line(sheets.for_game(game))         # según guías, no medido en este PC
                if from_guides and (entry["explore"] or {}).get("order"):
                    lines.append(from_guides)
                # `show`: lo que la ventana enseña. Lo medido ya lo cuenta el diagnóstico de arriba; no se repite.
                told = set(priority.MEASURED_TEXT.values()) | set(priority.ESTIMATED_TEXT.values())
                entry["start"] = {"basis": lim["basis"], "tier": lim["tier"], "limits": sorted(lim["weights"]),
                                  "lines": lines, "show": [line for line in lines if lim["basis"] != priority.MEASURED
                                                           or line not in told],
                                  "sheet": bool(from_guides)}
                entry["risk_pending"] = [r["name"] for r in plan.get("risk_held", [])] + [
                    r["name"] for r in (entry["explore"] or {}).get("risk_waiting", [])]
                plan = self.optimize_plan(game.id, goal)
            entry.update(goal=goal, goal_name=OPTIMIZE_MODES[goal])
            entry.update(state=plan["ladder"]["state"], manual=plan["manual"], pending=plan["pending"],
                         anticheat=plan.get("anticheat"), menu=plan["menu"][:3], running=plan["running"],
                         checks=([plan["batch_check"]["message"]] if plan.get("batch_check") else [])
                         + plan.get("engine_check", []),
                         next=next((s["detail"] for s in plan["ladder"]["steps"] if not s["done"]), ""))
        except (ConfigError, KeyError, OSError) as exc:
            entry["problems"].append(str(exc))
        entry["at"] = datetime.now(timezone.utc).isoformat()
        return entry

    # ---- 0.42: perfil de rendimiento por PC y juego, y aprendizaje local

    def _pc(self) -> tuple[str, dict] | None:
        """Huella y resumen del hardware de este PC; None si no se puede leer (entonces no se aprende nada)."""
        from nexus_agent.modules.pc_control import hardware as hw
        try:
            summary = hw.summary(self._hardware())
        except Exception:                               # noqa: BLE001 - aprender nunca debe parar nada
            return None
        return hw.fingerprint(summary), summary

    def _profile(self, game, report: dict | None = None) -> dict | None:
        """Crea (si falta) el perfil de este PC y juego con la configuración y la medición de partida."""
        if not self.profiles.enabled():
            return None
        found = self._pc()
        if found is None:
            return None
        pc, summary = found
        report = report or self.report(game.id)
        install = Path(game.install_dir)
        steam = gameintel.steam_manifest(install) if getattr(game, "launcher", "") == "steam" else None
        return self.profiles.ensure(pc, game.id, hardware=summary, settings=report.get("settings") or [],
                                    measure=pcfit.measure(self._history(game.id)[-120:]),
                                    build=(steam or {}).get("buildid"))

    @staticmethod
    def _visual_drop(cvar: str, value, before=None) -> tuple[int | None, str]:
        known = ue_exe.explore_drop(cvar, value)
        if known is not None and before is None:
            return known, "estimado: bajada moderada de una variable del motor"
        visible = bool(risk.visual_kinds([cvar])) or bool(re.search(r"(Quality|Detail|Distance)Level$", cvar, re.I))
        return adaptive.visual_drop(before, value, visible)

    def _judge_test(self, mine: dict, faster: bool, goal: str) -> dict:
        """La regla de 0.42 sobre una variable de AUTO AI ya medida."""
        delta, before = mine.get("fps_delta"), mine.get("fps_before") or 0
        if delta is None:
            verdict = verifier.IMPACT_UNCLEAR
        elif faster:
            verdict = verifier.IMPACT_GAIN
        elif delta <= -max(3.0, before * 0.05):
            verdict = verifier.IMPACT_LOSS
        else:
            verdict = verifier.IMPACT_NONE
        drop = self._visual_drop(mine.get("cvar") or "", mine.get("value"))[0] if mine.get("cvar") else None
        return adaptive.judge({"verdict": verdict, "evaluation": mine.get("evaluation"), "fps_before": mine.get("fps_before"), "fps_delta": delta,
                               "low_before": mine.get("low_before"), "low_after": mine.get("low_after")},
                              mine.get("before_measure"), mine.get("after_measure"), drop, goal)

    def _learn_test(self, game, mine: dict, judgement: dict, kept: bool, source: str) -> None:
        """Guarda en el perfil de este PC lo medido de una prueba (si el aprendizaje está encendido)."""
        try:
            if not self.profiles.enabled():
                return
            self._profile(game)
            found = self._pc()
            if found is None:
                return
            cvar = mine.get("cvar") or mine.get("key") or ""
            self.profiles.add(found[0], game.id, {
                "source": source, "setting": mine.get("name") or ue_exe.described(cvar, mine.get("value")),
                "keys": [k for k in (cvar, *(mine.get("cvars") or {}).keys()) if k],
                "category": mine.get("category") or locks.category_of(cvar),
                "from": mine.get("before"), "to": mine.get("value") if "value" in mine else mine.get("target"),
                "visual": {"drop": judgement.get("visual_drop"), "budget": judgement.get("visual_budget")},
                "fps_before": mine.get("fps_before"), "fps_after": mine.get("fps_after"),
                "fps_delta": judgement.get("fps_delta"), "low_before": mine.get("low_before"),
                "low_after": mine.get("low_after"), "low_delta": judgement.get("low_delta"),
                "resources": judgement.get("resources"), "decision": judgement.get("decision"),
                "kept": kept, "warnings": judgement.get("warnings"), "reasons": judgement.get("reasons")})
        except (OSError, ValueError, KeyError):
            pass

    @_locked
    def record_menu(self, game_id, rows, clear=False):
        game = self._game(game_id)
        data = self.knowledge.learned(game.id)
        if clear:
            data.pop("visual_menu", None)
            self.knowledge.save(game.id, data)
            return {"items": []}
        if not self.profiles.enabled() or readonly.active():
            raise ConfigError("El aprendizaje local está desactivado.")
        pairs = [(k.strip(), v.strip()) for k, v in rows]
        names = {menu_learning.normalized(k) for k, _ in pairs}
        if (not 1 <= len(pairs) <= 64 or not all(names) or len(names) != len(pairs)
                or any(not 2 <= len(k) <= 80 or not 1 <= len(v) <= 48 or not (k + v).isprintable()
                       or schema.private("", k) for k, v in pairs)):
            raise ConfigError("Revisa los nombres y valores. Quita las filas repetidas o ajenas al menú gráfico.")
        book = data.setdefault("visual_menu", {})
        if len(set(book.get("cards", {})) | names) > 400:
            raise ConfigError("Se ha alcanzado el límite de opciones de este juego.")
        files = self.detector.detect(game, rescan=True)["files"]
        actual = menu_learning.snapshot(files, self._changes(game_id))
        menu_learning.observe(book, pairs, actual)
        self.knowledge.save(game.id, data)
        return {"items": menu_learning.summary(book, actual)}

    def learning_status(self) -> dict:
        found = self._pc()
        return {**self.profiles.summary(), "this_pc": found[0] if found else None}

    def set_learning(self, enabled: bool) -> dict:
        with self._lock:
            self.profiles.set_enabled(enabled)
            if not enabled:
                for saved in self.knowledge.root.glob("*.json"):
                    data = self.knowledge.learned(saved.stem)
                    if data.get("visual_menu"):
                        data["visual_menu"].update(previous={}, page={})
                        self.knowledge.save(saved.stem, data)
                self._live_files.clear()
                for path in (self._data_dir / "game_config" / "observed").glob("*.json"):
                    if path.stem != "_nexus":
                        path.unlink(missing_ok=True)
        self._record("learning.enabled", enabled=bool(enabled))
        return self.learning_status()

    def erase_learning(self, game_id: str | None = None) -> dict:
        if game_id:
            self._game(game_id)
        with self._lock:
            if game_id:
                self._live_files.pop(game_id, None)
            else:
                self._live_files.clear()
            removed = self.profiles.erase(game_id)
            for item in self.library.games():
                if game_id and item.id != game_id:
                    continue
                c = self._changes(item.id)
                data = c.get("coach")
                if data:
                    for key in ("initial", "accepted", "measured", "result", "outcomes", "context"):
                        data.pop(key, None)
                    self._save_changes(item.id, c)
            root = self._data_dir / "game_config"
            target = re.sub(r"[^A-Za-z0-9_.-]", "_", game_id) if game_id else None
            for path in self.knowledge.root.glob("*.json"):
                if target and path.stem != target:
                    continue
                data = self.knowledge.learned(path.stem)
                for k in ("observed", "observed_locations", "preset_events", "visual_menu"):
                    data.pop(k, None)
                if data:
                    self.knowledge.save(path.stem, data)
                else:
                    path.unlink(missing_ok=True)
            for path in (root / "observed").glob("*.json"):
                if path.stem != "_nexus" and (not target or path.stem == target):
                    path.unlink(missing_ok=True)
        self._record("learning.erased", game=game_id or "todos", profiles=removed)
        return {**self.learning_status(), "erased": removed}

    def _auto_fit(self, game, goal: str, entry: dict) -> dict | None:
        """Pasos 1 a 6 de AUTO AI: hardware, juego, lo medido, el cuello de botella y la propuesta explicada.
        Si el hardware no se puede leer, AUTO AI sigue como antes (nunca se queda parado por esto)."""
        try:
            fit = self.pc_fit(game.id, goal)
        except Exception as exc:                       # noqa: BLE001 - leer el hardware nunca debe parar AUTO AI
            entry["pc"] = {"available": False, "reason": f"No se pudo leer el hardware: {exc}"}
            return None
        entry["pc"] = {"available": True, "bottleneck": fit["bottleneck"], "profile": fit["profile"],
                       "explain": [f"{r['setting']}: {r['status']} — {r['reason']}" for r in fit["recommendations"]
                                   if r["status"] in (pcfit.RECOMMENDED, pcfit.NOT_RECOMMENDED, pcfit.INCOMPATIBLE)][:8],
                       "findings": [f["text"] for f in fit["findings"]][:5], "benchmark": fit["benchmark"]}
        return fit

    def pc_fit(self, game_id: str, mode: str = "auto") -> dict:
        """«Optimización recomendada para este PC»: hardware + juego + lo medido. Solo lee; no aplica nada."""
        from nexus_agent.modules.pc_control import hardware as hw
        if mode not in OPTIMIZE_MODES:
            raise ConfigError("Objetivo desconocido.")
        game = self._game(game_id)
        inv = self._hardware()
        summary = hw.summary(inv)
        pc = hw.fingerprint(summary)
        plan = self.optimize_plan(game.id, mode)
        install = Path(game.install_dir)
        files = gameintel.walk(install) if install.is_dir() else []
        families = {u["family"] for u in gameintel._upscalers(files)}
        tech = {t["name"]: t["status"] for t in inv.get("technologies") or []}
        game_tech = {name: family in families for family, name in pcfit.SCALERS.items() if name in tech}
        changes = self._changes(game.id)
        since = max([t for t in ((changes.get("batch") or {}).get("written_at"),
                                 (changes.get("engine_ini") or {}).get("written_at")) if t], default=None)
        steam = gameintel.steam_manifest(install) if getattr(game, "launcher", "") == "steam" else None
        store = self.root / "pcfit" / (re.sub(r"[^A-Za-z0-9_.-]", "_", game.id) + ".json")
        try:
            previous = json.loads(store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
        learned = self.profiles.results(pc, game.id)
        result = pcfit.build(summary, plan, game_drive=hw.drive_kind(summary, install), tech=tech, game_tech=game_tech,
                             history=self._history(game.id), since=since,
                             build_id=(steam or {}).get("buildid"), pc=pc, previous_pc=previous.get("pc"),
                             learned=learned)
        coach = plan.get("coach") or {}
        assessment = coach.get("result")
        if assessment or coach.get("trial") or coach.get("measuring"):
            decision = assessment or {}
            valid = decision.get("state") not in (None, "baseline", "pending")
            def compared(which):
                stats = decision.get(which) or {}
                return {**stats, "fps_1pct_low": stats.get("fps_1pct_low_avg")}
            result["benchmark"] = {"available": True, "before": compared("before"),
                                   "after": compared("after"), "comparable": valid,
                                   "credited": bool(valid and decision.get("positive")),
                                   "text": coach.get("message"), "since": since, "evaluation": decision}
        profile = self.profiles.load(pc, game.id) if self.profiles.enabled() else None
        result["learning"] = {"enabled": self.profiles.enabled(), "experiments": len(learned),
                              "created": (profile or {}).get("created"),
                              "initial": ((profile or {}).get("initial") or {}).get("measure"),
                              "recent": [{k: e.get(k) for k in ("at", "source", "setting", "from", "to", "fps_delta",
                                                                 "low_delta", "decision", "kept", "warnings")}
                                         for e in learned[-8:]][::-1]}
        result["hardware"] = {"at": inv.get("at"), "summary": summary, "problems": (inv.get("detection") or {}).get(
            "problems", [])}
        result["game"] = {"id": game.id, "name": game.name}
        try:
            if not self.profiles.enabled() or readonly.active():
                raise OSError("aprendizaje apagado")          # con el aprendizaje apagado, o en una lectura, no se guarda
            store.parent.mkdir(parents=True, exist_ok=True)
            store.write_text(json.dumps({"pc": pc, "at": datetime.now(timezone.utc).isoformat(),
                                         "profile": result["profile"]}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return result

    def current_operation(self) -> str | None:
        """Lo que está cambiando NEXUS ahora mismo, dicho para la persona (None si nada)."""
        with self._ops_lock:
            if self._ops:
                return self._ops[0]
        if self._lock.acquire(blocking=False):            # nadie dentro: libre
            self._lock.release()
            return None
        return "Terminando una operación"

    @staticmethod
    def _remember(changes, title, lines, problems=()):
        """Actividad local por juego. La copia para restaurar se gestiona por separado."""
        row = {"at": datetime.now(timezone.utc).isoformat(), "title": title,
               "lines": [str(line)[:300] for line in list(lines)[:48]],
               "problems": [str(line)[:300] for line in list(problems)[:12]]}
        changes["activity"] = (changes.get("activity", []) + [row])[-40:]

    def _activity(self, game_id, changes):
        rows = list(changes.get("activity", []))
        for event in self.events():
            if event.get("game_id") == game_id and event.get("lines"):
                rows.append({"at": event["id"], "title": "Resultado de la partida",
                             "lines": event["lines"][:48], "problems": []})
        return sorted(rows, key=lambda row: row["at"], reverse=True)[:40]

    @_locked
    def pause_follow(self, game_id: str) -> dict:
        """Suspende nuevas pruebas. El agente todavía comprobará las pendientes."""
        game = self._game(game_id)
        if readonly.blocked("auto_follow.pause"):
            raise ConfigError("El agente está en modo de solo lectura.")
        changes = self._changes(game.id)
        coach = changes.get("coach") or {}
        active = coach.get("mode") in ("close", "live")
        if changes.get("auto_follow") is not False or active:
            if active:
                coach["paused"] = coach["mode"]
                coach["mode"] = "suggest"
                self.coach.live_status.pop(game.id, None)
            changes["auto_follow"] = False  # prevalece sobre la automatización de la biblioteca
            self._remember(changes, "Seguimiento pausado", [])
            self._save_changes(game.id, changes)
            self._record("auto_follow.pause", game=game.id)
        return {"auto_follow": False}

    @_operation("AUTO AI está aplicando cambios")
    def auto_game(self, game_id: str, goal: str = "auto") -> dict:
        """AUTO AI pulsado por la persona, con su objetivo. Desde ahora NEXUS sigue solo tras cada partida."""
        if goal not in OPTIMIZE_MODES:
            raise ConfigError("Objetivo desconocido.")
        game = self._game(game_id)
        with self._lock:
            if (self._changes(game.id).get("experiment") or {}).get("group_items"):
                self.cancel_experiment(game.id)
            entry = self._auto_one(game, goal)
            entry["automatic"] = False
            changes = self._changes(game.id)
            changes["news"] = []                          # la persona lo está viendo en pantalla: no hace falta aviso
            changes["auto_follow"] = True
            changes["auto_goal"] = goal
            changes["last_auto"] = entry
            self._remember(changes, "Seguimiento activado", [OPTIMIZE_MODES[goal], *entry["applied"]],
                           entry["problems"])
            self._save_changes(game.id, changes)
        self._record("auto_game", game=game.id, applied=len(entry["applied"]), problems=len(entry["problems"]))
        return entry

    def library_auto(self):
        try:
            saved = json.loads((self.root / "library-auto.json").read_text(encoding="utf8"))
        except (ValueError, OSError):
            saved = False
        if isinstance(saved, bool):  # 0.48
            return {"enabled": saved}
        if isinstance(saved, dict) and isinstance(saved.get("goal"), str) and saved["goal"] in OPTIMIZE_MODES:
            return {"enabled": saved.get("enabled") is True, "goal": saved["goal"]}
        return {"enabled": False}

    @_locked
    def set_library_auto(self, enabled, goal=None):
        if readonly.blocked("library_auto.save"):
            return self.library_auto()
        if goal is None:
            goal = self.library_auto().get("goal", "auto")
        if goal not in OPTIMIZE_MODES:
            raise ConfigError("Objetivo desconocido.")
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / "library-auto.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"enabled": bool(enabled), "goal": goal}), encoding="utf8")
        _replace_state(tmp, path)
        self._record("library_auto", enabled=bool(enabled), goal=goal)
        return self.library_auto()

    def _library_enabled(self, changes):
        # Ausente = hereda la biblioteca. False explícito = restaurado por la persona.
        return "auto_follow" not in changes and self.library_auto()["enabled"]

    def _rapid_begin(self, game, report, steps, lim, goal, target, stats, tests):
        from . import rapid
        group = rapid.choose(steps, lim, stats, goal, target, tests)
        if not group or game.anticheat() or self._running(game.id) or readonly.active():
            return None
        path = Path(group[0]["file"])
        if not self._locations.is_user_path(path) or not path.is_file():
            return None
        for step in group:
            options = [s for s in report["settings"] if s["file"] == str(path) and s["key"] == step["key"]]
            if len(options) != 1:
                return None
            option = options[0]
            if (option["role"] != detector.ROLE_PLAYER or self._setting_method(option) != "menu"
                    or option["section"] != step["section"] or not scales.accepts(option["scale"], step["target"])
                    or not risk.may_apply(self._changes(game.id).get("risk_consent") or {},
                                          self._assess_setting(game, option, step["target"]))):
                return None
        changes = self._changes(game.id)
        if changes.get("experiment") or changes.get("batch") or self._guide_active(changes):
            return None
        backup = self._backup_for(game.id, path, changes)
        trial = {**group[0], "name": " + ".join(s["name"] for s in group), "group_items": group,
                 "baseline": stats, "state": "ESPERANDO", "written_at": datetime.now(timezone.utc).isoformat(),
                 "auto": True, "library_auto": True, "library_goal": goal}
        changes["experiment"] = trial
        changes.setdefault("file_backups", {})[backup.name] = str(path)
        self._save_changes(game.id, changes)
        try:
            rapid.replace(path, group, backup, lambda: not self._running(game.id) and not game.anticheat())
        except (ValueError, OSError, rapid.writers.WriteError):
            changes["experiment"] = None
            self._save_changes(game.id, changes)
            self._drop_clean_backup(game, path)
            raise ConfigError("No se pudo iniciar la prueba conjunta. Se volverá a comprobar el archivo.")
        for s in group:
            self._note_own_write(path, s["section"], s["key"], s["before"], s["target"])
        if any(verifier.read_value(path, s["section"], s["key"]) != s["target"] for s in group):
            self._rapid_finish(game, changes, cancel=True)
            raise ConfigError("No se pudo iniciar la prueba conjunta. Se volverá a comprobar el archivo.")
        self._record("library_auto.group", game=game.id, keys=[s["key"] for s in group])
        return trial

    def _rapid_finish(self, game, changes, cancel=False):
        from . import rapid
        trial = changes["experiment"]
        rows = [r for r in self._history(game.id) if r.get("ts", "") > trial["written_at"]]
        if not rows and not cancel:
            return None
        path = Path(trial["file"])
        if (self._running(game.id) or readonly.active() or game.anticheat() or discovery.linked(path)
                or not self._locations.is_user_path(path) or not path.is_file() or path.stat().st_size > formats.MAX_BYTES):
            raise ConfigError("No se puede comprobar el grupo de ajustes ahora.")
        group = trial["group_items"]
        tests = changes["file_tests"] = changes.get("file_tests") or {"done": {}}
        after = verifier.fps_stats(rows[-120:])
        kept = not cancel and all(verifier.read_value(path, s["section"], s["key"]) == s["target"] for s in group)
        success = rapid.improved(trial, after, kept)
        if success:
            for s in group:
                self._note_written(changes, s["file"], s["section"], s["key"], s["target"], s.get("before"))
                trial_history.record(tests, s, "kept")
            message = f"{trial['name']}. Se conserva el grupo de ajustes."
        else:
            try:
                rapid.replace(path, group, self._backup_for(game.id, path, changes),
                              lambda: not self._running(game.id) and not game.anticheat(), undo=True)
            except (ValueError, OSError, rapid.writers.WriteError) as exc:
                raise ConfigError("No se pudo revertir el grupo de ajustes.") from exc
            tests["separate"] = sorted(set(tests.get("separate", [])) | {trial_history.location(s) for s in group})
            message = f"{trial['name']}. Se deshizo la prueba conjunta."
        changes["experiment"] = None
        changes["last_group"] = {"items": group, "baseline": trial["baseline"], "after": after,
                                 "kept": success, "cancelled": cancel, "message": message}
        self._save_changes(game.id, changes)
        self._drop_clean_backup(game, path)
        self._record("library_auto.group_result", game=game.id, kept=success, cancelled=cancel)
        if not cancel:
            self._push_event(game, [message])
        return changes["last_group"]

    def _library_cycle(self, game, changes):
        pending = changes.get("experiment") or {}
        last = changes.get("last_result") or {}
        finishing = pending.get("library_auto") or (last.get("library_auto") and not last.get("auto_decided"))
        enabled = self._library_enabled(changes)
        if (not enabled and not finishing) or (pending and not pending.get("library_auto")):
            return self.settle(game.id)
        if (changes.get("batch") or self._guide_active(changes) or game.anticheat()
                or readonly.active() or self._running(game.id)):
            return self.settle(game.id)
        if pending.get("group_items"):
            return self._rapid_finish(game, changes)
        floor = self._session_floor.get(game.id)
        rows = [r for r in self._history(game.id) if floor is not None and r.get("ts", "") > floor]
        stats = verifier.fps_stats(rows[-120:])
        target = self._fps_target()
        if self._target_enabled(game.id) and self._custom_target(game.id):
            target = min(target, self._custom_target(game.id))
        fps, low = stats["fps_avg"], stats["fps_1pct_low_avg"]
        stable = bool(fps and fps >= target * .97 and (not low or low >= fps * UNSTABLE_RATIO))
        start = enabled and stats["enough"] and target > 0
        if not start and not finishing:
            return self.settle(game.id)
        goal = self.library_auto().get("goal", "auto")
        fit = self._auto_fit(game, goal, {}) if start else None
        lim = priority.limits((fit or {}).get("pressures"), ((fit or {}).get("hardware") or {}).get("summary"))
        reserve = {priority.LOW: 1.45, priority.MID: 1.30, priority.HIGH: 1.18}.get(lim["tier"])
        if goal == "ultra" and reserve:
            reserve = 1.08
        upward = bool(goal in ("auto", "ultra") and start and stable and reserve and low and low >= target * .85
                      and fps >= target * reserve and not lim.get("capped")
                      and not {"vram", "ram"}.intersection(lim["confirmed"]))
        if ((stable and not upward and goal != "max_fps") or (goal == "ultra" and not upward)
                or (lim.get("capped") and (goal == "max_fps" or not lim.get("confirmed")))):
            start = False
        if not start and not finishing:
            return self.settle(game.id)
        result = self._explore_files(game, goal=goal, lim=lim, finish_only=not start, from_library=True,
                                     quality_target=target if upward else None, session_stats=stats, fps_goal=target)
        entry = {"at": datetime.now(timezone.utc).isoformat(), "automatic": True, "explore": result}
        self._add_event(game, entry)
        self._record("library_auto.cycle", game=game.id, fps=fps, goal=goal,
                     target=None if goal == "max_fps" else target, stable=stable,
                     tier=lim["tier"], upward=upward, decisions=result["decisions"])
        return entry

    @_operation("AUTO AI está midiendo la partida y decidiendo", background=True)
    def on_game_closed(self, game_id: str) -> dict | None:
        """Al cerrarse un juego con AUTO AI activado: comprueba lo aplicado, decide y deja lo siguiente.

        Se aplica el modo individual o el de biblioteca. Restaurar el juego lo excluye.
        """
        try:
            game = self._game(game_id)
        except ConfigError:
            return None
        if self._running(game.id):
            return None
        with self._lock:
            changes = self._changes(game.id)
            if self.coach.closed(game, changes):
                return {"coach": True}
        if self._guide_active(changes):
            # Con la guía en marcha, al cerrar el juego se mide su prueba en lugar de lanzar AUTO AI.
            with self._lock:
                lines = self._advance_guide(game)
                if lines:
                    self._push_event(game, lines)
            return {"guide": lines} if lines else None
        with self._lock:
            changes = self._changes(game.id)
            if not changes.get("auto_follow"):
                return self._library_cycle(game, changes)
            entry = self._auto_one(game, self._changes(game.id).get("auto_goal") or "auto")
            entry["automatic"] = True
            changes = self._changes(game.id)
            changes["last_auto"] = entry
            self._save_changes(game.id, changes)
            self._add_event(game, entry)
        self._record("auto_follow", game=game.id, applied=len(entry["applied"]), problems=len(entry["problems"]))
        return entry

    # ---- avisos: lo que NEXUS cambió sola después de una partida

    def _unsettled(self, game_id: str) -> bool:
        """¿Hay algo aplicado o en prueba que todavía no se ha comprobado tras una partida?"""
        changes = self._changes(game_id)
        engine = (changes.get("engine_ini") or {}).get("items") or {}
        return bool((changes.get("coach") or {}).get("trial") or changes.get("experiment")
                    or changes.get("batch") or self._guide_active(changes)
                    or any(not item.get("checked") for item in engine.values()))

    def settle(self, game_id: str) -> dict | None:
        """Comprueba lo pendiente de un juego cerrado: qué conservó de lo aplicado, el experimento en marcha y lo
        escrito en Engine.ini. Hasta la 0.42 esto pasaba al consultar el plan o la ficha (GET); desde la 0.43 las
        lecturas solo leen y esto lo hace el bucle del agente tras cada partida y al arrancar."""
        try:
            game = self._game(game_id)
        except ConfigError:
            return None
        if self._running(game.id) or not self._unsettled(game.id):
            return None
        with self._lock:
            if (self._changes(game.id).get("coach") or {}).get("trial"):
                self.coach.closed(game, self._changes(game.id))
                return {"coach": True}
            if self._guide_active(self._changes(game.id)):
                lines = self._advance_guide(game)
                if lines:
                    self._push_event(game, lines)
                return {"guide": lines} if lines else None
            report = self.analyze(game.id)                       # cierra lo aplicado en bloque y el experimento
            self._check_engine(game, report, self._changes(game.id))
        return {"settled": game.id}

    def warm(self, done: set) -> None:
        """Puesta al día en segundo plano, una vez por juego y arranque: guarda su análisis, lee las variables de su
        ejecutable y comprueba lo que quedó pendiente. Así las lecturas (GET), que ya no guardan nada, encuentran
        el trabajo hecho. Un juego abierto se deja para cuando se cierre."""
        open_now = set(self.library.running())
        games = self.library.games()
        # Portadas que hay que descargar (Epic): pedirlas ya no las guarda, así que las trae este bucle. Cada
        # juego, como mucho cada diez minutos hasta que tenga la suya.
        fetch = getattr(self.library, "cover", None)
        retry = self.__dict__.setdefault("_cover_retry", {})          # juego → cuándo se puede reintentar
        for game in games:
            key = ("cover", game.id)
            if fetch is None or getattr(game, "launcher", "") != "epic" or key in done:
                continue
            if time.monotonic() < retry.get(game.id, 0.0):
                continue
            retry[game.id] = time.monotonic() + 600
            try:
                if fetch(game):
                    done.add(key)
            except Exception:
                pass
        for game in games:
            if game.id in done or game.id in open_now:
                continue
            done.add(game.id)
            try:
                self.settle(game.id)
                report = self.analyze(game.id)
                if (report.get("engine") or {}).get("name") == "Unreal Engine":
                    self.engine_vars(game.id)
            except Exception as exc:                   # un juego que falla no deja a los demás sin su puesta al día
                self._record("warm.error", game=game.id, error=str(exc)[:200])

    def _events_path(self) -> Path:
        return self.root / "events.json"

    def events(self) -> list[dict]:
        try:
            return json.loads(self._events_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _add_event(self, game, entry: dict) -> None:
        """Apunta un aviso solo si de verdad cambió algo (aplicado, conservado, quitado o puesto en prueba)."""
        explore = entry.get("explore") or {}
        changes = self._changes(game.id)
        news = list(changes.get("news") or [])           # resultados medidos que aún no se han avisado
        gains = list(changes.get("gains") or []) + list(explore.get("gains") or [])
        if news or changes.get("gains"):
            changes["news"], changes["gains"] = [], []
            self._save_changes(game.id, changes)
        lines = news + list(entry.get("applied") or []) + list(explore.get("decisions") or [])
        if explore.get("started"):
            lines.append(f"En prueba para tu próxima partida: {ue_exe.described(explore['started']['cvar'], explore['started']['value'])}.")
        if not lines:
            return
        self._push_event(game, lines, entry["at"], fps_gain=max(gains) if gains else None)

    def _push_event(self, game, lines: list[str], at: str | None = None, fps_gain: float | None = None) -> None:
        if readonly.blocked("events.save"):
            return
        events = self.events()
        # fps_gain: subida de FPS de media medida de verdad (si no la hay, None): el aviso de Windows
        # «AUTO AI optimizó…» solo sale con ella.
        events.append({"id": at or datetime.now(timezone.utc).isoformat(), "game": game.name, "game_id": game.id,
                       "title": f"NEXUS · {game.name}", "text": " ".join(lines)[:600], "lines": lines,
                       "fps_gain": fps_gain})
        path = self._events_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(events[-30:], ensure_ascii=False), encoding="utf-8")
        _replace_state(tmp, path)

    @staticmethod
    def _stamp(path):
        if registry_store.is_registry(path):
            stamp = registry_store.last_change(path)
            return None if stamp is None else (stamp, 1, 0)
        try:
            stat = path.stat()
            return stat.st_mtime_ns, stat.st_size, stat.st_ino
        except OSError:
            return None

    def sample_settings(self):
        """Solo metadatos hasta ver dos lecturas estables. Nunca escribir en el juego abierto."""
        if not self._live_files or readonly.active() or not self.profiles.enabled():
            return
        with self._lock:
            for game_id, tracked in self._live_files.items():
                stable = []
                for path, state in tracked.items():
                    stamp = self._stamp(path)
                    if not stamp or stamp == state["saved"] or not 0 < stamp[1] <= formats.MAX_BYTES:
                        state["pending"] = None
                        continue
                    if state["pending"] != stamp:
                        state["pending"] = stamp
                        continue
                    if state["format"] == "registro" and registry_store.is_registry(path):
                        data = {"format": "registro", "entries": registry_store.player_entries(path)}
                    else:
                        if discovery.linked(path) or not self._locations.is_user_path(path):
                            continue
                        data = formats.read_file(path)
                    if (data.get("error") or data["format"] != state["format"]
                            or not data["entries"] or self._stamp(path) != stamp):
                        continue
                    item = dict(data, path=str(path), role=detector.ROLE_PLAYER)
                    item["entries"] = detector.quality_tables.active(item)
                    stable.append((item, state, stamp))
                if stable:
                    self._observe(self._game(game_id), [i for i, _, _ in stable], self._changes(game_id), partial=True)
                    for _, state, stamp in stable:
                        state.update(saved=stamp, pending=None)

    def _observe_session(self, game_id, opening=False):
        """Observar incluso si nadie abrió el análisis o activó AUTO AI. No aplicar ajustes."""
        if readonly.active() or not self.profiles.enabled():
            return
        with self._lock:
            game = self._game(game_id)
            files = self.detector.detect(game, rescan=not opening)["files"]
            self._observe(game, files, self._changes(game_id))
            if opening:
                self._live_files[game_id] = {
                    Path(f["path"]): {"format": f["format"], "saved": self._stamp(Path(f["path"])), "pending": None}
                    for f in files if f.get("role") == detector.ROLE_PLAYER and not f.get("error")
                    and f.get("format") in catalog.WRITABLE_FORMATS
                }

    def follow_step(self, was_open: set, closed_at: dict, now: float, delay: float = 45.0) -> set:
        """Un paso del vigilante: detecta juegos que se cerraron y, pasado un margen, lanza el ciclo."""
        open_now = set(self.library.running())
        try:
            self._session_tick(open_now)               # «modo partida» del controlador (AMD)
            self._session_error = ""
        except Exception as exc:                       # el vigilante nunca debe caerse
            if str(exc) != self._session_error:        # el mismo fallo no se apunta cada 15 segundos
                self._session_error = str(exc)
                self._record("gpu_session.error", error=str(exc))
        for game_id in open_now - was_open:
            self._session_floor[game_id] = datetime.now(timezone.utc).isoformat()
        for game_id in open_now - was_open - set(closed_at):
            self._detector_step(lambda: self.detector.session_started(self._game(game_id)))
        for game_id in open_now:
            if game_id not in self._live_files and self.profiles.enabled():
                self._detector_step(lambda: self._observe_session(game_id, opening=True))
        if open_now:
            try:
                self.coach.watching(open_now)
            except Exception as exc:
                self._record("coach.error", error=str(exc)[:200])
        for game_id in was_open - open_now:
            with self._lock:
                self._live_files.pop(game_id, None)
            closed_at[game_id] = now
        for game_id in list(closed_at):
            if game_id in open_now:
                closed_at.pop(game_id)                 # lo volvieron a abrir: se espera al siguiente cierre
            elif now - closed_at[game_id] >= delay:    # margen para que el juego termine de guardar sus archivos
                closed_at.pop(game_id)
                # Detector, capa 4: lo que cambió durante la partida, si las demás capas no encontraron nada.
                self._detector_step(lambda: self.detector.session_ended(self._game(game_id)))
                self._detector_step(lambda: self._observe_session(game_id))
                try:
                    self.on_game_closed(game_id)
                except Exception as exc:               # el vigilante nunca debe caerse
                    self._record("auto_follow.error", game=game_id, error=str(exc))
                finally:
                    self._session_floor.pop(game_id, None)
                    self.coach.conflicts.discard(game_id)
                    self.coach.seen.pop(game_id, None)
        if not closed_at:
            self._detector_step(lambda: self.detector.ensure_baseline(self.library.games(), open_now))
        return open_now

    def _detector_step(self, step) -> None:
        try:
            step()
        except Exception as exc:                       # la capa 4 nunca debe parar al vigilante
            detector.LOG.exception("[capa 4] error: %s", exc)

    # ---- detector de archivos de configuración: elegir a mano, tabla de todos los juegos y traza

    def set_config_file(self, game_id: str, path: str) -> dict:
        """Elige a mano el archivo de ajustes de un juego: manda sobre todo lo que encuentre el detector."""
        game = self._game(game_id)
        try:
            chosen = self.detector.set_manual(game, path)
        except (ValueError, OSError) as exc:
            raise ConfigError(str(exc))
        self._record("detector.manual", game=game.id, file=chosen["path"])
        return {"chosen": chosen, "report": self.analyze(game.id)}

    def clear_config_file(self, game_id: str) -> dict:
        game = self._game(game_id)
        self.detector.clear_manual(game)
        self._record("detector.manual_cleared", game=game.id)
        return self.analyze(game.id, rescan=True)

    def scan_all(self, rescan: bool = False) -> dict:
        """«Escanear todos mis juegos»: juego | motor | ProjectName | archivo | confianza | capa. Solo lee."""
        rows = self.detector.scan_all(self.library.games(), rescan=rescan)
        return {"rows": rows, "log": str(self._data_dir / "logs" / "config-detector.log")}

    def detector_trace(self, game_id: str) -> dict:
        game = self._game(game_id)
        return {"game_id": game.id, **self.detector.trace(game.id)}

    @_operation("AUTO AI está aplicando cambios")
    def auto_all(self) -> dict:
        """Investiga a fondo cada juego y le aplica AUTO AI por todos los métodos disponibles.

        Lo que no se puede aplicar en un juego se dice; nada se da por optimizado sin comprobar.
        """
        results = [self._auto_one(game) for game in self.library.games()]
        self._record("auto_all", games=len(results),
                     applied=sum(1 for r in results if r["applied"]), problems=sum(len(r["problems"]) for r in results))
        return {"at": datetime.now(timezone.utc).isoformat(), "games": results,
                "note": ("Aplicado no es optimizado: abre cada juego, juega un par de minutos y ciérralo para que "
                         "NEXUS compruebe qué conservó y cómo cambiaron los FPS.")}

    # ---- AUTO AI explora sola: una variable del motor por partida, y solo se queda con las que suben los FPS

    def _fps_target(self) -> float:
        try:
            display = self._graphics._display() if self._graphics is not None else None
            return float((display or {}).get("refresh_hz") or 60)
        except Exception:
            return 60.0

    # ---- objetivo de FPS que pone la persona (si no pone ninguno, valen los Hz de la pantalla)

    def _custom_target(self, game_id: str) -> int | None:
        value = self._changes(game_id).get("fps_target")
        return int(value) if isinstance(value, (int, float)) and FPS_TARGET_MIN <= value <= FPS_TARGET_MAX else None

    def _target_enabled(self, game_id: str) -> bool:
        """El interruptor del objetivo. Si nunca se guardó vale encendido: como antes de la 0.40.1."""
        return self._changes(game_id).get("fps_target_enabled", True) is not False

    def _fps_limit(self, game_id: str) -> tuple[int | None, bool]:
        """Lo que necesita Smart Graphics para el límite de FPS: (número de la persona o None, interruptor)."""
        return self._custom_target(game_id), self._target_enabled(game_id)

    def set_fps_target(self, game_id: str, fps: int | None, enabled: bool = True) -> dict:
        """Guarda el objetivo de FPS de este juego (None lo quita) y su interruptor.

        No cambia nada del juego: el número pasa a ser su límite de FPS la próxima vez que se optimice.
        """
        game = self._game(game_id)
        if fps is not None and not FPS_TARGET_MIN <= fps <= FPS_TARGET_MAX:
            raise ConfigError(f"El objetivo de FPS tiene que estar entre {FPS_TARGET_MIN} y {FPS_TARGET_MAX}.")
        changes = self._changes(game.id)
        changes["fps_target"] = fps
        changes["fps_target_enabled"] = bool(enabled)
        self._save_changes(game.id, changes)
        self._record("fps_target", game=game.id, fps=fps, enabled=bool(enabled))
        return self.optimize_plan(game.id, changes.get("auto_goal") or "auto")

    def _candidates(self, game, report: dict) -> list[tuple[str, str, str]]:
        """(variable, valor, por qué) por orden de efecto esperado. Nunca trazado de rayos. La escala de
        resolución solo entra, y solo al 85 %, cuando el juego ignora su archivo de ajustes."""
        if self.knowledge.learned(game.id).get("engine_forced"):
            return []                        # fuerza sus ajustes desde dentro: no se insiste con Engine.ini
        found = self.engine_vars(game.id)
        if not found.get("available") or not found.get("can_write"):
            return []
        order = ("Shadow", "Lighting", "Effect", "Reflection", "PostProcess", "AmbientOcclusion", "ViewDistance",
                 "SceneDetail")
        own = [n for n in found.get("quality", [])
               if n.split(".")[0] not in ue_exe.STANDARD
               and re.search(r"(QualityLevel|DetailLevel|DistanceLevel)$", n)
               and not re.search(r"RayTracing|Resolution|DLSS|Texture|Mesh|Hair", n)]
        own.sort(key=lambda n: next((i for i, word in enumerate(order) if word in n), len(order)))
        result = [(n, "1", "nivel de calidad propio del juego, probado en 1 (se supone escala 0 a 3)") for n in own]
        counts = report["counts"]
        if not (counts[catalog.MODIFIABLE] + counts[catalog.ACCEPTED] + counts[catalog.VERIFIED]):
            # El juego ignora su archivo normal: se prueban también variables estándar del motor.
            # 0.43: sombras, escala de resolución, niebla y volumétricos, distancia, vegetación, posprocesado
            # y reflejos (ue_exe.EXPLORE), solo las que existen en su ejecutable.
            result += [(e["cvar"], e["value"], e["name"]) for e in found.get("explore", [])]
        locked = self.locked_categories(game.id)
        return [c for c in result if locks.category_of(c[0]) not in locked]       # «No tocar»

    # ---- guía de ajustes: cada ajuste por separado, medido en este PC; decide la persona

    def _guide_active(self, changes: dict) -> bool:
        return bool(changes.get("guide")) and changes["guide"].get("phase") in guide.ACTIVE

    def _guide_plan(self, game, report: dict, waiting: list | None = None) -> tuple[str, list[dict], list[str], str]:
        """(vía, pasos, omitidos, motivo si no se puede probar nada). En `waiting` deja los avisos pendientes de
        las pruebas por Engine.ini que la guía haría si la persona los aceptara."""
        anticheat = report.get("anticheat")
        file_ok = not anticheat or bool(report.get("anticheat_authorized"))
        engine_ok = not anticheat or self.engine_writes_allowed(game.id)
        locked = self.locked_categories(game.id)
        # Controlador de la gráfica y Windows por juego: no tocan los archivos del juego, así que valen
        # también con antitrampas. Van detrás de los ajustes del juego, o solos si no hay otra vía.
        external = [s for s in guide.external_steps(report) if s.get("category") not in locked]
        if not file_ok and not engine_ok:
            if external:
                return guide.DRIVER, external, [], ""
            if self._file_permission_untested(game):
                return "", [], [], (f"El juego usa {anticheat}: en este juego NEXUS solo cambia el controlador de la "
                                    "gráfica y Windows, así que la guía no prueba ajustes del juego.")
            return "", [], [], (f"El juego usa {anticheat}: sin tu permiso para su archivo de ajustes, "
                                "la guía no puede probar ajustes del juego.")
        ignored = self._guide_file_ignored(game)      # el juego devolvió su archivo a su valor en una guía
        steps, skipped = guide.file_steps(report["settings"]) if file_ok and not ignored else ([], [])
        steps = [s for s in steps if s.get("category") not in locked
                 and (s.get("scale_source") != scales.MENU or not (anticheat or locked))]
        if steps:
            return guide.FILE, steps + external, skipped, ""
        if not engine_ok:
            if external:
                return guide.DRIVER, external, skipped, ""
            if ignored:
                return "", [], skipped, (f"{game.name} devuelve su archivo de ajustes a como estaba al cerrarse, y usa "
                                         f"{anticheat}: sin tu permiso aparte para Engine.ini, la guía no tiene otra vía.")
            return "", [], skipped, (f"El juego usa {anticheat}: sin tu permiso aparte para Engine.ini, la guía solo "
                                     "prueba su archivo de ajustes, y NEXUS no encontró ahí ajustes que pueda probar.")
        path = self._engine_path(game, report)
        steps = []
        if self.knowledge.learned(game.id).get("engine_forced"):
            path = None                             # fuerza sus ajustes desde dentro: tampoco la guía insiste
        if ignored and path is not None:            # los mismos grupos de calidad, por Engine.ini
            steps = [s for s in guide.group_steps(report["settings"], str(path)) if s.get("category") not in locked]
            steps = guide.with_definitions(steps, self._scalability_groups(game))     # plan B
        found = self.engine_vars(game.id)
        if found.get("available") and found.get("can_write") and path is not None:
            names = {s["name"] for s in steps}
            own = guide.engine_steps(found, set(found.get("engine_ini") or {}), str(path))
            steps += [s for s in own if locks.category_of(s["cvar"]) not in locked and s["name"] not in names]
        if steps:
            consents = self._changes(game.id).get("risk_consent") or {}
            kept = []
            for step in steps:
                cvars = guide.step_cvars(step)
                assessment = self._assess_cvars(game, cvars, "guide:" + step["id"], step["name"])
                if risk.may_apply(consents, assessment):
                    kept.append(step)
                else:
                    skipped.append(f"{step['name']}: pendiente de que aceptes su aviso de riesgo "
                                   f"({assessment['level_name']})")
                    if waiting is not None and assessment["level"] != risk.RESTRICTED:
                        waiting.append(assessment)
            steps = kept
        if steps:
            return guide.ENGINE, steps[:guide.MAX_STEPS] + external, skipped, ""
        if external:
            return guide.DRIVER, external, skipped, ""
        return "", [], skipped, "NEXUS no ha encontrado ajustes de este juego que pueda probar desde fuera."

    def _scalability_groups(self, game) -> list[dict]:
        """Qué significa cada nivel de calidad en este juego, leído de sus paquetes si no están cifrados.

        Se lee una vez y se guarda con la investigación del juego; con paquetes cifrados no hay
        definiciones y la guía prueba como siempre.
        """
        book = self.notebook.load(game.id)
        internal = book.get("internal")
        if internal is None:
            internal = self.internal_config(game.id)
            book["internal"] = internal
            self.notebook.save(game.id, book)
        return (internal.get("groups") or []) if internal.get("status") == ue_pak.READ else []

    def _guide_file_ignored(self, game) -> str | None:
        """Si una guía comprobó que el juego devuelve su archivo de ajustes a su valor (lo aprendido).

        También se aprende de una guía hecha con una versión anterior que acabó con pruebas rechazadas
        sin ninguna aceptada: así quien ya jugó esas partidas no pierde otra.
        """
        learned = self.knowledge.learned(game.id)
        if learned.get("guide_file_ignored"):
            return learned["guide_file_ignored"]
        steps = (self._changes(game.id).get("guide") or {}).get("steps") or []
        files = [s for s in steps if s.get("kind") == guide.FILE]
        rejected = next((s for s in files if s.get("status") == guide.REJECTED), None)
        if rejected is None or any(s.get("accepted") is True for s in files):
            return None
        return self._learn_file_ignored(game, rejected)

    def _learn_file_ignored(self, game, step: dict) -> str:
        """Recuerda que el juego devolvió una prueba del archivo a su valor (ese ajuste, solo desde el menú)."""
        learned = self.knowledge.learned(game.id)
        day = datetime.now(timezone.utc).strftime("%d-%m-%Y")
        text = (f"Comprobado el {day} con la guía de ajustes: NEXUS puso «{step['name']}» en {step['target_text']} "
                "en el archivo de ajustes y el juego lo devolvió a su valor al cerrarse.")
        learned["guide_file_ignored"] = text
        learned.setdefault("menu_only", {})[step["key"]] = text
        self.knowledge.save(game.id, learned)
        return text

    def _guide_reroute(self, game, changes: dict, step: dict, report: dict) -> list[str]:
        """El juego devolvió a su valor la primera prueba del archivo: la guía no sigue por ahí.

        Si se puede, prueba los mismos ajustes por Engine.ini, que Unreal lee al arrancar (también el que
        acaba de rechazar, porque esa prueba no cuenta). Si no hay otra vía, la guía termina y lo explica:
        no se hace jugar partidas que no van a medir nada.
        """
        g = changes["guide"]
        self._learn_file_ignored(game, step)
        anticheat = report.get("anticheat")
        engine_ok = not anticheat or self.engine_writes_allowed(game.id)
        path = self._engine_path(game, report)
        if engine_ok and path is not None:
            for index, s in enumerate(g["steps"]):
                if s["kind"] == guide.FILE and s["status"] in (guide.PENDING, guide.REJECTED):
                    g["steps"][index] = guide.to_engine(s, str(path))
            guide.with_definitions(g["steps"], self._scalability_groups(game))       # plan B
            g["route"] = guide.ENGINE
            self._record("guide.reroute", game=game.id, setting=step["id"])
            return [f"{game.name} devolvió «{step['name']}» a su valor al cerrarse: esa prueba no cuenta. La guía sigue "
                    "con los mismos ajustes por Engine.ini, que el juego lee al arrancar."]
        message = (f"{game.name} devuelve sus ajustes a como estaban al cerrarse: la guía no puede probarlos cambiando "
                   "su archivo y, sin tu permiso aparte para Engine.ini, no hay otra vía. La guía se ha detenido."
                   if anticheat else
                   f"{game.name} devuelve sus ajustes a como estaban al cerrarse: la guía no puede probarlos cambiando "
                   "su archivo y no ha encontrado su Engine.ini. La guía se ha detenido.")
        g.update(phase=guide.FINISHED, current=None, finished_at=datetime.now(timezone.utc).isoformat(),
                 message=message)
        self._save_changes(game.id, changes)
        self._record("guide.finished", game=game.id, reason="file_ignored")
        return [message]

    def _withdraw_auto_tests(self, game) -> list[str]:
        """Retira las pruebas de AUTO AI aún sin medir: la guía necesita una configuración fija."""
        changes = self._changes(game.id)
        items = (changes.get("engine_ini") or {}).get("items") or {}
        pending = [key for key, item in items.items() if item.get("test") and not item.get("checked")]
        if not pending:
            return []
        names = [f"{items[key]['cvar']}={items[key]['value']}" for key in pending]
        for key in pending:
            items.pop(key)
        self._rebuild_engine(game, changes)
        self._record("guide.withdraw_auto", game=game.id, tests=names)
        return names

    def _guide_write_external(self, game, changes: dict, step: dict) -> None:
        """La prueba de un ajuste del controlador o de Windows. Lo anterior queda guardado para deshacerlo."""
        if step["kind"] == guide.DRIVER and step.get("vendor") not in (None, gpu_driver.NVIDIA):
            driver = self._gpu_drivers.get(step["vendor"])
            if driver is None:
                raise ValueError("el controlador de la gráfica ya no está disponible")
            previous = self._gpu_mine(game, changes, driver, step["key"])     # lo que NEXUS tenía puesto, o None
            step["own_change"], step["before_state"] = previous is None, previous
            try:
                self._gpu_set(game, driver, step["key"], step["target"], changes)
            except ConfigError as exc:
                raise ValueError(str(exc)) from exc
            return
        if step["kind"] == guide.DRIVER:
            names = [p.name for p in self._executables(game)]
            try:
                result = self._nvidia.write(names, step["key"], step["target"])
            except NvidiaError as exc:
                raise ValueError(str(exc)) from exc
            step["own_change"] = step["key"] not in (changes.get("nvidia") or {})
            step["before_state"] = result["before"]
            changes.setdefault("nvidia", {}).setdefault(step["key"], result["before"])   # el estado ORIGINAL
            if not result["confirmed"]:
                raise ValueError("el controlador no guardó el cambio")
            return
        executables = self._executables(game)
        if not executables or self._windows_values is None:
            raise ValueError("no se identificó el ejecutable del juego")
        result = self._windows_values(str(executables[0]), {step["key"]: step["target"]})
        if not changes.get("windows"):
            changes["windows"] = {"executable": result["executable"], "before": result["before"]}
        step["before_state"] = windows_prefs.parse(result["before"] or "").get(step["key"])
        if not result["confirmed"]:
            raise ValueError("Windows no guardó la preferencia")

    def _guide_revert_external(self, game, changes: dict, step: dict) -> None:
        """Deja como estaba el ajuste del controlador o de Windows que se estaba probando."""
        try:
            if step["kind"] == guide.DRIVER and step.get("vendor") not in (None, gpu_driver.NVIDIA):
                driver = self._gpu_drivers.get(step["vendor"])
                if driver is None:
                    raise ValueError("el controlador de la gráfica ya no está disponible")
                if step.get("own_change"):
                    self._gpu_unset(game, driver, step["key"], changes)
                else:                                   # NEXUS ya lo tenía cambiado: vuelve a ese valor
                    self._gpu_set(game, driver, step["key"], step.get("before_state"), changes)
                return
            if step["kind"] == guide.DRIVER:
                names = [p.name for p in self._executables(game)]
                self._nvidia.restore(names, step["key"], step.get("before_state") or {})
                if step.get("own_change"):
                    (changes.get("nvidia") or {}).pop(step["key"], None)
                return
            saved = changes.get("windows")
            if saved and self._windows_restore_value is not None:
                result = self._windows_restore_value(saved["executable"], step["key"], step.get("before_state"))
                if (result.get("after") or None) == (saved.get("before") or None):
                    changes["windows"] = None          # la cadena ha quedado como al principio
        except (NvidiaError, ConfigError, OSError, ValueError) as exc:
            step["revert_problem"] = str(exc)

    def _guide_write(self, game, changes: dict, step: dict) -> None:
        """Escribe la prueba de un paso, con copia del original para «Restaurar todo»."""
        if step["kind"] in guide.EXTERNAL:
            self._guide_write_external(game, changes, step)
            return
        path = Path(step["file"])
        if step["kind"] == guide.FILE:
            backup = self._backup_for(game.id, path, changes)
            changes.setdefault("file_backups", {})[backup.name] = str(path)
            before = self._write_one(path, step["section"], step["key"], step["target"], backup)["before"]
            step.update(before=before, before_text=guide.LEVELS.get(before, before))
            return
        saved = changes.get("engine_ini") or self._engine_blank(game, path)
        cvars = guide.step_cvars(step)
        saved["items"]["guide:" + step["id"]] = {"name": step["name"], "cvar": step["cvar"], "value": step["target"],
                                                 "cvars": cvars, "test": True, "checked": True, "guide": True}
        changes["engine_ini"] = saved
        engine_ini.write(path, cvars, saved)

    def _guide_revert(self, game, changes: dict, step: dict) -> None:
        """Deja el ajuste de una prueba como estaba antes de probarlo."""
        if step["kind"] in guide.EXTERNAL:
            self._guide_revert_external(game, changes, step)
            return
        if step["kind"] == guide.FILE:
            path = Path(step["file"])
            try:
                if verifier.read_value(path, step["section"], step["key"]) != step["before"]:
                    self._write_one(path, step["section"], step["key"], step["before"],
                                    self._backup_for(game.id, path, changes))
            except (verifier.VerifyError, OSError, ValueError) as exc:
                step["revert_problem"] = str(exc)
            return
        ((changes.get("engine_ini") or {}).get("items") or {}).pop("guide:" + step["id"], None)
        self._rebuild_engine(game, changes)

    def _guide_accepted(self, step: dict, report: dict) -> bool | None:
        """¿Conservó el juego el valor de la prueba? None si no hay forma de saberlo."""
        if step["kind"] in guide.EXTERNAL:
            return True          # lo aplica el controlador o Windows, y ya se releyó al escribirlo
        if step["kind"] == guide.FILE:
            try:
                return verifier.read_value(Path(step["file"]), step["section"], step["key"]) == step["target"]
            except (OSError, ValueError):
                return None
        if step.get("group"):
            return None       # grupo de calidad por Engine.ini: el juego guarda su propio valor; solo vale la medición
        seen = next((s["value"] for s in report["settings"] if s["key"].lower() == step["cvar"].lower()
                     and s.get("format") == "ini" and Path(s["file"]).name.lower() != "engine.ini"), None)
        return None if seen is None else _same_value(seen, step["target"])

    def _guide_next(self, game, changes: dict) -> list[str]:
        """Escribe la siguiente prueba pendiente o da la guía por terminada. Guarda el estado."""
        g = changes["guide"]
        now = datetime.now(timezone.utc).isoformat()
        lines = []
        for index, step in enumerate(g["steps"]):
            if step["status"] != guide.PENDING:
                continue
            if step["kind"] == guide.ENGINE and not self._engine_step_allowed(game, changes, step):
                step.update(status=guide.FAILED, problem="pendiente de que aceptes su aviso de riesgo (el permiso "
                                                         "ya no está)")
                lines.append(guide.result_line(step))
                continue
            try:
                self._guide_write(game, changes, step)
            except (verifier.VerifyError, OSError, ValueError) as exc:
                step.update(status=guide.FAILED, problem=str(exc))
                lines.append(guide.result_line(step))
                continue
            step.update(status=guide.IN_TEST, written_at=now, since=max(now, g["seen"]), sessions=0)
            g["current"] = index
            g["message"] = (f"En prueba: {step['name']}, {step['before_text']} → {step['target_text']}. Juega una "
                            "partida y cierra el juego: NEXUS lo mide y lo deja como estaba.")
            self._save_changes(game.id, changes)
            return lines + [g["message"]]
        g.update(phase=guide.FINISHED, current=None, finished_at=now,
                 message="Guía terminada: marca los ajustes que te compensen y pulsa «Aplicar los marcados».")
        self._save_changes(game.id, changes)
        self._record("guide.finished", game=game.id)
        return lines + [g["message"]]

    def _advance_guide(self, game) -> list[str]:
        """Tras una partida: mide la referencia o la prueba en curso, la deshace y prepara la siguiente."""
        changes = self._changes(game.id)
        g = changes.get("guide")
        if not g or g.get("phase") not in guide.ACTIVE or self._running(game.id):
            return []
        # Antitrampas conocido con la guía ya en marcha y sin su permiso: la guía se queda en pausa, sin
        # escribir la prueba siguiente ni deshacer la que hay. Con el permiso, sigue donde estaba.
        # Una guía solo del controlador y de Windows no toca archivos del juego: el antitrampas no la para.
        frozen = None if g.get("route") == guide.DRIVER else \
            self._frozen_by_anticheat(game, engine=g.get("route") == guide.ENGINE)
        if frozen:
            paused = GUIDE_PAUSED.format(frozen)
            if g.get("message") != paused:
                g["message"] = paused
                self._save_changes(game.id, changes)
                return [paused]
            return []
        since = g["since"] if g["phase"] == guide.REFERENCE else g["steps"][g["current"]]["since"]
        rows = [r for r in self._history(game.id) if r.get("ts", "") > since]
        if not any(r.get("ts", "") > g["seen"] for r in rows):
            return []                                   # no se ha jugado desde la última vez
        report = self.analyze(game.id)                  # antes se cierran otras comprobaciones pendientes
        changes = self._changes(game.id)
        g = changes["guide"]
        g["seen"] = max(r["ts"] for r in rows)
        if g["phase"] == guide.REFERENCE:
            stats = verifier.fps_stats(rows)
            if not stats["enough"]:
                g["message"] = ("La partida de referencia fue demasiado corta: juega otra un poco más larga y "
                                "cierra el juego.")
                self._save_changes(game.id, changes)
                return [g["message"]]
            g.update(reference=stats, phase=guide.TESTING, reference_measure=pcfit.measure(rows))
            self._profile(game, report)
            return [f"Referencia medida: {stats['fps_avg']} FPS de media."] + self._guide_next(game, changes)
        step = g["steps"][g["current"]]
        step["sessions"] = step.get("sessions", 0) + 1
        after = verifier.fps_stats(rows, minimum=verifier.QUICK_SAMPLES)
        result = verifier.impact(g["reference"], after)
        evaluation = verifier.evaluate_change(g["reference"], after, (changes.get("coach") or {}).get("initial"))
        result["evaluation"] = evaluation
        result["verdict"] = {"keep": verifier.IMPACT_GAIN, "restore": verifier.IMPACT_LOSS,
                             "review": verifier.IMPACT_LOSS, "flat": verifier.IMPACT_NONE}.get(
                                 evaluation["state"], verifier.IMPACT_UNCLEAR)
        accepted = self._guide_accepted(step, report)
        if (accepted is not False and result["verdict"] == verifier.IMPACT_UNCLEAR
                and step["sessions"] < guide.MAX_SESSIONS):
            step["result"] = result
            g["message"] = (f"{step['name']}: la diferencia todavía no es clara. Juega otra partida con la misma "
                            "prueba.")
            self._save_changes(game.id, changes)
            return [g["message"]]
        step.update(result=result, accepted=accepted,
                    status=(guide.REJECTED if accepted is False else
                            guide.UNCLEAR if result["verdict"] == verifier.IMPACT_UNCLEAR else guide.MEASURED))
        if step["status"] == guide.MEASURED:
            # 0.42: la misma regla que AUTO AI. En la guía decide la persona: aquí solo se avisa de lo que empeora.
            drop = adaptive.visual_drop(step.get("before"), step.get("target"))[0]
            step["judgement"] = adaptive.judge(result, g.get("reference_measure"), pcfit.measure(rows), drop,
                                               changes.get("auto_goal") or "auto")
            self._learn_test(game, {**step, "cvar": step.get("cvar") or step.get("key"), "value": step.get("target"),
                                    "fps_before": result.get("fps_before"), "fps_after": result.get("fps_after"),
                                    "low_before": result.get("low_before"), "low_after": result.get("low_after")},
                             step["judgement"], False, source="guide")
        self._guide_revert(game, changes, step)
        self._record("guide.step", game=game.id, setting=step["id"], status=step["status"],
                     verdict=result["verdict"], fps_delta=result["fps_delta"])
        lines = [guide.result_line(step)]
        # La primera prueba del archivo, rechazada y ninguna aceptada antes: el juego pisa su archivo.
        if step["status"] == guide.REJECTED and step["kind"] == guide.FILE and not any(
                s.get("kind") == guide.FILE and s.get("accepted") is True for s in g["steps"]):
            lines += self._guide_reroute(game, changes, step, report)
            if g["phase"] == guide.FINISHED:
                return lines
        return lines + self._guide_next(game, changes)

    def guide_status(self, game_id: str) -> dict:
        """La guía de ajustes de un juego. Si se jugó desde la última vez, primero mide lo pendiente."""
        game = self._game(game_id)
        if not readonly.active():          # consultar (GET) no mide ni escribe la prueba siguiente: lo hace el bucle
            with self._lock:
                lines = self._advance_guide(game)
                if lines:
                    self._push_event(game, lines)
        changes = self._changes(game.id)
        g = changes.get("guide")
        status = {"game": {"id": game.id, "name": game.name}, "guide": g, "running": self._running(game.id),
                  "active": self._guide_active(changes), "message": (g or {}).get("message") or "",
                  "previous": guide.previous_results(changes, self.knowledge.learned(game.id)),
                  "learned": bool(self.knowledge.learned(game.id)) or bool(g),
                  "note": ("Mide en partidas normales, no en una escena repetida: juega en zonas parecidas para que "
                           "la comparación sea justa. No mide la calidad visual: eso lo decides tú mirando el juego.")}
        if status["active"]:
            status.update(available=True, reason="", count=len(g["steps"]), names=[s["name"] for s in g["steps"]])
            return status
        route, steps, skipped, reason = self._guide_plan(game, self.report(game.id))
        status.update(available=bool(steps), reason=reason, route=route, count=len(steps),
                      names=[s["name"] for s in steps], skipped=skipped)
        return status

    @_operation("La guía de ajustes está escribiendo una prueba")
    def guide_start(self, game_id: str) -> dict:
        """Empieza la guía: primero una partida de referencia sin cambios."""
        game = self._game(game_id)
        with self._lock:
            if self._running(game.id):
                raise ConfigError(f"Cierra {game.name} antes de empezar la guía.")
            changes = self._changes(game.id)
            if self._guide_active(changes):
                raise ConfigError("La guía ya está en marcha en este juego.")
            if changes.get("experiment"):
                raise ConfigError("Hay un experimento en marcha en este juego: termínalo o cancélalo antes.")
            report = self.analyze(game.id)
            reason = self._guide_plan(game, report)[3]
            if reason:
                raise ConfigError(reason)
            withdrawn = self._withdraw_auto_tests(game)
            route, steps, skipped, reason = self._guide_plan(game, self.analyze(game.id) if withdrawn else report)
            if not steps:
                raise ConfigError(reason)
            now = datetime.now(timezone.utc).isoformat()
            message = "Primero, una partida de referencia sin cambios: juega una partida normal y cierra el juego."
            if withdrawn:
                message = (f"La prueba pendiente de AUTO AI ({', '.join(withdrawn)}) se ha retirado para medir bien. "
                           + message)
            changes = self._changes(game.id)
            changes["guide"] = {"phase": guide.REFERENCE, "route": route, "started_at": now, "since": now,
                                "seen": now, "reference": None, "steps": steps, "current": None,
                                "skipped": skipped, "withdrawn": withdrawn, "finished_at": None, "message": message}
            self._save_changes(game.id, changes)
            self._record("guide.start", game=game.id, route=route, steps=[s["id"] for s in steps],
                         withdrawn=withdrawn)
        return self.guide_status(game.id)

    def guide_forget(self, game_id: str) -> dict:
        """Olvida lo que NEXUS aprendió en este PC sobre un juego, para repetir la guía desde cero.

        No toca el juego ni deshace lo aplicado (eso es «Restaurar todo»): solo aparta lo comprobado (qué
        obedece el juego y qué devuelve a su valor) y el resultado de la última guía. Lo que trae NEXUS de
        fábrica para ese juego se queda.
        """
        game = self._game(game_id)
        with self._lock:
            changes = self._changes(game.id)
            if self._guide_active(changes):
                raise ConfigError("Detén la guía antes de olvidar lo aprendido.")
            forgot = self.knowledge.forget(game.id)
            ident = re.sub(r"[^A-Za-z0-9_.-]", "_", game.id)
            (self._data_dir / "game_config" / "observed" / (ident + ".json")).unlink(missing_ok=True)
            if changes.get("guide"):
                changes["guide"] = None
                self._save_changes(game.id, changes)
                forgot = True
            self._record("guide.forget", game=game.id, forgot=forgot)
            self.analyze(game.id)
        return self.guide_status(game.id)

    def guide_stop(self, game_id: str) -> dict:
        """Detiene la guía: lo que estaba en prueba vuelve a como estaba; lo medido se conserva."""
        game = self._game(game_id)
        with self._lock:
            if self._running(game.id):
                raise ConfigError(f"Cierra {game.name} antes de detener la guía.")
            self.analyze(game.id)
            changes = self._changes(game.id)
            if not self._guide_active(changes):
                raise ConfigError("La guía no está en marcha.")
            g = changes["guide"]
            reverted = False
            if g.get("current") is not None and g["steps"][g["current"]]["status"] == guide.IN_TEST:
                step = g["steps"][g["current"]]
                self._guide_revert(game, changes, step)
                step["status"] = guide.PENDING
                reverted = True
            g.update(phase=guide.FINISHED, current=None, finished_at=datetime.now(timezone.utc).isoformat(),
                     message=("Guía detenida: lo que estaba en prueba ha vuelto a como estaba." if reverted
                              else "Guía detenida."))
            self._save_changes(game.id, changes)
            self._record("guide.stop", game=game.id)
        return self.guide_status(game.id)

    @_operation("Aplicando los ajustes que elegiste")
    def guide_apply(self, game_id: str, ids: list[str]) -> dict:
        """Aplica, de lo medido, solo lo que la persona marcó. Con copia: «Restaurar todo» lo deshace."""
        game = self._game(game_id)
        with self._lock:
            if self._running(game.id):
                raise ConfigError(f"Cierra {game.name} antes de aplicar ajustes.")
            self.analyze(game.id)
            changes = self._changes(game.id)
            g = changes.get("guide")
            if not g:
                raise ConfigError("No hay ninguna guía de ajustes en este juego.")
            if g.get("phase") != guide.FINISHED:
                raise ConfigError("Termina o detén la guía antes de aplicar ajustes.")
            wanted = set(ids or [])
            chosen = [step for step in g["steps"] if step["id"] in wanted and step["status"] in guide.SELECTABLE]
            if not chosen:
                raise ConfigError("Marca al menos un ajuste medido.")
            done, problems = [], []
            for step in chosen:
                path = Path(step["file"])
                try:
                    if step["kind"] in guide.EXTERNAL:
                        self._guide_write_external(game, changes, step)
                        step["status"] = guide.APPLIED
                        done.append(f"{step['name']}: {step['before_text']} → {step['target_text']}")
                        continue
                    if step["kind"] == guide.ENGINE and not self._engine_step_allowed(game, changes, step):
                        problems.append(f"{step['name']}: pendiente de que aceptes su aviso de riesgo")
                        continue
                    if step["kind"] == guide.FILE:
                        backup = self._backup_for(game.id, path, changes)
                        changes.setdefault("file_backups", {})[backup.name] = str(path)
                        if verifier.read_value(path, step["section"], step["key"]) != step["target"]:
                            self._write_one(path, step["section"], step["key"], step["target"], backup)
                        self._note_written(changes, str(path), step["section"], step["key"], step["target"])
                    else:
                        saved = changes.get("engine_ini") or self._engine_blank(game, path)
                        cvars = guide.step_cvars(step)
                        saved["items"]["guide:" + step["id"]] = {
                            "name": step["name"], "cvar": step["cvar"], "value": step["target"], "cvars": cvars,
                            "test": True, "checked": True, "decided": "kept", "guide": True}
                        changes["engine_ini"] = saved
                        engine_ini.write(path, cvars, saved)
                    step["status"] = guide.APPLIED
                    done.append(f"{step['name']}: {step['before_text']} → {step['target_text']}")
                except (verifier.VerifyError, OSError, ValueError) as exc:
                    problems.append(f"{step['name']}: {exc}")
            g["message"] = "Aplicado lo que marcaste. «Restaurar todo» lo deshace."
            if any(step.get("group") and step["status"] == guide.APPLIED for step in chosen):
                g["message"] = ("Aplicado lo que marcaste. Lo aplicado por Engine.ini manda sobre el menú del juego: "
                                "«Restaurar todo» lo deshace y te devuelve el control desde el menú.")
            self._save_changes(game.id, changes)
            self._record("guide.apply", game=game.id, applied=done, problems=problems)
        status = self.guide_status(game.id)
        status.update(applied=done, problems=problems)
        return status

    def _rebuild_engine(self, game, changes: dict) -> None:
        """Rehace el Engine.ini desde su original con solo lo que sigue en vigor."""
        saved = changes.get("engine_ini")
        if not saved:
            return
        path = Path(saved["path"])
        before = engine_ini.read(path, saved.get("section") or engine_ini.SECTION)    # lo que hay escrito ahora
        engine_ini.restore(saved)
        known = {i["id"]: i for i in self.knowledge.for_game(
            game.id, self.report(game.id).get("engine") or {}).get("engine_overrides", [])}
        for key, mine in list(saved["items"].items()):
            if mine.get("test"):
                engine_ini.write(path, mine.get("cvars") or {mine["cvar"]: mine["value"]}, saved)
            elif mine.get("cvars"):
                engine_ini.write(path, mine["cvars"], saved)          # exactamente lo que se aceptó y aplicó
            elif key in known:
                # De versiones anteriores (sin los valores guardados): se conserva lo que había escrito, nunca la
                # receta de hoy, que pudo cambiar después de aceptarse (auditoría 0.41).
                kept = {k: before[k.lower()] for k in known[key]["cvars"] if k.lower() in before}
                if kept:
                    engine_ini.write(path, kept, saved)
                    mine["cvars"] = kept
                else:
                    saved["items"].pop(key)
            else:
                saved["items"].pop(key)
        changes["engine_ini"] = saved if saved["items"] else None
        self._save_changes(game.id, changes)

    FILE_IGNORED_AFTER = 2       # pruebas devueltas por el juego, sin ninguna conservada, para dar el archivo por ignorado

    def _drop_clean_backup(self, game, path: Path) -> None:
        """Si en ese archivo ya no queda nada escrito por NEXUS, su copia sobra: «Restaurar todo» no debe
        pisar después lo que el juego o la persona hayan cambiado por su cuenta."""
        changes = self._changes(game.id)
        if path.name.lower() == "gameusersettings.ini":
            return                                          # esa copia la lleva Smart Graphics
        if any(str(item.get("file")) == str(path) for item in (changes.get("written") or {}).values()):
            return
        if str((changes.get("experiment") or {}).get("file")) == str(path):
            return
        backup = self._backup_for(game.id, path, changes)
        if (changes.get("file_backups") or {}).get(backup.name) == str(path):
            backup.unlink(missing_ok=True)
            changes["file_backups"].pop(backup.name, None)
            self._save_changes(game.id, changes)

    @staticmethod
    def _quality_ok(last):
        stats = last["after"]
        target = last["quality_target"]
        fps, low = stats.get("fps_avg"), stats.get("fps_1pct_low_avg")
        return bool(stats.get("enough") and fps and low and verifier.reliable_lows(stats) and fps >= target * .97
                    and low >= max(target * .8, fps * UNSTABLE_RATIO))

    def _explore_files(self, game, goal: str = "auto", lim: dict | None = None,
                       *, menu_only=False, finish_only=False, from_library=False, quality_target=None,
                       session_stats=None, fps_goal=None) -> dict:
        """AUTO AI en juegos que no son de Unreal: prueba sola, de uno en uno, los ajustes del archivo del
        juego de los que sabe qué valores admiten. Escribe un escalón menos, espera a que el juego se abra y
        se cierre, relee y decide: se queda solo lo que el juego conservó y subió los FPS. Si el juego devolvió
        su valor, el ajuste queda como «solo menú» y NEXUS no deja rastro. Lo que no sabe escribir con
        seguridad lo salta sin decir nada. Nadie tiene que hacer nada a mano."""
        result = {"decisions": [], "started": None, "message": "", "gains": []}
        report = self.analyze(game.id)                      # cierra la prueba pendiente si el juego ya se cerró
        changes = self._changes(game.id)
        tests = changes["file_tests"] = changes.get("file_tests") or {"done": {}}
        running = self._running(game.id)
        # 1) decidir sobre la prueba que acaba de concluir
        last = changes.get("last_result") or {}
        if last.get("auto") and not last.get("auto_decided"):
            path, name = Path(last["file"]), last.get("name") or last["key"]
            if not last.get("kept"):
                trial_history.record(tests, last, "solo_menu")
                result["decisions"].append(f"{name}: el juego devolvió su valor ({last.get('value_after_game')}); "
                                           "NEXUS no lo vuelve a tocar.")
            elif last.get("quality_target") and self._quality_ok(last):
                trial_history.record(tests, last, "quality")
                self._note_written(changes, last["file"], last["section"], last["key"], last["target"], last["before"])
                result["decisions"].append(f"{name} {last['before']} → {last['target']}. "
                                           f"Más calidad con {last['after']['fps_avg']} FPS estables.")
            elif not last.get("quality_target") and self._performance_ok(last):
                # La misma regla que con las variables del motor: se queda lo que sube la media, o lo que quita
                # bajones (1 % más lento) sin perder media.
                trial_history.record(tests, last, "kept")
                self._note_written(changes, last["file"], last["section"], last["key"], last["target"], last["before"])
                if last.get("effect") == "sube los FPS":
                    if last.get("fps_delta") is not None:
                        result["gains"].append(last["fps_delta"])
                    result["decisions"].append(f"{name} {last['before']} → {last['target']} se queda: "
                                               f"+{last.get('fps_delta')} FPS.")
                else:
                    result["decisions"].append(
                        f"{name} {last['before']} → {last['target']} se queda: menos bajones (1 % más bajo de "
                        f"{last['baseline']['fps_1pct_low_avg']} a {last['after']['fps_1pct_low_avg']} FPS) "
                        "sin perder media.")
            elif running:
                result["message"] = "El juego está abierto: AUTO AI decide al cerrarlo."
                return result
            else:
                why = ("sin medición suficiente" if last.get("fps_delta") is None
                       else "resultado incierto" if last.get("effect") == "resultado incierto"
                       else f"{last['fps_delta']:+} FPS, sin mejora")
                try:
                    if verifier.read_value(path, last["section"], last["key"]) == last["target"]:
                        self._write_one(path, last["section"], last["key"], last["before"],
                                        self._backup_for(game.id, path, changes))
                    trial_history.record(tests, last, "reverted")
                    result["decisions"].append(f"{name} vuelve a {last['before']}: {why}.")
                except (verifier.VerifyError, OSError, ValueError) as exc:
                    trial_history.record(tests, last, "problem")
                    result["decisions"].append(f"{name}: no se pudo devolver a {last['before']} ({exc}).")
            last["auto_decided"] = True
            self._save_changes(game.id, changes)
            self._drop_clean_backup(game, path)
            changes = self._changes(game.id)
            tests = changes["file_tests"] = changes.get("file_tests") or {"done": {}}
            outcomes = trial_history.results_for(tests, last["file"])
            # Tras revertir una prueba hay que volver a medir el estado restaurado.
            if from_library and trial_history.outcome(tests, last) in ("reverted", "problem"):
                return result
            if outcomes.count("solo_menu") >= self.FILE_IGNORED_AFTER and not {"kept", "quality"}.intersection(outcomes) \
                    and "reverted" not in outcomes:
                learned = self.knowledge.learned(game.id)
                ignored_files = learned.setdefault("ignored_files", {})
                if str(path).casefold() not in ignored_files:
                    learned["file_ignored"] = (
                        f"Probado por AUTO AI el {datetime.now(timezone.utc).strftime('%d-%m-%Y')}: el juego devolvió a su "
                        f"valor {outcomes.count('solo_menu')} ajustes escritos en su archivo. Ignora su archivo: sus "
                        "ajustes solo se cambian desde su menú.")
                    ignored_files[str(path).casefold()] = learned["file_ignored"]
                    self.knowledge.save(game.id, learned)
                    result["decisions"].append("Este juego ignora su archivo de ajustes: NEXUS deja de escribir en él.")
                return result
        # 2) ¿toca probar otro?
        if finish_only or (goal == "ultra" and not quality_target):
            return result
        if running:
            result["message"] = "El juego está abierto: AUTO AI no prueba nada nuevo hasta que lo cierres."
            return result
        pending = changes.get("experiment")
        if pending or changes.get("batch"):
            result["message"] = ("Pendiente de medir" + (f": {pending['name']}" if pending else " lo aplicado") +
                                 ". Juega una partida y ciérrala: NEXUS lo comprueba sola al cerrar.")
            return result
        if self.knowledge.for_game(game.id, report.get("engine") or {}).get("file_ignored"):
            return result
        lim = lim or priority.limits(None, None)
        # Una correlación no identifica la categoría. Con bloqueos, protección o perfil manual se omite.
        allow_inferred = (goal == "auto" and not report.get("anticheat")
                          and not self.locked_categories(game.id) and self.profiles.enabled())
        eligible = report["settings"]
        if menu_only:
            eligible = [s for s in eligible if (s.get("scale") or {}).get("source") == scales.MENU]
        steps, _ = guide.scale_steps(eligible, limit=None, textures=not quality_target and priority.wants_textures(lim),
                                     learned_presets=allow_inferred and not quality_target, upward=bool(quality_target), scoped=True)
        locked = self.locked_categories(game.id)
        from collections import Counter
        occurrences = Counter((s["file"], s["key"]) for s in report["settings"])

        by_location = {self._written_key(x["key"], x["file"], x["section"]): x for x in eligible}
        def available(step):
            ident = self._written_key(step["key"], step["file"], step["section"])
            if not quality_target:
                start = quality.original(changes, ident, step["before"])
                if quality.next_value(by_location[ident].get("scale"), start, step["before"], goal) != step["target"]:
                    return False
            # Unknown sections with a repeated name can be presets, fallbacks or backups.
            if occurrences[step["file"], step["key"]] > 1 and not re.fullmatch(
                    r"(?i)(graphics|render|renderer|video|display|graphicssettings|scalabilitygroups)", step["section"]):
                return False
            outcome = trial_history.outcome(tests, step)
            if outcome is None:
                return True
            # Continue only from a verified step on the exact same setting.
            if not from_library or goal not in ("max_fps", "ultra") or outcome not in ("quality", "kept"):
                return False
            written = changes.get("written") or {}
            item = (written.get(self._written_key(step["key"], step["file"], step["section"]))
                    or written.get(self._written_key(step["key"], step["file"])) or {})
            return (item.get("file") == str(step["file"]) and item.get("value") == step["before"]
                    and item.get("section") == step["section"])

        steps = [s for s in steps if available(s) and s["category"] not in locked
                 and (s.get("scale_source") != scales.MENU or allow_inferred)
                 and not self.is_locked_key(game.id, s["key"])]
        if quality_target:
            sheet = sheets.for_game(game)
            def value(step):
                row = sheet.get(step["category"], {})
                return (row.get("visual") or 2) - (row.get("cost") or 2), -priority.relief(step["category"], lim)
            steps.sort(key=value, reverse=True)
        else:
            steps, _ = priority.order(steps, lim, sheet=sheets.for_game(game))
        result["order"] = [s["name"] for s in steps]
        if from_library and not quality_target and session_stats and fps_goal:
            group = self._rapid_begin(game, report, steps, lim, goal, fps_goal, session_stats, tests)
            if group:
                result["message"] = f"En prueba conjunta para tu próxima partida: {group['name']}."
                result["decisions"].append(result["message"])
                return result
        for step in steps:
            try:
                self.start_experiment(game.id, step["key"], step["target"], file=step["file"], section=step["section"])
            except ConfigError:
                trial_history.record(tests, step, "skipped")      # no se puede con seguridad: se salta sin avisar
                continue
            changes = self._changes(game.id)
            if not changes.get("experiment"):
                continue
            changes["experiment"]["auto"] = True
            if from_library:
                changes["experiment"]["library_auto"] = True
                changes["experiment"]["library_goal"] = goal
                if session_stats and session_stats.get("enough"):
                    changes["experiment"]["baseline"] = session_stats
                if quality_target:
                    changes["experiment"]["quality_target"] = quality_target
            changes["file_tests"] = tests
            self._save_changes(game.id, changes)
            result["message"] = (f"En prueba para tu próxima partida: {step['name']} {step['before_text']} → "
                                 f"{step['target_text']}. NEXUS lo comprueba sola al cerrar el juego.")
            result["decisions"].append(result["message"])
            return result
        changes = self._changes(game.id)
        changes["file_tests"] = tests
        self._save_changes(game.id, changes)
        return result

    def _performance_ok(self, last):
        return verifier.evaluate_change(last.get("baseline") or {}, last.get("after") or {},
                                        last.get("original"))["positive"]

    @staticmethod
    def _steadier(last: dict) -> bool:
        """Menos bajones sin perder media: el 1 % más lento sube de forma clara y la media no cae."""
        base, after, delta = last.get("baseline") or {}, last.get("after") or {}, last.get("fps_delta")
        low_before, low_after = base.get("fps_1pct_low_avg"), after.get("fps_1pct_low_avg")
        if delta is None or not base.get("fps_avg") or not low_before or not low_after:
            return False
        return verifier.evaluate_change(base, after, last.get("original"))["positive"] and verifier.clear_low_gain(base, after)

    def _explore(self, game, goal: str = "auto", lim: dict | None = None) -> dict:
        result = {"decisions": [], "started": None, "message": "", "gains": []}
        report = self.report(game.id)
        if (report.get("engine") or {}).get("name") != "Unreal Engine":
            return result
        changes = self._changes(game.id)
        last = changes.get("last_result") or {}
        if changes.get("experiment") or (last.get("auto") and not last.get("auto_decided")):
            return self._explore_files(game, goal, lim, menu_only=True, finish_only=True)
        saved = changes.get("engine_ini") or {}
        items = saved.get("items") or {}
        running = self._running(game.id)
        # Antitrampas sin permiso para Engine.ini (p. ej. conocido después de empezar a probar): lo que
        # está en prueba no se quita solo; se queda como está hasta que la persona decida.
        frozen = self._frozen_by_anticheat(game, engine=True)
        # 1) decidir sobre lo ya medido: se queda solo lo que subió los FPS
        dropped = False
        for key, mine in list(items.items()):
            if not (mine.get("test") and mine.get("checked")) or mine.get("decided"):
                continue
            delta, before = mine.get("fps_delta"), mine.get("fps_before") or 0
            step = max(3.0, before * 0.05)
            faster = (mine["verdict"] == verifier.RISES if mine.get("verdict") in (verifier.RISES, verifier.FLAT)
                      else delta is not None and delta >= step)
            low_before, low_after = mine.get("low_before"), mine.get("low_after")
            steadier = (delta is not None and delta > -step and low_before and low_after
                        and low_after - low_before >= max(3.0, low_before * 0.10))
            # 0.42: una sola regla también para lo que pierde: bajones (1 % low), tirones y calidad visual.
            judgement = self._judge_test(mine, faster, goal)
            mine["judgement"] = judgement
            gain = ((mine.get("evaluation") or {}).get("positive", False)
                    and mine.get("accepted") is not False and not judgement["warnings"])
            if not gain and judgement["decision"] == adaptive.KEEP:
                judgement["decision"] = adaptive.UNCLEAR
                judgement["reasons"] = [(mine.get("evaluation") or {}).get("message", "Faltan mediciones")]
            self._learn_test(game, mine, judgement, gain, source="auto_ai")
            if gain:
                mine["decided"] = "kept"
                if faster and delta is not None:
                    result["gains"].append(delta)
                result["decisions"].append(
                    f"{ue_exe.described(mine['cvar'], mine['value'])} se queda: +{delta} FPS." if faster else
                    f"{ue_exe.described(mine['cvar'], mine['value'])} se queda: menos bajones "
                    f"(1 % más bajo de {low_before} a {low_after} FPS) sin perder media.")
            elif running or frozen:
                continue
            else:
                items.pop(key)
                dropped = True
                why = ("el juego no la obedeció" if mine.get("accepted") is False
                       else "sin medición suficiente" if delta is None
                       else " ".join(judgement["warnings"]).rstrip(".") if judgement["warnings"]
                       else f"{delta:+} FPS, sin mejora")
                result["decisions"].append(f"{ue_exe.described(mine['cvar'], mine['value'])} se quita: {why}.")
        if dropped:
            self._rebuild_engine(game, changes)
        elif result["decisions"]:
            self._save_changes(game.id, changes)
        # 2) ¿toca probar otra?
        changes = self._changes(game.id)
        items = (changes.get("engine_ini") or {}).get("items") or {}
        if running:
            result["message"] = "El juego está abierto: AUTO AI no prueba nada nuevo hasta que lo cierres."
            return result
        waiting = [v for v in items.values() if not v.get("checked")]
        if waiting or changes.get("batch"):
            names = ", ".join(ue_exe.described(v['cvar'], v['value']) if v.get("test") else v["name"] for v in waiting)
            unclear = next((v["waiting"] for v in waiting if v.get("waiting")), "")
            result["message"] = unclear or ("Pendiente de medir" + (f": {names}" if names else " lo aplicado") +
                                            ". Juega una partida y ciérrala: NEXUS lo comprueba sola al cerrar.")
            return result
        stats = verifier.fps_stats(self._history(game.id)[-120:])
        # Objetivo apagado: la referencia para saber cuándo parar vuelven a ser los Hz de la pantalla.
        custom = self._custom_target(game.id) if self._target_enabled(game.id) else None
        screen = self._fps_target()
        target = float(custom) if custom else screen
        # Con V-Sync (todo menos MAX FPS) el juego no pasa de los Hz de la pantalla: un objetivo mayor no se
        # puede alcanzar, y perseguirlo solo serviría para seguir bajando la calidad.
        capped = bool(custom) and goal != "max_fps" and custom > screen
        if capped:
            target = screen
        # 0.43: antes de probar nada por Engine.ini en un juego que ignora su archivo, saber por qué puerta entra.
        waits = self._door_step(game, report, goal, stats, result)
        if waits:
            result["message"] = waits
            return result
        if self.knowledge.learned(game.id).get("engine_forced"):
            result["message"] = ENGINE_FORCED
            return result
        stats = verifier.fps_stats(self._history(game.id)[-120:])    # sin la partida de la sonda, si la hubo
        changes = self._changes(game.id)
        items = (changes.get("engine_ini") or {}).get("items") or {}
        if not stats["enough"]:
            result["message"] = ("Todavía no hay FPS medidos de este juego: juega una partida para que AUTO AI sepa "
                                 "si hace falta probar más opciones.")
            return result
        low = stats.get("fps_1pct_low_avg")
        unstable = bool(low) and low < stats["fps_avg"] * UNSTABLE_RATIO
        if goal == "ultra":
            result["message"] = ("Objetivo ULTRA QUALITY: AUTO AI no prueba opciones que bajen la calidad "
                                 f"(media de {stats['fps_avg']} FPS).")
            return result
        if goal == "max_fps":
            pass                                   # sin tope: sigue mientras quede algo que suba los FPS
        elif capped and stats["fps_avg"] >= target * 0.97 and not unstable:
            result["message"] = (
                f"Con V-Sync el juego no pasa de los {target:.0f} Hz de tu pantalla y ya llegas "
                f"({stats['fps_avg']} FPS de media; tu objetivo es {custom}) con FPS estables"
                + (f" (1 % más bajo: {low})" if low else "") + ": AUTO AI no baja más la calidad.")
            return result
        elif custom and stats["fps_avg"] >= target * 0.97 and not unstable:
            result["message"] = (
                f"Ya alcanzas tu objetivo de {custom} FPS ({stats['fps_avg']} FPS de media) y los FPS son estables "
                f"(1 % más bajo: {low}): AUTO AI no baja más la calidad." if low else
                f"Ya alcanzas tu objetivo de {custom} FPS ({stats['fps_avg']} FPS de media) y los FPS son estables: "
                "AUTO AI no baja más la calidad.")
            return result
        elif stats["fps_avg"] >= target * 0.97 and not unstable:
            result["message"] = (f"Ya alcanzas el objetivo ({stats['fps_avg']} FPS de media para una pantalla de "
                                 f"{target:.0f} Hz) y los FPS son estables"
                                 + (f" (1 % más bajo: {low})" if low else "") + ": AUTO AI no baja más la calidad.")
            return result
        why = (f"Objetivo MAX FPS: media de {stats['fps_avg']} FPS y se busca más" if goal == "max_fps" else
               f"Media de {stats['fps_avg']} FPS (objetivo {target:.0f})" if stats["fps_avg"] < target * 0.97 else
               f"La media llega al objetivo ({stats['fps_avg']} FPS) pero hay bajones (1 % más bajo: {low} FPS)")
        if game.anticheat() and not self.engine_writes_allowed(game.id):
            result["message"] = (f"El juego usa {game.anticheat()}: AUTO AI solo prueba variables del motor con tu "
                                 "permiso aparte para Engine.ini.")
            return result
        if goal == "auto" and not game.anticheat() and any(
                (s.get("scale") or {}).get("source") == scales.MENU for s in report.get("settings", [])):
            attempt = self._explore_files(game, goal, lim, menu_only=True)
            if attempt.get("message") or attempt.get("decisions"):
                return attempt
        tested = {t["cvar"].lower() for t in self.knowledge.learned(game.id).get("engine_tests", [])}
        current = {v["cvar"].lower() for v in items.values() if v.get("test")}
        fresh = [c for c in self._candidates(game, report) if c[0].lower() not in tested | current]
        consents = changes.get("risk_consent") or {}
        waiting = []
        option = None
        budget = adaptive.VISUAL_BUDGET.get(goal, 1)
        fresh = [c for c in fresh if (self._visual_drop(c[0], c[1])[0] or 0) <= budget]
        # 0.43 (C): primero lo que más alivia lo que limita este PC; lo que no puede ayudar no se prueba.
        fresh, unhelpful = priority.order(fresh, lim or priority.limits(None, None),
                                          category=lambda c: locks.category_of(c[0]) or "", sheet=sheets.for_game(game))
        result["order"] = [ue_exe.described(c[0], c[1]) for c in fresh]
        for candidate in fresh:
            assessment = self._assess_cvars(game, {candidate[0]: candidate[1]}, risk.cvar_id(candidate[0], candidate[1]),
                                            ue_exe.described(candidate[0], candidate[1]))
            if risk.may_apply(consents, assessment):
                option = candidate
                break
            if assessment["level"] != risk.RESTRICTED:
                waiting.append(assessment)
        result["risk_waiting"] = waiting
        if option is None:
            result["message"] = (f"{why}. AUTO AI tiene {len(waiting)} opciones pendientes de que aceptes su aviso de "
                                 "riesgo: no las prueba sin tu permiso." if waiting else
                                 f"{why}. En este PC limita el procesador: las opciones que quedan solo descargan la "
                                 "gráfica y AUTO AI no las prueba." if unhelpful else
                                 f"{why}. No quedan opciones que AUTO AI pueda probar sola en este juego.")
            return result
        try:
            self.engine_try(game.id, option[0], option[1])
        except ConfigError as exc:
            result["message"] = str(exc)
            return result
        result["started"] = {"cvar": option[0], "value": option[1], "why": option[2]}
        result["message"] = (f"{why}. AUTO AI deja en prueba {ue_exe.described(option[0], option[1])}. Juega una partida y "
                             "ciérrala: al cerrar, NEXUS mide y la quita sola si no mejora.")
        return result

    # ---- avisos de riesgo de las modificaciones gráficas (0.41)

    def _steam_dir(self) -> Path | None:
        scanner = self.library.scanner("steam") if hasattr(self.library, "scanner") else None
        return getattr(scanner, "steam_path", None)

    def _play_modes(self, game) -> dict:
        if getattr(game, "launcher", "") != "steam":
            return steam_appinfo.play_modes(None)
        return steam_appinfo.play_modes(steam_appinfo.load(self._steam_dir(), game.app_id))

    def _risk_context(self, game) -> dict:
        return risk.context(game, self._play_modes(game))

    def _assess_cvars(self, game, cvars: dict, mod_id: str, name: str, ctx: dict | None = None) -> dict:
        return risk.assess({"id": mod_id, "name": name, "method": "engine_ini", "keys": dict(cvars)},
                           ctx or self._risk_context(game))

    def _risk_rows(self, game, plan: dict, overrides: list[dict], changes: dict) -> dict:
        """Clasifica cada fila que cambia algo y dice qué falta por aceptar."""
        ctx = self._risk_context(game)
        consents = changes.get("risk_consent") or {}
        known = {o["id"]: o for o in overrides}
        pending, restricted = [], []
        for row in plan["rows"]:
            if not row.get("changes"):
                continue
            if row["method"] == optimizer.ENGINE:
                item = known.get((row.get("engine") or {}).get("id"), {})
                if (row.get("engine") or {}).get("enable"):
                    mod = {"id": "engine:" + str(item.get("id")), "name": row["name"], "method": "engine_ini",
                           "keys": item.get("cvars") or {}}
                else:
                    mod = {"id": "engine-off:" + str(item.get("id")), "name": row["name"], "method": "restore"}
            elif row["method"] == optimizer.FILE:
                f = row.get("file") or {}
                method = self._setting_method(f) if f.get("key") else "menu"
                if method == "engine_ini":
                    mod = {"id": risk.cvar_id(f["key"], f.get("target")), "name": row["name"], "method": method,
                           "keys": {f["key"]: f.get("target")}}
                else:
                    mod = {"id": "menu:" + str(f.get("key") or row["name"]), "name": row["name"], "method": method}
            elif row["method"] == optimizer.WINDOWS:
                mod = {"id": "windows:" + row["name"], "name": row["name"], "method": "windows"}
            else:
                mod = {"id": "driver:" + row["name"], "name": row["name"], "method": "driver"}
            assessment = risk.assess(mod, ctx)
            assessment["consented"] = risk.consented(consents, assessment)
            assessment["may_apply"] = risk.may_apply(consents, assessment)
            row["risk"] = assessment
            if assessment["level"] == risk.RESTRICTED:
                restricted.append(assessment)
            elif not assessment["may_apply"]:
                pending.append(assessment)
        return {"text": risk.WARNING_TEXT, "mode_text": ctx["mode_text"], "anticheat": ctx["anticheat"],
                "policy_url": ctx.get("policy_url"), "pending": pending, "restricted": restricted}

    @staticmethod
    def _setting_method(setting: dict) -> str:
        """«menu» si es una opción que el juego guarda desde su menú; «engine_ini» si es una variable del motor."""
        if setting.get("format") == "gvas":
            return "save"
        key = str(setting.get("key") or "")
        if key.lower().startswith("sg."):                 # grupos de calidad: lo mismo que escribe el menú
            return "menu"
        name = Path(str(setting.get("file") or setting.get("path") or "")).name.lower()
        section = str(setting.get("section") or "").strip("[] ").lower()
        if name in ENGINE_LEVEL_FILES or section in ENGINE_LEVEL_SECTIONS:
            return "engine_ini"
        return "menu"

    def _assess_setting(self, game, setting: dict, value, ctx: dict | None = None) -> dict:
        key = str(setting.get("key") or "")
        method = self._setting_method(setting)
        if method == "engine_ini":
            return self._assess_cvars(game, {key: value}, risk.cvar_id(key, value), ue_exe.described(key, value), ctx)
        return risk.assess({"id": "menu:" + key, "name": setting.get("name") or key, "method": method},
                           ctx or self._risk_context(game))

    def _engine_step_allowed(self, game, changes: dict, step: dict) -> bool:
        a = self._assess_cvars(game, guide.step_cvars(step), "guide:" + step["id"], step["name"])
        return risk.may_apply(changes.get("risk_consent") or {}, a)

    def _store_consent(self, game, assessments: list[dict]) -> None:
        changes = self._changes(game.id)
        store = changes.setdefault("risk_consent", {})
        now = datetime.now(timezone.utc).isoformat()
        for a in assessments:
            store[a["id"]] = {"fingerprint": a["fingerprint"], "level": a["level"], "name": a.get("name", ""),
                              "at": now, "text_version": risk.TEXT_VERSION}
        self._save_changes(game.id, changes)
        self._record("risk.consent", game=game.id, accepted=[a["id"] for a in assessments],
                     levels=[a["level"] for a in assessments])

    def _pending_assessments(self, game) -> dict[str, dict]:
        """Todas las modificaciones de este juego que hoy necesitarían aviso, por identificador."""
        out: dict[str, dict] = {}
        changes = self._changes(game.id)
        report = self.report(game.id)
        consents = changes.get("risk_consent") or {}
        ctx = self._risk_context(game)
        # Recetas de Engine.ini que algún objetivo aplicaría (las que aún no están puestas).
        for item in self._engine_overrides(game, report, changes):
            if item.get("active") or not item.get("modes"):
                continue
            a = risk.assess({"id": "engine:" + str(item["id"]), "name": item["name"], "method": "engine_ini",
                             "keys": item.get("cvars") or {}}, ctx)
            if not risk.may_apply(consents, a) and a["level"] != risk.RESTRICTED:
                out.setdefault(a["id"], a)
        tested = {t["cvar"].lower() for t in self.knowledge.learned(game.id).get("engine_tests", [])}
        waiting: list[dict] = []
        if not self._guide_active(changes):
            self._guide_plan(game, report, waiting)               # lo que probaría la guía de ajustes
        for a in waiting:
            out.setdefault(a["id"], a)
        probe = None if changes.get("door_test") else self._door_needed(game, report)
        for cvar, value, _ in ([(probe[0], probe[1], "")] if probe else []) + self._candidates(game, report):
            if cvar.lower() in tested:
                continue
            a = self._assess_cvars(game, {cvar: value}, risk.cvar_id(cvar, value), ue_exe.described(cvar, value))
            if not risk.may_apply(changes.get("risk_consent") or {}, a) and a["level"] != risk.RESTRICTED:
                out.setdefault(a["id"], a)
        return out

    def risk_review(self, game_id: str) -> dict:
        """Lo que espera el permiso de la persona en este juego, con el texto del aviso."""
        game = self._game(game_id)
        ctx = self._risk_context(game)
        changes = self._changes(game.id)
        given = [{"id": k, **v} for k, v in (changes.get("risk_consent") or {}).items()]
        return {"text": risk.WARNING_TEXT, "mode_text": ctx["mode_text"], "anticheat": ctx["anticheat"],
                "policy_url": ctx.get("policy_url"), "pending": list(self._pending_assessments(game).values()),
                "given": given}

    def risk_consent(self, game_id: str, ids: list[str], accept: bool = True) -> dict:
        """Guarda (o retira) el consentimiento de la persona para estas modificaciones, tal como son ahora."""
        game = self._game(game_id)
        with self._lock:
            if accept:
                ids = list(dict.fromkeys(str(i) for i in ids))          # sin repetidos
                known = self._pending_assessments(game)
                chosen = [known[i] for i in ids if i in known]
                if not chosen:
                    raise ConfigError("No hay avisos pendientes con esos identificadores.")
                self._store_consent(game, chosen)
                ignored = [i for i in ids if i not in known]          # nunca se aceptan en silencio a medias
            else:
                ignored = []
                changes = self._changes(game.id)
                for i in ids:
                    (changes.get("risk_consent") or {}).pop(i, None)
                self._save_changes(game.id, changes)
                self._record("risk.consent_removed", game=game.id, ids=list(ids))
        return {**self.risk_review(game.id), "ignored": ignored}

    def risk_check(self, game_id: str, cvar: str, value: str, file: str = "", section=None) -> dict:
        """Clasificación de una variable concreta con su valor, antes de probarla. No cambia nada.
        Con `file`, la de ese ajuste del archivo del juego (lo que probaría un experimento)."""
        game = self._game(game_id)
        cvar, value = cvar.strip(), value.strip()
        setting = next((x for x in self.report(game.id)["settings"] if x["key"] == cvar and x["file"] == file
                        and (section is None or x["section"] == section)),
                       None) if file else None
        a = (self._assess_setting(game, setting, value) if setting else
             self._assess_cvars(game, {cvar: value}, risk.cvar_id(cvar, value), ue_exe.described(cvar, value)))
        consents = self._changes(game.id).get("risk_consent") or {}
        ctx = self._risk_context(game)
        return {**a, "consented": risk.consented(consents, a), "may_apply": risk.may_apply(consents, a),
                "text": risk.WARNING_TEXT, "mode_text": ctx["mode_text"], "anticheat": ctx["anticheat"],
                "policy_url": ctx.get("policy_url")}

    def intel(self, game_id: str) -> dict:
        """Ficha universal del juego: identidad, motor, plataforma, formatos, protecciones y capacidades."""
        from nexus_agent.modules.game_center.library import launcher_name
        game = self._game(game_id)
        report = self.analyze(game.id)
        changes = self._changes(game.id)
        ctx = self._risk_context(game)
        overrides = self._engine_overrides(game, report, changes)
        assessments = [risk.assess({"id": "engine:" + o["id"], "name": o["name"], "method": "engine_ini",
                                    "keys": o.get("cvars") or {}}, ctx) for o in overrides]
        executables = self._executables(game, report.get("engine"))
        main = executables[0] if executables else None
        return gameintel.build(game, report, modes=self._play_modes(game), risk_context=ctx, assessments=assessments,
                               main_exe=main, launcher_name=launcher_name(getattr(game, "launcher", "")),
                               engine_tests=self.knowledge.learned(game.id).get("engine_tests", []))

    def _record(self, action: str, **detail) -> None:
        if readonly.blocked(f"audit:{action}"):
            return
        if self._audit is not None:
            self._audit.record("game_config", action, **detail)

    def _running(self, game_id: str) -> bool:
        try:
            return game_id in self.library.running()
        except Exception:
            return False

    def _executables(self, game, engine: dict | None = None) -> list[Path]:
        """Ejecutables del juego, con lo que diga su lanzador por delante (ver engines.find_executables)."""
        return engines.find_executables(game.install_dir, engine or engines.detect_engine(game.install_dir),
                                        hints=getattr(game, "exe_hints", ()))

    def _report_path(self, game_id: str) -> Path:
        return self.root / "reports" / (re.sub(r"[^A-Za-z0-9_.-]", "_", game_id) + ".json")

    def _game(self, game_id: str):
        try:
            return self.library.get(game_id)
        except KeyError:
            raise KeyError(f"Juego desconocido: {game_id}")

    # ---- análisis (solo lectura)

    def analyze(self, game_id: str, rescan: bool = False) -> dict:
        game = self._game(game_id)
        # Dónde guarda sus ajustes: lo decide el detector (capas, validación, caché y elección a mano).
        detection = self.detector.detect(game, rescan=rescan)
        engine = detection["engine"]
        executables = self._executables(game, engine)
        anticheat = game.anticheat()
        # Primero se cierran las comprobaciones pendientes: lo que enseñen (verificado o
        # solo menú) tiene que verse ya en este mismo informe.
        early = self._changes(game.id)
        batch_check = self._check_batch(game, early)
        experiment_status = self._experiment_status(game, early)
        knowledge = self.knowledge.for_game(game.id, engine)

        # Ya leídos y validados; las preferencias de Unity en el registro vienen incluidas si tienen ajustes.
        files = [dict(item) for item in detection["files"]]
        # Aprender mirando: si la persona cambió algo en el menú del juego, se apunta qué clave cambió y a qué.
        if not self.profiles.enabled():
            knowledge = {**knowledge, "observed": {}, "observed_locations": {}, "preset_events": {}, "visual_menu": {}}
        elif not readonly.active() and self._observe(game, files, early):
            knowledge = self.knowledge.for_game(game.id, engine)

        authorized = bool(anticheat) and self.file_writes_allowed(game.id)
        if authorized and (engine or {}).get("name") != "Unreal Engine" and not early.get("allow_untested_file"):
            authorized = False
        if anticheat and not authorized:
            write = {"allowed": False,
                     "reason": (f"el juego usa {anticheat}: sus archivos de ajustes solo se tocarían con tu "
                                "confirmación expresa para este juego")}
        else:
            write = {"allowed": True, "reason": ""}
        player_paths = {str(f["path"]).casefold() for f in files if f.get("role") == detector.ROLE_PLAYER}
        if player_paths and player_paths.issubset(knowledge.get("ignored_files", {})):
            knowledge["file_ignored"] = knowledge["ignored_files"][sorted(player_paths)[0]]
        settings = catalog.build_settings(files, knowledge, write)
        counts = {state: sum(1 for s in settings if s["state"] == state)
                  for state in catalog.SETTING_STATES}

        # --- método 1: archivos del juego
        if not files:
            files_method = {"state": "SIN_DATOS", "summary": "No se encontró ningún archivo de ajustes de este juego."}
        elif knowledge["file_ignored"]:
            files_method = {"state": "BLOQUEADO", "summary": knowledge["file_ignored"]}
        elif counts[catalog.VERIFIED]:
            files_method = {"state": "VERIFICADO",
                            "summary": (f"{counts[catalog.VERIFIED]} ajustes con efecto medido y "
                                        f"{counts[catalog.ACCEPTED]} aceptados por el juego.")}
        elif counts[catalog.ACCEPTED]:
            files_method = {"state": "ACEPTADO",
                            "summary": (f"{counts[catalog.ACCEPTED]} ajustes que el juego conservó tras cambiarlos "
                                        "NEXUS; su efecto en los FPS aún no está medido.")}
        elif counts[catalog.MODIFIABLE]:
            files_method = {"state": "MODIFICABLE",
                            "summary": (f"{counts[catalog.MODIFIABLE]} ajustes con mecanismo de escritura conocido "
                                        "del motor; falta verificar que este juego los conserva.")}
        elif anticheat and settings:
            files_method = {"state": "RESTRINGIDO", "summary": write["reason"][:1].upper() + write["reason"][1:] + "."}   # sin capitalize(): no pasa «Easy Anti-Cheat» a minúsculas
        elif settings:
            files_method = {"state": "DETECTADO",
                            "summary": "Ajustes detectados; sin mecanismo de escritura probado para este formato."}
        else:
            files_method = {"state": "SIN_DATOS",
                            "summary": "Hay archivos, pero ninguno con ajustes gráficos reconocibles."}

        # --- método 2: NVIDIA
        nvidia = self._nvidia.read([p.name for p in executables]) if executables else {
            "available": False, "reason": "No se identificó el ejecutable del juego"}
        if not nvidia.get("available"):
            nvidia["state"], nvidia["note"] = "NO_DISPONIBLE", nvidia.get("reason", "")
        elif nvidia.get("has_own_profile"):
            nvidia["state"] = "MODIFICABLE"
            nvidia["note"] = ("NEXUS puede cambiar estas opciones del controlador para este juego y restaurarlas. "
                              "No depende del antitrampas: las aplica el controlador, no se toca el juego.")
        else:
            nvidia["state"] = "LECTURA"
            nvidia["note"] = ("Este juego no tiene perfil propio en el controlador: se leen los valores generales. "
                              "NEXUS todavía no crea perfiles nuevos.")

        # --- método 3: Windows
        windows = self._windows([str(p) for p in executables]) if executables else {
            "available": False, "reason": "No se identificó el ejecutable del juego"}
        windows["state"] = "MODIFICABLE" if windows.get("available") else "NO_DISPONIBLE"
        # Las otras opciones de Windows por juego (0.40): si se pueden escribir y si hay pantalla con HDR.
        windows["can_write_values"] = bool(windows.get("available")) and self._windows_values is not None
        windows["hdr_display"] = self._hdr_display()
        # --- método 2, común a los tres fabricantes (0.40): el controlador de la gráfica con la que se juega
        gpu = self._gpu_method(game, executables, nvidia, windows)
        # Opciones de arranque de Steam (solo lectura): pueden cambiar el rendimiento sin que el menú lo diga.
        from_steam = str(getattr(game, "launcher", "")).lower() == "steam"
        launch_options = steam_launch.read(self._locations.steam if from_steam else None, getattr(game, "app_id", None))

        # --- método 4: menú del juego
        menu = list(knowledge["menu_recommendations"])
        # Sin identificadores de cuenta en lo que se enseña: «UserSettings-76561198….sav» → «UserSettings-….sav».
        opaque = [re.sub(r"\d{10,}", "…", f["name"]) for f in files if f["opaque"]]
        if opaque and not menu:
            menu.append("El juego guarda ajustes en archivos binarios propios (" + ", ".join(opaque[:4]) +
                        "): lo que esté ahí solo se puede cambiar desde su menú.")
        menu_method = {"state": "RECOMENDACION" if menu else "SIN_DATOS", "items": menu}

        rows = self._history(game.id)
        compatibility = (
            "Solo recomendaciones: el juego ignora los cambios externos en sus archivos" if knowledge["file_ignored"]
            else "Ajustes verificados en este juego" if counts[catalog.VERIFIED]
            else "Ajustes aceptados por el juego, efecto sin medir" if counts[catalog.ACCEPTED]
            else "Ajustes modificables sin verificar" if counts[catalog.MODIFIABLE]
            else "Antitrampas: optimización por controlador y Windows" if anticheat and not authorized
            else "Solo lectura" if settings else "Sin ajustes reconocibles: necesita investigación")
        report = {
            "game": {"id": game.id, "name": game.name, "launcher": game.launcher},
            "analyzed_at": datetime.now(timezone.utc).isoformat(),
            "install_dir": str(game.install_dir),
            "engine": engine,
            "executables": [p.name for p in executables],
            "anticheat": anticheat,
            "anticheat_authorized": authorized,
            "compatibility": compatibility,
            "config_files": [{k: item[k] for k in ("path", "name", "size", "role", "origin", "format", "error")}
                             | {"entries": len(item["entries"]), "opaque": item["opaque"],
                                "confidence": item.get("confidence"), "layer": item.get("layer"),
                                "keys": item.get("keys", [])[:6]} for item in files],
            "detection": {
                "engine": engine.get("name") or "unknown", "project": engine.get("project"),
                "company": engine.get("company"), "manual": detection["manual"], "source": detection["source"],
                "confidence": detection["best"]["confidence"] if detection["best"] else None,
                "layer": detection["best"]["layer"] if detection["best"] else None,
                "rejected": [{"path": r["path"], "reason": r["reason"]} for r in detection["rejected"][:40]],
            },
            "settings": settings,
            "counts": counts,
            "methods": {"game_files": files_method, "nvidia": nvidia, "windows": windows, "game_menu": menu_method,
                        "gpu_driver": gpu},
            "blocked": [
                "Ejecutables, DLL y paquetes de datos del juego: nunca se modifican.",
                "Mecanismos antitrampas: no se tocan, descifran ni evitan.",
                "«Ajustes óptimos» de NVIDIA App: NVIDIA no publica cómo aplicarlos.",
            ] + (["Forzar versiones de DLSS desde el controlador: excluido en juegos con antitrampas."] if anticheat else []),
            "diagnosis": diagnosis.diagnose(rows),
            "launch_options": launch_options,
            "benchmark_hint": any(BENCHMARK_HINT.search(e["key"]) for f in files for e in f["entries"]),
            "knowledge": {"sources": knowledge["sources"], "notes": knowledge["notes"],
                          "engine_hints": len(knowledge["engine_known"])},
            "phase": ("Fases 1 y 2: descubrir, leer y cambiar de forma reversible, un ajuste cada vez. "
                      "Analizar no modifica nada."),
        }
        changes = self._changes(game.id)
        report["batch_check"] = batch_check
        report["experiment"] = experiment_status
        report["applied"] = {
            "nvidia": [{"key": key, "before": before} for key, before in changes.get("nvidia", {}).items()],
            "windows": changes.get("windows"),
            # AMD e Intel: lo cambiado en el controlador (con cómo estaba) y, en AMD, los ajustes del juego
            "gpu_driver": {vendor: [{"key": key, "before": before} for key, before in keys.items()]
                           for vendor, keys in (changes.get("gpu_driver") or {}).items() if keys},
            "gpu_profile": {vendor: dict(keys) for vendor, keys in (changes.get("gpu_profile") or {}).items() if keys},
        }
        report["can_write_nvidia"] = bool(nvidia.get("available") and nvidia.get("has_own_profile"))
        if gpu.get("vendor") == gpu_driver.NVIDIA:
            report["can_write_gpu_driver"] = report["can_write_nvidia"]
            report["gpu_driver_writable"] = sorted(WRITABLE_NVIDIA)
        else:
            report["gpu_driver_writable"] = sorted(s["key"] for s in gpu.get("settings", []) if s.get("writable"))
            report["can_write_gpu_driver"] = bool(gpu.get("available")) and bool(report["gpu_driver_writable"])
        # Mismos datos que el bloque de optimización: lo hecho por Engine.ini también cuenta aquí.
        report["ladder"] = self._ladder(game, report, changes, overrides=self._engine_overrides(game, report, changes))
        report["in_force"] = self._in_force(changes)
        report["engine_counts"] = {
            "accepted": sum(1 for i in report["in_force"] if i["source"] == "engine_ini"),
            "verified": sum(1 for i in report["in_force"] if i["source"] == "engine_ini" and i["verified"]),
        }
        report["nvidia_writable"] = sorted(WRITABLE_NVIDIA)
        if readonly.active():              # en una lectura el análisis se usa y no se guarda
            return report
        with self._lock:
            path = self._report_path(game.id)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
            _replace_state(tmp, path)
        return report

    # ---- método 1: experimento sobre un ajuste del archivo del juego

    def _experiment_status(self, game, changes: dict) -> dict | None:
        experiment = changes.get("experiment")
        if not experiment:
            return None
        if experiment.get("group_items"):
            return {**experiment, "state": "JUGANDO" if self._running(game.id) else "ESPERANDO",
                    "message": f"En prueba conjunta para tu próxima partida: {experiment['name']}."}
        status = verifier.evaluate(experiment, self._history(game.id), self._running(game.id))
        if status["state"] != "CONCLUIDO" or readonly.active():   # en una lectura se enseña, y lo guarda el bucle
            return status
        # Concluido: lo aprendido se guarda para ESTE juego y el experimento se cierra.
        learned = self.knowledge.learned(game.id)
        text = verifier.evidence(status)
        menu = "menu_only_save" if str(experiment.get("file") or "").lower().endswith(".sav") else "menu_only"
        bucket = {"VERIFICADO": "verified", "ACEPTADO": "accepted"}.get(status["result"], menu)
        trial_history.remember(learned, status, bucket, text)
        learned.setdefault(bucket, {})[status["key"]] = text
        for other in ("verified", "accepted", menu):
            if other != bucket:
                learned.get(other, {}).pop(status["key"], None)
        learned.setdefault("experiments", []).append({
            k: status.get(k) for k in ("key", "file", "section", "before", "target", "written_at", "kept", "value_after_game",
                                       "baseline", "after", "fps_delta", "effect")})
        self.knowledge.save(game.id, learned)
        changes["experiment"] = None
        changes["last_result"] = status
        self._save_changes(game.id, changes)
        self._record("experiment.result", game=game.id, key=status["key"], kept=status["kept"],
                     effect=status["effect"], fps_delta=status["fps_delta"])
        return status

    @_operation("Probando un ajuste del juego")
    @_locked
    def start_experiment(self, game_id: str, key: str, value: str, anticheat_ack: bool = False,
                         file: str = "", accept_risk: bool = False, section: str | None = None) -> dict:
        game = self._game(game_id)
        if (self._changes(game.id).get("coach") or {}).get("trial"):
            raise ConfigError("Ya hay una prueba en curso.")
        if self._guide_active(self._changes(game.id)):
            raise ConfigError("La guía de ajustes está en marcha en este juego: termínala o detenla antes.")
        report = self.analyze(game.id)
        if report["experiment"] and report["experiment"]["state"] != "CONCLUIDO":
            raise ConfigError("Ya hay un experimento en marcha en este juego: termina o cancélalo antes.")
        if self._running(game.id):
            raise ConfigError(f"{game.name} está abierto: ciérralo antes, porque sobrescribe su archivo al salir.")
        candidates = [s for s in report["settings"] if s["key"] == key and (not file or s["file"] == file)
                      and (section is None or section == s["section"])]
        if len({(s["file"], s["section"]) for s in candidates}) < len(candidates) or (
                file and len(candidates) > 1):
            raise ConfigError("Hay varias coincidencias para ese ajuste. No se ha modificado nada.")
        setting = next((s for s in candidates if s["format"] == "ini"), candidates[0] if candidates else None)
        if setting is None:
            raise ConfigError("Ese ajuste no está en el catálogo de este juego.")
        if setting["state"] == catalog.MENU_ONLY:
            raise ConfigError("Ya se comprobó que el juego ignora ese ajuste: solo se cambia desde su menú.")
        if detector.is_read_only(setting.get("role")):
            raise ConfigError(f"Ese archivo es de {setting['role']}: NEXUS lo lee, pero no lo cambia.")
        in_save = setting["format"] == "gvas"
        if in_save and setting["state"] == catalog.DETECTED:
            raise ConfigError("Ese valor del guardado no es de un tipo que NEXUS pueda cambiar con seguridad.")
        if (setting["format"] not in (*catalog.WRITABLE_FORMATS, "gvas")
                or not (self._locations.is_user_path(Path(setting["file"]))
                        or (setting["format"] == "registro" and registry_store.is_registry(setting["file"])))):
            raise ConfigError("Solo se prueban ajustes de los archivos de ajustes del jugador.")
        if report["anticheat"] and not (anticheat_ack or report.get("anticheat_authorized")):
            raise ConfigError(f"El juego usa {report['anticheat']}: hace falta tu confirmación expresa para "
                              "tocar su archivo de ajustes.")
        if setting.get("menu_transitions") and (setting["category"] in self.locked_categories(game.id)
                or not scales.accepts(setting.get("scale"), value)):
            raise ConfigError("El ajuste está bloqueado o falta confirmar su escala.")
        if (setting.get("preset_transitions") or setting.get("preset_source")) and not scales.accepts(setting.get("scale"), value):
            raise ConfigError("El orden de los niveles no está confirmado para ese valor.")
        if value == setting["value"]:
            raise ConfigError("El ajuste ya tiene ese valor.")
        if in_save:
            if not ue_save.can_write(setting.get("value_type") or "", setting["value"], value):
                raise ConfigError("Ese valor no se puede escribir en el guardado sin cambiar su estructura: tiene que "
                                  "ser del mismo tipo y ocupar lo mismo que el actual.")
        elif setting["format"] != "ini":
            # Fuera de los INI no vale «un número parecido»: solo un valor de la escala que NEXUS conoce
            # (motor, propio archivo o aprendido mirando). Si no la conoce, no escribe.
            if not scales.accepts(setting.get("scale"), value):
                raise ConfigError("NEXUS no sabe con seguridad qué valores admite este ajuste: no lo escribe.")
        elif not (verifier.valid_value(setting["value"], value, setting.get("known_values"))
                  or scales.accepts(setting.get("scale"), value)):
            raise ConfigError("Valor no admitido para este ajuste.")
        # Una variable del motor que ya está en Engine.ini (o Scalability.ini, Game.ini…) no es una opción del menú:
        # necesita su aviso igual que cualquier otra (auditoría 0.41).
        assessment = self._assess_setting(game, setting, value)
        if not risk.may_apply(self._changes(game.id).get("risk_consent") or {}, assessment):
            if assessment["level"] == risk.RESTRICTED or not accept_risk:
                raise RiskConsentRequired(assessment)
            self._store_consent(game, [assessment])
        backup = self._backup_for(game.id, Path(setting["file"]))
        self._remember_backup(game.id, backup, Path(setting["file"]))
        try:
            experiment = verifier.start(setting, value, backup, self._history(game.id))
        except (verifier.VerifyError, OSError) as exc:
            raise ConfigError(str(exc))
        self._note_own_write(Path(setting["file"]), setting["section"], setting["key"], experiment["before"], value)
        changes = self._changes(game.id)
        changes["experiment"] = experiment
        self._save_changes(game.id, changes)
        self._record("experiment.start", game=game.id, key=key, before=experiment["before"], target=value,
                     file=setting["file"], anticheat_ack=bool(report["anticheat"] and anticheat_ack))
        return self.analyze(game.id)

    @_locked
    def cancel_experiment(self, game_id: str) -> dict:
        game = self._game(game_id)
        changes = self._changes(game.id)
        experiment = changes.get("experiment")
        if not experiment:
            raise ConfigError("No hay ningún experimento en marcha.")
        if self._running(game.id):
            raise ConfigError(f"{game.name} está abierto: ciérralo antes de cancelar.")
        if experiment.get("group_items"):
            self._rapid_finish(game, changes, cancel=True)
            return self.analyze(game_id)
        try:
            self._write_one(Path(experiment["file"]), experiment["section"], experiment["key"],
                               experiment["before"], self._backup_for(game.id, Path(experiment["file"]), changes))
        except verifier.VerifyError as exc:
            # el juego ya lo dejó en su valor: no hay nada que deshacer
            if "no quedó como se esperaba" not in str(exc):
                raise ConfigError(str(exc))
        changes["experiment"] = None
        self._save_changes(game.id, changes)
        self._record("experiment.cancel", game=game.id, key=experiment["key"])
        return self.analyze(game.id)

    # ---- método 2: perfil del controlador NVIDIA

    def set_nvidia(self, game_id: str, key: str, value: int) -> dict:
        game = self._game(game_id)
        if key not in WRITABLE_NVIDIA:
            raise ConfigError("Ajuste del controlador no admitido.")
        names = [p.name for p in self._executables(game)]
        try:
            result = self._nvidia.write(names, key, value)
        except NvidiaError as exc:
            raise ConfigError(str(exc))
        changes = self._changes(game.id)
        changes.setdefault("nvidia", {}).setdefault(key, result["before"])   # se conserva el estado ORIGINAL
        self._save_changes(game.id, changes)
        self._record("nvidia.set", game=game.id, key=key, value=value, before=result["before"],
                     confirmed=result["confirmed"])
        if not result["confirmed"]:
            raise ConfigError("El controlador aceptó el cambio pero al releerlo no aparece guardado.")
        return self.analyze(game.id)

    def restore_nvidia(self, game_id: str, key: str | None = None) -> dict:
        game = self._game(game_id)
        changes = self._changes(game.id)
        pending = dict(changes.get("nvidia", {}))
        keys = [key] if key else list(pending)
        if not keys or any(k not in pending for k in keys):
            raise ConfigError("NEXUS no ha cambiado ese ajuste del controlador en este juego.")
        names = [p.name for p in self._executables(game)]
        for name in keys:
            try:
                result = self._nvidia.restore(names, name, pending[name])
            except NvidiaError as exc:
                raise ConfigError(str(exc))
            if not result["restored"]:
                raise ConfigError(f"No se pudo confirmar la restauración de {name}.")
            changes["nvidia"].pop(name, None)
            self._save_changes(game.id, changes)
            self._record("nvidia.restore", game=game.id, key=name)
        return self.analyze(game.id)

    # ---- método 2, común a los tres fabricantes (0.40): el controlador de la gráfica con la que se juega

    def _gpu_cards_now(self) -> list[dict]:
        now = time.monotonic()
        if self._gpu_cards is None or now - self._gpu_cards[0] > GPU_CARDS_TTL:
            try:
                cards = list(self._gpu_adapters() or [])
            except Exception:              # sin poder preguntar a Windows no se elige fabricante
                cards = []
            self._gpu_cards = (now, cards)
        return self._gpu_cards[1]

    def _gpu_choice(self, windows: dict | None = None) -> dict:
        """Qué gráfica usa el juego: la dedicada con más memoria (ver gpu_driver.choose)."""
        preference = None
        if windows and windows.get("has_entry"):
            preference = next((s["value"] for s in (windows.get("entry") or {}).get("settings", [])
                               if s["key"] == "GpuPreference"), None)
        return gpu_driver.choose(self._gpu_cards_now(), preference)

    def _game_driver(self):
        """(fabricante, controlador) de la gráfica de juego. El controlador es None para NVIDIA, que sigue
        por su camino de siempre, y para un fabricante que NEXUS no sabe cambiar."""
        vendor = self._gpu_choice()["vendor"]
        return vendor, (self._gpu_drivers.get(vendor) if vendor else None)

    def _has_session_drivers(self) -> bool:
        return any(getattr(d, "scope", "") == gpu_driver.SESSION for d in self._gpu_drivers.values())

    @staticmethod
    def _driver_label(driver, key: str) -> str:
        return (getattr(driver, "settings", {}).get(key) or {}).get("label") or key

    def _gpu_method(self, game, executables, nvidia: dict, windows: dict) -> dict:
        """El método «controlador de la gráfica» de este juego, sea del fabricante que sea."""
        choice = self._gpu_choice(windows)
        vendor = choice["vendor"]
        driver = self._gpu_drivers.get(vendor) if vendor else None
        if driver is None:
            if nvidia.get("available") or vendor in (None, gpu_driver.NVIDIA):
                data = dict(nvidia)                  # NVIDIA: lo mismo que `methods.nvidia`
                data["vendor"] = gpu_driver.NVIDIA if (nvidia.get("available") or vendor) else None
            else:
                reason = "NEXUS todavía no sabe cambiar el controlador de esta gráfica"
                data = {"available": False, "reason": reason, "state": "NO_DISPONIBLE", "note": reason,
                        "vendor": vendor, "settings": []}
            data.update(scope=gpu_driver.GAME, gpu=choice["gpu"], chosen_by=choice["chosen_by"])
            return data
        names = [p.name for p in executables]
        try:
            if names or driver.scope == gpu_driver.SESSION:
                data = dict(driver.read(names))
            else:
                data = {"available": False, "reason": "No se identificó el ejecutable del juego"}
        except Exception as exc:                     # un controlador que falla nunca tumba el análisis
            data = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
        data.update(vendor=vendor, scope=driver.scope, gpu=data.get("gpu") or choice["gpu"],
                    chosen_by=choice["chosen_by"])
        if not data.get("available"):
            data.update(state="NO_DISPONIBLE", note=data.get("reason", ""))
            data.setdefault("settings", [])
            return data
        changes = self._changes(game.id)
        rejected = (changes.get("gpu_rejected") or {}).get(vendor) or {}
        profile = (changes.get("gpu_profile") or {}).get(vendor) or {}
        for item in data.get("settings", []):
            if item["key"] in rejected:
                item["rejected_value"] = rejected[item["key"]]
            if driver.scope == gpu_driver.SESSION and item["key"] in profile:
                item.update(in_profile=True, profile_value=profile[item["key"]],
                            profile_text=driver.describe(item["key"], profile[item["key"]]))
        writable = any(s.get("writable") for s in data.get("settings", []))
        data["state"] = "MODIFICABLE" if writable else "LECTURA"
        if driver.scope == gpu_driver.SESSION:
            session = self._session()
            data["session_active"] = bool(session and session.get("game_id") == game.id)
            data["note"] = optimizer.SESSION_NOTE.format(vendor)
        elif writable:
            data["note"] = ("NEXUS puede cambiar estas opciones del controlador solo para este juego y restaurarlas. "
                            "No depende del antitrampas: las aplica el controlador, no se toca el juego.")
        else:
            data["note"] = "El controlador no ofrece ajustes por juego en esta gráfica: NEXUS solo los lee."
        return data

    @staticmethod
    def _driver_undo(driver, names: list[str], key: str, before: dict) -> bool:
        """Deja un ajuste del controlador como estaba. True si se ha comprobado que quedó así."""
        try:
            if driver.snapshot(names, key) == before:
                return True                               # el controlador no llegó a cambiarlo: nada que deshacer
        except DriverError:
            pass
        try:
            return bool(driver.restore(names, key, before).get("restored"))
        except DriverError:
            return False

    def _safe_write(self, game_id: str, driver, names: list[str], key: str, value, store: dict, save) -> dict:
        """Una escritura segura en el controlador de AMD o de Intel.

        Antes de tocar nada apunta en disco cómo estaba (`store`, dentro de los cambios del juego);
        después escribe y relee. Si el controlador no lo aceptó o dio un error, lo deja como estaba y
        lo dice: nunca queda un cambio a medias sin saber cómo volver.
        """
        try:
            before = driver.snapshot(names, key)
        except DriverError as exc:
            raise ConfigError(str(exc))
        first = key not in store
        if first and before.get("value") == value:
            return {"key": key, "before": before, "after": before, "confirmed": True, "unchanged": True}
        if first:
            store[key] = before
            save()                                    # en disco ANTES de cambiar el controlador
        problem = ""
        try:
            result = driver.write(names, key, value)
            accepted = bool(result.get("confirmed"))
        except DriverError as exc:
            result, accepted, problem = None, False, str(exc)
        if accepted:
            self._record("gpu_driver.set", game=game_id, vendor=driver.vendor, key=key, value=value,
                         before=store.get(key), confirmed=True)
            return result
        undone = self._driver_undo(driver, names, key, store[key] if first else before)
        if first and undone:
            store.pop(key, None)
            save()
        self._record("gpu_driver.rejected", game=game_id, vendor=driver.vendor, key=key, value=value,
                     problem=problem or "al releerlo no aparece guardado", undone=undone)
        text = (problem or "El controlador no aceptó el cambio: al releerlo no aparece guardado").rstrip(".")
        if undone:
            raise DriverRejected(text + ". El ajuste se ha dejado como estaba.")
        raise DriverRejected(text + ". No se pudo confirmar que volviera a como estaba: «Restaurar todo» lo "
                             "intentará de nuevo.")

    @staticmethod
    def _gpu_tidy(driver, names: list[str], changes: dict) -> list[str]:
        """Si ya no queda ningún ajuste cambiado por NEXUS en ese controlador, también vuelve a como estaba
        lo común al juego o a la partida (Intel: ajustes propios o generales; AMD: lo que el controlador
        apagó por su cuenta). Lista de lo que no se pudo dejar igual."""
        vendor = driver.vendor
        if (changes.get("gpu_driver") or {}).get(vendor):
            return []
        states = changes.get("gpu_driver_state") or {}
        problems: list[str] = []
        if vendor in states:
            try:
                problems = list(driver.end(names, states.get(vendor)) or [])
            except DriverError as exc:
                problems = [str(exc)]
            if not problems:
                states.pop(vendor, None)
        if not problems:
            (changes.get("gpu_driver") or {}).pop(vendor, None)
        return problems

    def _gpu_mine(self, game, changes: dict, driver, key: str):
        """El valor que NEXUS tiene puesto en ese ajuste para este juego, o None si no lo ha cambiado."""
        vendor = driver.vendor
        if driver.scope == gpu_driver.SESSION:
            return ((changes.get("gpu_profile") or {}).get(vendor) or {}).get(key)
        if key not in ((changes.get("gpu_driver") or {}).get(vendor) or {}):
            return None
        try:
            return driver.snapshot([p.name for p in self._executables(game)], key).get("value")
        except DriverError:
            return None

    def _gpu_set(self, game, driver, key: str, value, changes: dict) -> None:
        """Pone un ajuste del controlador para este juego: en el propio controlador si los guarda por juego
        (Intel) o en los ajustes del juego si son de toda la gráfica (AMD, «modo partida»)."""
        vendor = driver.vendor

        def save() -> None:
            self._save_changes(game.id, changes)

        ((changes.get("gpu_rejected") or {}).get(vendor) or {}).pop(key, None)       # se vuelve a intentar
        if driver.scope == gpu_driver.SESSION:
            wanted = {**((changes.get("gpu_profile") or {}).get(vendor) or {}), key: value}
            conflict = driver.conflict(wanted)
            if conflict:
                raise ConfigError(conflict)
            info = driver.read([])
            if not info.get("available"):
                raise ConfigError(info.get("reason") or "El controlador de la gráfica no está disponible.")
            if not any(s["key"] == key and s.get("writable") for s in info.get("settings", [])):
                raise ConfigError("Esta gráfica no admite ese ajuste.")
            changes.setdefault("gpu_profile", {})[vendor] = wanted
            save()
            self._record("gpu_profile.set", game=game.id, vendor=vendor, key=key, value=value)
            session = self._session()
            if session and session.get("game_id") == game.id:       # la partida está en marcha: se pone ya
                store = changes.setdefault("gpu_driver", {}).setdefault(vendor, {})
                try:
                    self._safe_write(game.id, driver, [], key, value, store, save)
                except DriverRejected:
                    wanted.pop(key, None)                              # el controlador no lo quiso: fuera
                    changes.setdefault("gpu_rejected", {}).setdefault(vendor, {})[key] = value
                    save()
                    raise
            return
        names = [p.name for p in self._executables(game)]
        if not names:
            raise ConfigError("No se identificó el ejecutable del juego.")
        store = changes.setdefault("gpu_driver", {}).setdefault(vendor, {})
        states = changes.setdefault("gpu_driver_state", {})
        if vendor not in states:                          # lo común al juego, apuntado antes del primer cambio
            try:
                states[vendor] = driver.begin(names)
            except DriverError as exc:
                raise ConfigError(str(exc))
            save()
        try:
            self._safe_write(game.id, driver, names, key, value, store, save)
        except ConfigError as exc:
            if isinstance(exc, DriverRejected):
                changes.setdefault("gpu_rejected", {}).setdefault(vendor, {})[key] = value
            self._gpu_tidy(driver, names, changes)
            save()
            raise

    def _gpu_unset(self, game, driver, key: str | None, changes: dict) -> list[str]:
        """Devuelve a como estaba lo que NEXUS cambió en ese controlador para este juego (un ajuste o todos)."""
        vendor = driver.vendor

        def save() -> None:
            self._save_changes(game.id, changes)

        if driver.scope == gpu_driver.SESSION:
            profile = dict((changes.get("gpu_profile") or {}).get(vendor) or {})
            keys = [key] if key else list(profile)
            if not keys or any(k not in profile for k in keys):
                raise ConfigError("NEXUS no ha cambiado ese ajuste del controlador en este juego.")
            session = self._session()
            mine = bool(session and session.get("game_id") == game.id)
            store = (changes.get("gpu_driver") or {}).get(vendor) or {}
            for name in keys:
                if mine and name in store:                # la partida está en marcha: el controlador vuelve ya
                    if not self._driver_undo(driver, [], name, store[name]):
                        raise ConfigError(f"No se pudo confirmar la restauración de {self._driver_label(driver, name)}.")
                    store.pop(name, None)
                profile.pop(name, None)
                changes.setdefault("gpu_profile", {})[vendor] = profile
                save()
                self._record("gpu_profile.unset", game=game.id, vendor=vendor, key=name)
            if not profile:
                changes["gpu_profile"].pop(vendor, None)
            if mine and not store and not self._gpu_tidy(driver, [], changes):
                self._session_save(None)                  # ya no queda nada de esta partida en el controlador
            save()
            return keys
        pending = dict((changes.get("gpu_driver") or {}).get(vendor) or {})
        keys = [key] if key else list(pending)
        if not keys or any(k not in pending for k in keys):
            raise ConfigError("NEXUS no ha cambiado ese ajuste del controlador en este juego.")
        names = [p.name for p in self._executables(game)]
        if not names:
            raise ConfigError("No se identificó el ejecutable del juego.")
        for name in keys:
            try:
                result = driver.restore(names, name, pending[name])
            except DriverError as exc:
                raise ConfigError(str(exc))
            if not result.get("restored"):
                raise ConfigError(f"No se pudo confirmar la restauración de {self._driver_label(driver, name)}.")
            changes["gpu_driver"][vendor].pop(name, None)
            save()
            self._record("gpu_driver.restore", game=game.id, vendor=vendor, key=name)
        problems = self._gpu_tidy(driver, names, changes)
        save()
        if problems:
            raise ConfigError(" ".join(problems))
        return keys

    def set_gpu_driver(self, game_id: str, key: str, value: int) -> dict:
        """Cambia un ajuste del controlador de la gráfica para este juego, sea NVIDIA, AMD o Intel."""
        game = self._game(game_id)
        vendor, driver = self._game_driver()
        if driver is None:
            if vendor in (None, gpu_driver.NVIDIA):
                return self.set_nvidia(game_id, key, value)
            raise ConfigError("NEXUS todavía no sabe cambiar el controlador de esta gráfica.")
        if not driver.allowed(key, value):
            raise ConfigError("Ajuste o valor no admitido por el controlador.")
        with self._lock:
            changes = self._changes(game.id)
            self._gpu_set(game, driver, key, value, changes)
            self._save_changes(game.id, changes)
        return self.analyze(game.id)

    def restore_gpu_driver(self, game_id: str, key: str | None = None) -> dict:
        game = self._game(game_id)
        vendor, driver = self._game_driver()
        if driver is None:
            return self.restore_nvidia(game_id, key)
        with self._lock:
            changes = self._changes(game.id)
            self._gpu_unset(game, driver, key, changes)
            self._save_changes(game.id, changes)
        return self.analyze(game.id)

    def _restore_drivers(self, game) -> tuple[list[str], list[str]]:
        """«Restaurar todo»: lo que NEXUS cambió en el controlador de AMD o de Intel para este juego."""
        done, problems = [], []
        changes = self._changes(game.id)
        vendors = set(changes.get("gpu_driver") or {}) | set(changes.get("gpu_profile") or {})
        for vendor in sorted(vendors):
            pending = bool((changes.get("gpu_driver") or {}).get(vendor))
            profile = bool((changes.get("gpu_profile") or {}).get(vendor))
            if not pending and not profile:
                continue
            name = gpu_driver.method_name(vendor)
            driver = self._gpu_drivers.get(vendor)
            if driver is None:
                problems.append(f"{name}: ya no está disponible en este PC.")
                continue
            try:
                if driver.scope == gpu_driver.SESSION:
                    if pending:                              # una partida sin deshacer: el controlador vuelve ya
                        leftover = self._session_close(game.id, driver, changes,
                                                       lambda: self._save_changes(game.id, changes))
                        if leftover:
                            raise ConfigError(" ".join(leftover))
                        session = self._session()
                        if session and session.get("game_id") == game.id:
                            self._session_save(None)
                    (changes.get("gpu_profile") or {}).pop(vendor, None)
                else:
                    self._gpu_unset(game, driver, None, changes)
                (changes.get("gpu_rejected") or {}).pop(vendor, None)
                self._save_changes(game.id, changes)
                self._record("gpu_driver.restore_all", game=game.id, vendor=vendor)
                done.append(name)
            except ConfigError as exc:
                problems.append(f"{name}: {exc}")
        return done, problems

    # ---- «modo partida»: los ajustes de toda la gráfica (AMD) se ponen al abrir el juego y se quitan al cerrarlo

    def _session_path(self) -> Path:
        return self.root / "gpu_session.json"

    def _session(self) -> dict | None:
        """La partida que tiene ahora puestos sus ajustes en el controlador, o None."""
        try:
            data = json.loads(self._session_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and isinstance(data.get("game_id"), str) and data.get("vendor") else None

    def _session_save(self, data: dict | None) -> None:
        path = self._session_path()
        if data is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        _replace_state(tmp, path)

    def _game_name(self, game_id: str) -> str:
        try:
            return self._game(game_id).name
        except KeyError:
            return game_id

    def _session_notify(self, game_id: str, name: str, lines: list[str]) -> None:
        try:
            self._push_event(types.SimpleNamespace(id=game_id, name=name), lines)
        except OSError:
            pass                                       # sin poder apuntar el aviso, queda el registro

    def _has_session_profile(self, game_id: str) -> bool:
        for vendor, wanted in (self._changes(game_id).get("gpu_profile") or {}).items():
            driver = self._gpu_drivers.get(vendor)
            if (wanted and driver is not None and driver.scope == gpu_driver.SESSION
                    and self._gpu_choice()["vendor"] == vendor):
                return True
        return False

    def session_begin(self, game_id: str, launched: bool = False) -> dict | None:
        """«Modo partida»: pone en el controlador los ajustes de este juego (AMD los tiene para toda la
        gráfica) y apunta antes cómo estaba todo. Con otra partida en marcha, manda la primera.

        `launched`: NEXUS va a abrir el juego ahora (todavía no se ve abierto). None si el juego no tiene
        ajustes de ese tipo.
        """
        if not self._has_session_drivers():
            return None
        with self._lock:
            changes = self._changes(game_id)
            if (changes.get("coach") or {}).get("mode") in ("suggest", "close"):
                return None
            for vendor, wanted in (changes.get("gpu_profile") or {}).items():
                driver = self._gpu_drivers.get(vendor)
                if not wanted or driver is None or driver.scope != gpu_driver.SESSION:
                    continue
                if self._gpu_choice()["vendor"] != vendor:
                    continue                              # hoy se juega con otra gráfica
                session = self._session()
                if session and session.get("game_id") != game_id:
                    return self._session_busy(game_id, session)
                if session:
                    return {"active": True, "applied": [], "problems": []}
                return self._session_start(game_id, driver, dict(wanted), changes, launched)
        return None

    def _session_start(self, game_id: str, driver, wanted: dict, changes: dict, launched: bool) -> dict:
        vendor = driver.vendor
        name = self._game_name(game_id)

        def save() -> None:
            self._save_changes(game_id, changes)

        # El diario va primero: si NEXUS se cierra a medias, al arrancar sabe qué partida deshacer.
        self._session_save({"vendor": vendor, "game_id": game_id, "game": name, "since": self._clock(),
                            "seen": not launched})
        try:
            state = driver.begin([])
        except DriverError as exc:
            self._session_save(None)
            self._record("gpu_session.begin_failed", game=game_id, vendor=vendor, problem=str(exc))
            return {"active": False, "applied": [], "problems": [str(exc)]}
        changes.setdefault("gpu_driver_state", {}).setdefault(vendor, state)   # si quedó uno de antes, manda ese
        store = changes.setdefault("gpu_driver", {}).setdefault(vendor, {})
        save()
        applied, problems = [], []
        for key, value in wanted.items():
            label = self._driver_label(driver, key)
            try:
                self._safe_write(game_id, driver, [], key, value, store, save)
                applied.append(key)
            except DriverRejected as exc:
                problems.append(f"{label}: {exc}")
                ((changes.get("gpu_profile") or {}).get(vendor) or {}).pop(key, None)    # no se insiste cada partida
                changes.setdefault("gpu_rejected", {}).setdefault(vendor, {})[key] = value
                save()
            except ConfigError as exc:
                problems.append(f"{label}: {exc}")
        self._record("gpu_session.begin", game=game_id, vendor=vendor, applied=applied, problems=problems,
                     launched=launched)
        if not store:              # el controlador ya estaba así, o no aceptó nada: no hay partida que deshacer
            if not self._gpu_tidy(driver, [], changes):
                self._session_save(None)
            save()
        if problems:
            self._session_notify(game_id, name, [f"{gpu_driver.method_name(vendor)}: " + " ".join(problems)])
        return {"active": bool(store), "applied": applied, "problems": problems}

    def _session_busy(self, game_id: str, session: dict) -> dict:
        """Dos juegos con ajustes de ese tipo abiertos a la vez: manda el primero, y se avisa una vez."""
        waiting = session.setdefault("waiting", [])
        if game_id not in waiting:
            waiting.append(game_id)
            self._session_save(session)
            name, vendor = self._game_name(game_id), session.get("vendor")
            self._session_notify(game_id, name, [
                f"{session.get('game')} ya tiene puestos sus ajustes del controlador {vendor}, que son de toda la "
                f"gráfica: los de {name} no se aplican mientras siga abierto."])
            self._record("gpu_session.busy", game=game_id, vendor=vendor, owner=session.get("game_id"))
        return {"active": False, "applied": [], "problems": [], "busy": session.get("game_id")}

    def _session_close(self, game_id: str, driver, changes: dict, save) -> list[str]:
        """Devuelve el controlador a como estaba antes de la partida. Lista de lo que no se pudo."""
        vendor = driver.vendor
        store = (changes.get("gpu_driver") or {}).get(vendor) or {}
        problems = []
        # Una edición del jugador durante la prueba gana a la instantánea previa.
        expected = (changes.get("live_expected") or {}).get("snapshot", {})
        if expected:
            try:
                current = (driver.begin([]) or {}).get("snapshot", {})
            except DriverError as exc:
                return [str(exc)]
            if not current:
                return ["No se pudo comprobar la restauración."]
            prior = ((changes.get("gpu_driver_state") or {}).get(vendor) or {}).get("snapshot", {})
            for key in list(prior):
                if current.get(key) != expected.get(key):
                    prior.pop(key)
                    store.pop(key, None)
            changes.pop("live_expected", None)
            save()
        # Primero lo que estaba apagado: encender algo apaga lo que no puede ir con ello.
        for key in sorted(list(store), key=lambda name: bool((store[name] or {}).get("value"))):
            if self._driver_undo(driver, [], key, store[key]):
                store.pop(key, None)
                self._record("gpu_driver.restore", game=game_id, vendor=vendor, key=key)
            else:
                problems.append(f"{self._driver_label(driver, key)} no volvió a como estaba.")
        save()
        if not problems:
            problems = self._gpu_tidy(driver, [], changes)       # y lo que el controlador cambió por su cuenta
            save()
        return problems

    def session_end(self, game_id: str, reason: str = "", now: float | None = None) -> dict | None:
        """Quita del controlador los ajustes de la partida de ese juego: vuelve a como estaba antes."""
        with self._lock:
            session = self._session()
            if not session or session.get("game_id") != game_id:
                return None
            vendor = session.get("vendor")
            driver = self._gpu_drivers.get(vendor)
            changes = self._changes(game_id)
            if driver is None:
                problems = [f"{gpu_driver.method_name(vendor)}: ya no está disponible en este PC."]
            else:
                problems = self._session_close(game_id, driver, changes, lambda: self._save_changes(game_id, changes))
            if problems:
                first = not session.get("problems")
                session.update(problems=problems,
                               retry_after=(self._clock() if now is None else now) + SESSION_RETRY)
                self._session_save(session)
                self._record("gpu_session.end_failed", game=game_id, vendor=vendor, reason=reason, problems=problems)
                if first:
                    self._session_notify(game_id, session.get("game") or game_id, [
                        f"NEXUS no pudo devolver el controlador {vendor} a como estaba: " + " ".join(problems)
                        + " Lo volverá a intentar; «Restaurar todo» también lo deshace."])
                return {"restored": False, "problems": problems}
            self._session_save(None)
            self._record("gpu_session.end", game=game_id, vendor=vendor, reason=reason)
            return {"restored": True, "problems": []}

    def session_stop(self) -> dict | None:
        """Al detener el agente: el controlador vuelve a como estaba aunque el juego siga abierto."""
        with self._lock:
            session = self._session()
            return self.session_end(session["game_id"], "se detuvo el agente") if session else None

    def session_recover(self) -> dict:
        """Al arrancar: si NEXUS se cerró con una partida a medias, el controlador vuelve a como estaba.
        Si ese juego sigue abierto, la partida continúa y se deshará cuando se cierre."""
        result: dict = {"restored": [], "kept": None, "problems": []}
        if not self._has_session_drivers():
            return result
        with self._lock:
            session = self._session()
            if session:
                owner = session["game_id"]
                if self._running(owner):
                    session["seen"] = True
                    self._session_save(session)
                    result["kept"] = owner
                else:
                    ended = self.session_end(owner, "NEXUS se cerró con la partida a medias") or {}
                    result["restored" if ended.get("restored") else "problems"].append(owner)
            # Por si el diario se perdió: restos de una partida en los cambios de algún juego.
            folder = self.root / "changes"
            for path in (sorted(folder.glob("*.json")) if folder.is_dir() else []):
                game_id = path.stem
                if game_id == result["kept"] or game_id in result["restored"] or game_id in result["problems"]:
                    continue
                for vendor, store in (self._changes(game_id).get("gpu_driver") or {}).items():
                    driver = self._gpu_drivers.get(vendor)
                    if (not store or driver is None or driver.scope != gpu_driver.SESSION
                            or self._running(game_id) or self._session()):
                        continue
                    self._session_save({"vendor": vendor, "game_id": game_id, "game": self._game_name(game_id),
                                        "since": self._clock(), "seen": True})
                    ended = self.session_end(game_id, "restos de una partida anterior") or {}
                    result["restored" if ended.get("restored") else "problems"].append(game_id)
        if result["restored"] or result["problems"]:
            self._record("gpu_session.recover", restored=result["restored"], problems=result["problems"])
        return result

    def _session_tick(self, open_now: set, now: float | None = None) -> None:
        """Un paso del vigilante: quita los ajustes de la partida cuando su juego se cierra y pone los del
        juego que se abrió por fuera de NEXUS (el primero manda)."""
        if not self._has_session_drivers():
            return
        now = self._clock() if now is None else now
        with self._lock:
            session = self._session()
            if session:
                owner = session["game_id"]
                if owner in open_now:
                    if not session.get("seen") or session.get("problems"):
                        session["seen"] = True
                        session.pop("problems", None)
                        session.pop("retry_after", None)
                        self._session_save(session)
                elif session.get("seen") or now - float(session.get("since") or 0) >= SESSION_LAUNCH_GRACE:
                    if now >= float(session.get("retry_after") or 0):
                        self.session_end(owner, "el juego se cerró" if session.get("seen")
                                         else "el juego no llegó a abrirse", now)
                session = self._session()
            for game_id in sorted(open_now):
                if session is None and len(open_now) > 1:
                    break
                if session is None:
                    self.session_begin(game_id)
                    session = self._session()
                elif session.get("game_id") != game_id and self._has_session_profile(game_id):
                    self._session_busy(game_id, session)

    def gpu_diagnostics(self) -> dict:
        """Para «Exportar diagnóstico»: qué controlador se eligió, si ADLX o IGCL cargaron (versión o
        error), lo que leyeron y lo que NEXUS escribió y restauró. Sin nombres de juegos ni de persona."""
        choice = self._gpu_choice()
        libraries = {}
        for vendor, driver in self._gpu_drivers.items():
            try:
                info = dict(driver.info())
            except Exception as exc:
                info = {"vendor": vendor, "available": False, "error": f"{type(exc).__name__}: {exc}"}
            if info.get("available"):
                try:
                    read = driver.read([] if driver.scope == gpu_driver.SESSION else ["nexus-diagnostico.exe"])
                except Exception as exc:
                    read = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
                info["read"] = {"available": bool(read.get("available")), "reason": read.get("reason"),
                                "settings": [{k: s.get(k) for k in ("key", "value", "text", "supported", "writable")}
                                             for s in read.get("settings", [])]}
            libraries[vendor] = info
        launchers: dict[str, str] = {}
        games = []
        try:
            library = list(self.library.games())
        except Exception:
            library = []
        for game in library:
            launchers[game.id] = str(getattr(game, "launcher", "") or "")
            changes = self._changes(game.id)
            try:
                method = (json.loads(self._report_path(game.id).read_text(encoding="utf-8"))
                          .get("methods") or {}).get("gpu_driver") or {}
            except (OSError, ValueError):
                method = {}
            games.append({
                "launcher": launchers[game.id], "vendor": method.get("vendor"), "scope": method.get("scope"),
                "state": method.get("state"), "reason": method.get("reason") or "",
                "changed": {vendor: sorted(keys) for vendor, keys in (changes.get("gpu_driver") or {}).items() if keys},
                "profile": {vendor: keys for vendor, keys in (changes.get("gpu_profile") or {}).items() if keys},
                "rejected": {vendor: keys for vendor, keys in (changes.get("gpu_rejected") or {}).items() if keys},
                "nvidia_changed": sorted(changes.get("nvidia") or {}),
            })
        history = []
        if self._audit is not None:
            try:
                entries = self._audit.read(4000)
            except (OSError, ValueError):
                entries = []
            for entry in entries:
                action = str(entry.get("action") or "")
                if entry.get("actor") != "game_config" or not action.startswith(("gpu_driver.", "gpu_session.",
                                                                                  "gpu_profile.")):
                    continue
                detail = entry.get("detail") or {}
                row = {"ts": entry.get("ts"), "action": action,
                       "launcher": launchers.get(str(detail.get("game") or ""), "")}
                row.update({k: detail[k] for k in ("vendor", "key", "value", "confirmed", "undone", "problem",
                                                   "problems", "reason", "applied", "launched") if k in detail})
                history.append(row)
        session = self._session()
        return {"chosen": choice, "libraries": libraries, "games": games, "history": history[-200:],
                "session": ({"vendor": session.get("vendor"), "seen": bool(session.get("seen")),
                             "problems": session.get("problems") or []} if session else None)}

    # ---- método 3: preferencia gráfica de Windows

    def set_windows_gpu(self, game_id: str, preference: int) -> dict:
        game = self._game(game_id)
        if preference not in (0, 1, 2):
            raise ConfigError("Preferencia no admitida.")
        executables = self._executables(game)
        if not executables:
            raise ConfigError("No se identificó el ejecutable del juego.")
        result = self._windows_writer[0](str(executables[0]), preference)
        changes = self._changes(game.id)
        if not changes.get("windows"):
            changes["windows"] = {"executable": result["executable"], "before": result["before"]}
        self._save_changes(game.id, changes)
        self._record("windows.gpu_preference", game=game.id, value=preference, before=result["before"])
        if not result["confirmed"]:
            raise ConfigError("Windows no guardó la preferencia.")
        return self.analyze(game.id)

    def _hdr_display(self) -> bool:
        """¿Se sabe que la pantalla de juego tiene HDR? Solo entonces se ofrece el HDR automático."""
        try:
            display = self._graphics._display() if self._graphics is not None else None
        except Exception:
            return False
        return bool((display or {}).get("hdr"))

    def set_windows_setting(self, game_id: str, key: str, value: str) -> dict:
        """Cambia una de las otras opciones de Windows por juego (ventana, frecuencia variable, HDR automático).

        Va en la misma cadena que la tarjeta preferida: el resto se conserva y se guarda la cadena anterior.
        """
        game = self._game(game_id)
        if self._windows_values is None or key not in windows_prefs.CATEGORIES or str(value) not in ("0", "1"):
            raise ConfigError("Preferencia no admitida.")
        if key == "AutoHDREnable" and not self._hdr_display():
            raise ConfigError("NEXUS no ha visto una pantalla con HDR en este PC: el HDR automático se deja como está.")
        if windows_prefs.CATEGORIES[key] in self.locked_categories(game.id):
            raise ConfigError("Ese ajuste está fijado por ti en «Lo que NEXUS no toca».")
        executables = self._executables(game)
        if not executables:
            raise ConfigError("No se identificó el ejecutable del juego.")
        result = self._windows_values(str(executables[0]), {key: str(value)})
        changes = self._changes(game.id)
        if not changes.get("windows"):
            changes["windows"] = {"executable": result["executable"], "before": result["before"]}
        self._save_changes(game.id, changes)
        self._record("windows.setting", game=game.id, key=key, value=str(value))
        if not result["confirmed"]:
            raise ConfigError("Windows no guardó la preferencia.")
        return self.analyze(game.id)

    def _windows_restore_key(self, game, key: str) -> bool:
        """Devuelve una opción de Windows al valor que tenía antes de que NEXUS tocara la cadena del juego.
        False si NEXUS no la había cambiado. Si la cadena queda como al principio, ya no hay nada que restaurar."""
        changes = self._changes(game.id)
        saved = changes.get("windows")
        if not saved or self._windows_restore_value is None:
            return False
        original = windows_prefs.parse(saved.get("before") or "").get(key)
        result = self._windows_restore_value(saved["executable"], key, original)
        if not result["restored"]:
            raise ConfigError("No se pudo confirmar la restauración en Windows.")
        if (result.get("after") or None) == (saved.get("before") or None):
            changes["windows"] = None
            self._save_changes(game.id, changes)
        if result["changed"]:
            self._record("windows.setting_restore", game=game.id, key=key)
        return bool(result["changed"])

    def restore_windows(self, game_id: str) -> dict:
        game = self._game(game_id)
        changes = self._changes(game.id)
        saved = changes.get("windows")
        if not saved:
            raise ConfigError("NEXUS no ha cambiado la preferencia de Windows de este juego.")
        result = self._windows_writer[1](saved["executable"], saved["before"])
        if not result["restored"]:
            raise ConfigError("No se pudo confirmar la restauración en Windows.")
        changes["windows"] = None
        self._save_changes(game.id, changes)
        self._record("windows.restore", game=game.id)
        return self.analyze(game.id)

    # ---- investigación profunda (solo lee el juego; guarda su progreso)

    def _inventory(self, game, keep_raw: bool = False) -> dict:
        engine = engines.detect_engine(game.install_dir)
        return research.inventory(game.name, game.install_dir, engine, self._locations, keep_raw=keep_raw,
                                  roots=self.detector.roots(game))

    # ---- configuración interna: lo que el juego trae dentro de sus paquetes (solo lectura)

    def internal_config(self, game_id: str) -> dict:
        """Lee de los paquetes del juego qué hace cada nivel de calidad. Nunca escribe en ellos."""
        game = self._game(game_id)
        decode = self._pak_decoder
        if decode is None:
            exe = ue_pak.find_ooz(self._data_dir)
            decode = ue_pak.ooz_decoder(exe) if exe else None
        try:
            data = ue_pak.read_configs(Path(game.install_dir), decode)
        except OSError as exc:
            data = {"status": ue_pak.UNSUPPORTED, "paks": 0, "encrypted": 0, "files": {}, "problems": [str(exc)],
                    "iostore": False}
        status = data["status"]
        message = {
            ue_pak.READ: f"NEXUS leyó {len(data['files'])} archivos de configuración de dentro de los paquetes del juego.",
            ue_pak.ENCRYPTED: ("Los paquetes de este juego están cifrados. NEXUS no busca claves ni descifra: "
                               "su configuración interna no se puede leer."),
            ue_pak.NO_PAKS: "Este juego no usa paquetes de Unreal que NEXUS sepa leer.",
            ue_pak.UNSUPPORTED: "NEXUS no pudo leer los paquetes de este juego: " + "; ".join(data["problems"][:2]),
        }[status]
        result = {"status": status, "message": message, "paks": data["paks"], "encrypted": data["encrypted"],
                  "decoder": decode is not None, "problems": data["problems"][:8],
                  "files": [{"name": name, "size": len(text)} for name, text in sorted(data["files"].items())],
                  "groups": ue_pak.scalability(data["files"]), "defaults": ue_pak.engine_defaults(data["files"]),
                  "read_at": datetime.now(timezone.utc).isoformat(),
                  "note": "Solo lectura: NEXUS no modifica los paquetes del juego."}
        self._record("internal_config", game=game.id, status=status, files=len(result["files"]))
        return result

    def research_status(self, game_id: str) -> dict:
        game = self._game(game_id)
        book = self.notebook.load(game.id)
        return {"game": {"id": game.id, "name": game.name}, "inventory": book.get("last_inventory"),
                "internal": book.get("internal"), "engine_vars": book.get("engine_vars"),
                "findings": book.get("findings", []), "learning": book.get("learning"),
                "sessions": book.get("sessions", 0), "running": self._running(game.id),
                "complete": bool(book.get("last_inventory") and book["last_inventory"].get("complete")),
                "note": ("La investigación no se da por completa mientras quede algún archivo sin entender. "
                         "Solo lee el juego: no cambia nada.")}

    def research_scan(self, game_id: str) -> dict:
        """Inventario exhaustivo de todo lo que guarda el juego. No modifica nada."""
        game = self._game(game_id)
        snapshot = self._inventory(game)
        book = self.notebook.load(game.id)
        book["last_inventory"] = research.summary(snapshot)
        book["sessions"] = book.get("sessions", 0) + 1
        book["internal"] = self.internal_config(game.id)
        book["engine_vars"] = self.engine_vars(game.id)
        self.notebook.save(game.id, book)
        self._record("research.scan", game=game.id, counts=snapshot["counts"])
        return self.research_status(game.id)

    def research_learn_start(self, game_id: str, option: str) -> dict:
        """Foto de «antes». Después hay que cambiar SOLO esa opción en el menú del juego y cerrarlo."""
        game = self._game(game_id)
        option = option.strip()[:80]
        if not option:
            raise ConfigError("Escribe el nombre de la opción que vas a cambiar en el juego.")
        if self._running(game.id):
            raise ConfigError(f"Cierra {game.name} antes de empezar: la foto de «antes» se hace con el juego cerrado.")
        if self._changes(game.id).get("experiment"):
            raise ConfigError("Hay un experimento de NEXUS en marcha en este juego: termínalo antes.")
        book = self.notebook.load(game.id)
        name = self.notebook.save_snapshot(game.id, self._inventory(game, keep_raw=True))
        book["learning"] = {"option": option, "snapshot": name, "started_at": research._now()}
        self.notebook.save(game.id, book)
        self._record("research.learn_start", game=game.id, option=option)
        return self.research_status(game.id)

    def research_learn_finish(self, game_id: str, value: str = "") -> dict:
        """Foto de «después» y comparación: lo que cambió es el parámetro de esa opción."""
        game = self._game(game_id)
        book = self.notebook.load(game.id)
        learning = book.get("learning")
        if not learning:
            raise ConfigError("No hay ninguna opción en aprendizaje.")
        if self._running(game.id):
            raise ConfigError(f"Cierra {game.name}: muchos juegos guardan sus ajustes al salir.")
        before = self.notebook.load_snapshot(game.id, learning["snapshot"])
        after = self._inventory(game, keep_raw=True)
        diff = research.compare(before, after)
        # Lo que cambia con opciones distintas no es de ninguna: es ruido del juego.
        seen = {(c["file"], c["key"]) for f in book.get("findings", []) if f["option"] != learning["option"]
                for c in f.get("changes", [])}
        real = [c for c in diff["changes"] if (c["file"], c["key"]) not in seen]
        repeated = [c for c in diff["changes"] if (c["file"], c["key"]) in seen]
        outcome = ("IDENTIFICADA" if len(real) == 1 else "VARIOS_CANDIDATOS" if real
                   else "EN_ARCHIVO_OPACO" if diff["opaque"] else "SIN_CAMBIOS")
        finding = {
            "option": learning["option"], "value": value.strip()[:60], "at": research._now(), "outcome": outcome,
            "changes": real, "opaque": diff["opaque"], "noise": diff["noise"] + repeated,
            "message": {
                "IDENTIFICADA": "Un solo parámetro cambió: es el de esta opción.",
                "VARIOS_CANDIDATOS": "Cambiaron varios parámetros: repite con otro valor de la misma opción para aislarlo.",
                "EN_ARCHIVO_OPACO": "Lo que cambió está en un archivo binario que NEXUS aún no entiende; se guardó qué bytes cambiaron.",
                "SIN_CAMBIOS": "No cambió ningún archivo: el juego no guardó la opción, o la guarda fuera de las carpetas conocidas.",
            }[outcome],
        }
        book.setdefault("findings", []).append(finding)
        book["learning"] = None
        book["last_inventory"] = research.summary(after)
        self.notebook.save(game.id, book)
        if outcome == "IDENTIFICADA":                 # la etiqueta del menú queda unida al parámetro
            learned = self.knowledge.learned(game.id)
            change = real[0]
            label = learned.setdefault("labels", {}).setdefault(change["key"], {"option": learning["option"], "values": []})
            for seen_value in (change["before"], change["after"]):
                if seen_value is not None and seen_value not in label["values"]:
                    label["values"].append(seen_value)
            self.knowledge.save(game.id, learned)
        self._record("research.learn_finish", game=game.id, option=learning["option"], outcome=outcome)
        return {**self.research_status(game.id), "finding": finding}

    def research_learn_cancel(self, game_id: str) -> dict:
        game = self._game(game_id)
        book = self.notebook.load(game.id)
        book["learning"] = None
        self.notebook.save(game.id, book)
        return self.research_status(game.id)

    # ---- estado real del juego: siete peldaños que no se saltan

    def _in_force(self, changes: dict) -> list[dict]:
        """Cambios de NEXUS que el juego aceptó y siguen aplicados, con su efecto medido si lo hay.

        Para que AUTO AI no diga solo «nada nuevo que cambiar» cuando lo de antes sigue en vigor.
        """
        names = {i.get("id"): i.get("name") for i in self.knowledge.engine_overrides_catalog()}
        result = []
        for key, item in ((changes.get("engine_ini") or {}).get("items") or {}).items():
            if not item.get("accepted") or key.startswith("try:"):
                continue
            result.append({"source": "engine_ini", "name": names.get(key) or key, "verified": bool(item.get("verified")),
                           "fps_before": item.get("fps_before"), "fps_after": item.get("fps_after")})
        return result

    def _ladder(self, game, report: dict, changes: dict, plan: dict | None = None,
                overrides: list | None = None) -> dict:
        """DETECTADO → ANALIZADO → MODIFICABLE → APLICADO → ACEPTADO → VERIFICADO → OPTIMIZADO.

        Solo cuentan los gráficos INTERNOS del juego. Lo que NEXUS cambie en el controlador
        NVIDIA o en Windows no hace subir ningún peldaño.
        """
        counts = report["counts"]
        engine = changes.get("engine_ini") or {}
        engine_items = list((engine.get("items") or {}).values())
        internal_write = (counts[catalog.MODIFIABLE] + counts[catalog.ACCEPTED] + counts[catalog.VERIFIED]
                          + len(overrides or []))
        backup = self._data_dir / "graphics" / "backups" / game.id
        applied_now = bool(changes.get("batch") or changes.get("experiment") or engine_items
                           or (backup.is_dir() and any(backup.iterdir())))
        accepted = (counts[catalog.ACCEPTED] + counts[catalog.VERIFIED]
                    + sum(1 for i in engine_items if i.get("accepted")))
        last = changes.get("last_batch") or {}
        proven_key = next((k for k, i in (engine.get("items") or {}).items() if i.get("verified")), None)
        proven = (engine.get("items") or {}).get(proven_key) if proven_key else None
        if proven and not last.get("result_verified"):      # el resultado medido viene del cambio por Engine.ini
            name = next((i.get("name") for i in self.knowledge.engine_overrides_catalog() if i.get("id") == proven_key),
                        proven_key)
            last = {"result_verified": True, "mode": engine.get("mode"), "fps_before": proven.get("fps_before"),
                    "fps_after": proven.get("fps_after"), "mode_name": OPTIMIZE_MODES.get(engine.get("mode"), ""),
                    "what": f"{name} (por Engine.ini)"}
        optimized_now = changes.get("optimized") or {}
        profile_ok = bool(last.get("result_verified")) and last.get("mode") == optimized_now.get("mode")
        verified = counts[catalog.VERIFIED] > 0 or bool(last.get("result_verified"))
        pending = plan["pending"] if plan else None
        manual = plan["manual"] if plan else None
        steps = [
            ("DETECTADO", True, "NEXUS encontró el juego instalado."),
            ("ANALIZADO", True, f"{len(report['config_files'])} archivos de configuración investigados, "
                                f"{len(report['settings'])} ajustes gráficos identificados."),
            ("MODIFICABLE", internal_write > 0,
             f"{internal_write} ajustes internos con método de escritura." if internal_write
             else ("Ningún ajuste interno se puede escribir desde fuera: "
                   + (report["methods"]["game_files"]["summary"][:160] if report["methods"]["game_files"].get("summary") else ""))),
            ("APLICADO", applied_now or accepted > 0,
             "NEXUS ha escrito cambios en los ajustes internos del juego." if (applied_now or accepted)
             else "NEXUS todavía no ha cambiado ningún ajuste interno de este juego."),
            ("ACEPTADO", accepted > 0,
             f"El juego conservó {accepted} ajustes tras abrirlo y cerrarlo." if accepted
             else "Falta abrir y cerrar el juego para ver si conserva lo escrito."),
            ("VERIFICADO", verified,
             (f"Efecto medido: {last.get('fps_before')} → {last.get('fps_after')} FPS con {last.get('mode_name')}"
              + (f": {last['what']}." if last.get("what") else ".")
              if last.get("result_verified") else f"{counts[catalog.VERIFIED]} ajustes con efecto medido en los FPS.")
             if verified else "Falta medir que el cambio produce el resultado esperado (FPS antes y después)."),
            ("OPTIMIZADO", bool(profile_ok and optimized_now and pending == 0 and manual == 0 and not last.get("lost")),
             f"Perfil {optimized_now.get('mode_name')} aplicado, aceptado por el juego y con resultado medido."
             if profile_ok else "Solo cuando un perfil completo esté aplicado, aceptado y con su resultado medido."),
        ]
        state = "DETECTADO"
        for name, done, _ in steps:
            if not done:
                break
            state = name
        return {"state": state,
                "steps": [{"name": name, "done": bool(done), "detail": detail} for name, done, detail in steps],
                "note": "Solo cuentan los gráficos internos del juego; NVIDIA y Windows van aparte."}

    # ---- comprobación de lo escrito por Optimizar

    def _check_batch(self, game, changes: dict) -> dict | None:
        """Tras optimizar: cuando el juego se abrió y se cerró, mira qué valores conservó.

        Lo conservado queda VERIFICADO en este juego y lo pisado, SOLO_MENU. El efecto
        en los FPS no se atribuye a ningún ajuste: se cambiaron varios a la vez.
        """
        batch = changes.get("batch")
        if not batch:
            return None
        if batch.get("managed"):
            return {"state": "ESPERANDO", "items": len(batch["items"]), "message": "En prueba"}
        rows = [r for r in self._history(game.id) if r.get("ts", "") > batch["written_at"]]
        if not rows:
            return {"state": "ESPERANDO", "items": len(batch["items"]),
                    "message": "Abre y cierra el juego: NEXUS comprobará qué ajustes conservó."}
        if self._running(game.id):
            return {"state": "JUGANDO", "items": len(batch["items"]), "message": "Se comprobará al cerrar el juego."}
        if readonly.active():              # una lectura no decide ni guarda: lo hace el bucle del agente tras la partida
            return {"state": "ESPERANDO", "items": len(batch["items"]),
                    "message": "NEXUS está comprobando qué ajustes conservó el juego; en un momento lo verás aquí."}
        learned = self.knowledge.learned(game.id)
        day = datetime.fromisoformat(batch["written_at"]).strftime("%d-%m-%Y")
        kept, lost = [], []
        # Un mismo grupo de calidad puede haberse escrito en el .ini y en el guardado de ajustes (.sav).
        # Cuenta como conservado si el juego lo mantuvo en alguno de los dos: el que de verdad lee.
        now: dict[int, str | None] = {}
        for index, item in enumerate(batch["items"]):
            try:
                now[index] = verifier.read_value(Path(item["path"]), item["section"], item["key"])
            except (OSError, ValueError):
                continue
        group_kept = {item.get("group") or item["key"] for i, item in enumerate(batch["items"])
                      if i in now and now[i] == item["target"]}
        for index, item in enumerate(batch["items"]):
            if index not in now:
                continue
            now_value = now[index]
            if now_value != item["target"] and (item.get("group") or item["key"]) in group_kept:
                continue                              # el otro archivo es el que manda, y ese sí lo conservó
            menu = "menu_only_save" if item.get("format") == "gvas" else "menu_only"
            if now_value == item["target"]:
                kept.append(item["key"])
                if trial_history.location(item) not in learned.get("option_evidence", {}) or (
                        learned["option_evidence"][trial_history.location(item)]["bucket"] != "verified"):
                    learned.setdefault("accepted", {})[item["key"]] = (
                        f"Aceptado el {day}: aplicado con el perfil {batch['mode_name']} ({item['before']} → "
                        f"{item['target']}) y conservado por el juego tras abrirlo y cerrarlo. Efecto propio en "
                        "los FPS sin medir: se cambió junto a otros ajustes.")
                    trial_history.remember(learned, item, "accepted", learned["accepted"][item["key"]])
                learned.get(menu, {}).pop(item["key"], None)
            else:
                lost.append(item["key"])
                learned.get("accepted", {}).pop(item["key"], None)
                learned.get("verified", {}).pop(item["key"], None)
                learned.setdefault(menu, {})[item["key"]] = (
                    f"Probado el {day}: NEXUS escribió {item['target']} y el juego lo devolvió a {now_value}; "
                    "solo se cambia desde su menú.")
                trial_history.remember(learned, item, menu, learned[menu][item["key"]])
        kept, lost = list(dict.fromkeys(kept)), list(dict.fromkeys(lost))   # .ini y .sav con la misma clave
        self.knowledge.save(game.id, learned)
        changes["batch"] = None
        # Resultado del perfil entero: FPS medidos antes de aplicarlo y después.
        before, after = batch.get("baseline") or {}, verifier.fps_stats(rows)
        delta, effect = None, "sin medición suficiente"
        if before.get("enough") and after["enough"]:
            delta = round(after["fps_avg"] - before["fps_avg"], 1)
            threshold = max(3.0, before["fps_avg"] * 0.05)
            effect = "sube los FPS" if delta >= threshold else "baja los FPS" if delta <= -threshold else "sin efecto medible"
        mode = batch.get("mode", "")
        decision = verifier.evaluate_change(before, after, batch.get("original"))
        expected = decision["positive"]
        if not expected and effect == "sube los FPS":
            effect = decision["message"]
        result = {"state": "CONCLUIDO", "kept": kept, "lost": lost, "checked_at": datetime.now(timezone.utc).isoformat(),
                  "mode": mode, "mode_name": batch["mode_name"], "fps_before": before.get("fps_avg"),
                  "fps_after": after["fps_avg"], "fps_delta": delta, "effect": effect,
                  "result_verified": bool(kept) and expected,
                  "message": (f"El juego conservó {len(kept)} ajustes y devolvió {len(lost)} a su valor. "
                              + (f"FPS: {before['fps_avg']} antes, {after['fps_avg']} después ({effect})."
                                 if delta is not None else "FPS: sin medición suficiente antes y después."))}
        changes["last_batch"] = result
        self._remember(changes, "Comprobación de ajustes", [result["message"]])
        changes.setdefault("news", []).append(result["message"])
        if expected and kept and delta is not None and delta > 0:
            changes.setdefault("gains", []).append(delta)
        self._save_changes(game.id, changes)
        self._record("optimize.verified", game=game.id, kept=len(kept), lost=len(lost))
        return result

    # ---- optimización en un clic: los tres métodos a la vez

    def _quality_floor(self, game_id, path, section, key, current, mode):
        ident = self._written_key(key, path, section)
        start = quality.original(self._changes(game_id), ident, current)
        if start not in ("0", "1", "2", "3", "4") or current not in ("0", "1", "2", "3", "4"):
            return None
        return max(0, int(start) - adaptive.VISUAL_BUDGET.get(mode, 0))

    def _graphics_plan(self, game_id: str, mode: str) -> tuple[dict | None, str]:
        if self._graphics is None:
            return None, ""
        try:
            if hasattr(self._graphics, "quality_floor"):
                self._graphics.quality_floor = self._quality_floor
            return self._graphics.plan(game_id, mode), ""
        except Exception as exc:   # juego sin archivo compatible, etc.: se explica en la tabla
            return None, str(exc)

    def optimize_plan(self, game_id: str, mode: str = "auto") -> dict:
        """Tabla «valor actual → valor recomendado» para un objetivo. No cambia nada."""
        if mode not in OPTIMIZE_MODES:
            raise ConfigError("Objetivo desconocido.")
        game = self._game(game_id)
        report = self.analyze(game.id)
        plan, error = self._graphics_plan(game.id, mode)
        result = optimizer.build(report, plan, error, mode, OPTIMIZE_MODES[mode])
        menu = self.knowledge.learned(game.id).get("visual_menu", {}) if self.profiles.enabled() else {}
        actual = {schema.identity(s["file"], s["section"], s["key"]): s["value"] for s in report["settings"]}
        changes = self._changes(game.id)
        recent_group = changes.get("last_group") or {}
        trial = changes.get("experiment") or {}
        labels = trial_history.file_labels(report["settings"])
        trials = (changes.get("file_tests") or {}).get("by_location", {})
        active_trials = {trial_history.location(s) for s in trial.get("group_items", [])}
        if all(k in trial for k in ("file", "section", "key")):
            active_trials.add(trial_history.location(trial))
        result["discovery"] = {
            "testing": [s["name"] for s in trial.get("group_items", [])],
            "last_group": {"names": [s["name"] for s in recent_group.get("items", [])],
                           "kept": recent_group.get("kept"),
                           "before": (recent_group.get("baseline") or {}).get("fps_avg"),
                           "after": (recent_group.get("after") or {}).get("fps_avg")},
            "preset_files": sorted({s["preset_source"] for s in report["settings"] if s.get("preset_source") and s.get("scale")}),
            "dynamic": any(s["key"].casefold() in ("busedynamicresolution", "dynamicresolution", "gstrender.drsenabled",
                           "dynamicresolutionenabled") and s["role"] == detector.ROLE_PLAYER for s in report["settings"]),
            "menu": menu_learning.summary(menu, actual),
            "enabled": self.profiles.enabled(),
            "items": [{"key": s["key"], "name": s["name"], "section": s["section"],
                       "file": labels[s["file"]], "current": s["value"], "state": s["state"],
                       "decision": ("testing" if trial_history.location(s) in active_trials
                                    else trials.get(trial_history.location(s))),
                       "scale": s.get("scale"), "seen": s.get("observations") or [],
                       "choices": s.get("declared_values") or [], "events": s.get("preset_transitions", 0)}
                      for s in report["settings"] if s.get("role") == detector.ROLE_PLAYER],
        }
        changes = self._changes(game.id)
        # «No tocar» también vale para los ajustes nuevos del controlador y de Windows: lo fijado no se pide.
        fixed = set(changes.get("locked") or [])
        for row in result["rows"]:
            if row.get("lockable") and row.get("category") in fixed:
                row.update(changes=False, status=optimizer.OK, recommended=row["current"])
        result["pending_external"] = sum(1 for r in result["rows"] if r["changes"] and not r["internal"])
        launch = report.get("launch_options") or {}
        if launch.get("notes"):
            result["notes"].append("Este juego tiene opciones de arranque en Steam que cambian el rendimiento ("
                                   + "; ".join(launch["notes"]) + "). NEXUS no las toca.")
        # Antitrampas conocido después de haber cambiado algo: se conserva, se avisa y se piden permisos
        # antes de cualquier cambio nuevo. Antes de la 0.40 el Engine.ini se deshacía solo aquí.
        result["anticheat_kept"] = self._anticheat_kept(game, report, changes)
        self._check_engine(game, report, changes)
        overrides = self._engine_overrides(game, report, changes)
        optimizer.add_engine_rows(result, overrides, mode)
        result["risk"] = self._risk_rows(game, result, overrides, changes)
        result["engine_check"] = [v["message"] for v in ((changes.get("engine_ini") or {}).get("items") or {}).values()
                                  if v.get("message")]
        result["last_optimized"] = changes.get("optimized")
        result["file_state"] = report.get("methods", {}).get("game_files", {}).get("state")
        result["file_summary"] = report.get("methods", {}).get("game_files", {}).get("summary")
        result["activity"] = self._activity(game.id, changes)
        result["batch_check"] = report.get("batch_check") or changes.get("last_batch")
        result["ladder"] = self._ladder(game, report, changes, plan=result, overrides=overrides)
        result["in_force"] = self._in_force(changes)
        result["external"] = {
            "nvidia": [{"key": key} for key in changes.get("nvidia", {})],
            "windows": bool(changes.get("windows")),
            "gpu_driver": {vendor: sorted(set(keys) | set((changes.get("gpu_profile") or {}).get(vendor) or {}))
                           for vendor, keys in {**{v: {} for v in changes.get("gpu_profile") or {}},
                                                **(changes.get("gpu_driver") or {})}.items()},
            "note": ("Los cambios del controlador de la gráfica y de Windows van aparte: ayudan, pero no son gráficos "
                     "internos del juego y nunca lo convierten en OPTIMIZADO."),
        }
        result["fps_target"] = self._custom_target(game.id)          # el que puso la persona, o None
        result["fps_target_screen"] = int(self._fps_target())         # el de la pantalla, que vale si no puso ninguno
        result["fps_target_enabled"] = self._target_enabled(game.id)  # interruptor: apagado, no se limita el juego
        result["engine_authorized"] = bool(report.get("anticheat")) and bool(changes.get("allow_engine_ini"))
        locked = set(changes.get("locked") or [])
        result["locks"] = {"lockable": self._lockable(game, report, changes), "locked": locks.ordered(locked)}
        for row in result["rows"]:
            if (row.get("internal") or row.get("lockable")) and row.get("category") in locked:
                row.update(locked=True, note="Fijado por ti: NEXUS no lo cambia.")
        result["library_goal"] = self.library_auto().get("goal", "auto")
        result["auto_follow"] = bool(changes.get("auto_follow"))
        result["library_auto"] = self._library_enabled(changes) and not report.get("anticheat")
        result["auto_goal"] = changes.get("auto_goal") or "auto"
        result["auto_goal_name"] = OPTIMIZE_MODES[result["auto_goal"]]
        result["last_auto"] = changes.get("last_auto")
        result["can_restore"] = bool(changes.get("nvidia") or changes.get("windows") or changes.get("engine_ini")
                                     or any((changes.get("gpu_driver") or {}).values())
                                     or any((changes.get("gpu_profile") or {}).values())
                                     or (self._data_dir / "graphics" / "backups" / game.id).is_dir()
                                     and any((self._data_dir / "graphics" / "backups" / game.id).iterdir()))
        result["running"] = self._running(game.id)
        # Para la vista sencilla: «¿NEXUS no encontró los ajustes de tu juego? Elige el archivo».
        # Engine.ini solo existe en los juegos de Unreal: en los demás no se ofrece ese permiso.
        result["engine_ini_possible"] = (report.get("engine") or {}).get("name") == "Unreal Engine"
        # 0.43: escribir en el archivo de un juego que no es de Unreal solo está probado en simulado. Con
        # antitrampas (p. ej. Battlefield 6), la edición Beta no ofrece ese permiso; la Dev sí, para probarlo.
        result["file_permission_possible"] = result["engine_ini_possible"]
        # Para avisar ANTES de autorizar: la próxima partida con AUTO AI se verá borrosa (prueba de puertas).
        result["door_test_pending"] = self._door_pending(game, report, mode)
        result["settings_found"] = any(f.get("role") == detector.ROLE_PLAYER for f in report.get("config_files") or [])
        result["manual_file"] = bool((report.get("detection") or {}).get("manual"))
        result["coach"] = self.coach.present(game, result, changes, mode)
        return result

    @_operation("Aplicando la optimización")
    @_locked
    def optimize_apply(self, game_id: str, mode: str = "auto", hold: set | None = None) -> dict:
        """Aplica el objetivo por los tres métodos. Cada parte guarda cómo estaba.
        `hold`: nombres de filas que no se aplican (AUTO AI: no compatibles o que lo medido desaconseja)."""
        game = self._game(game_id)
        plan = self.optimize_plan(game.id, mode)
        if (self._changes(game.id).get("coach") or {}).get("trial"):
            raise ConfigError("Ya hay una prueba en curso.")
        if self._changes(game.id).get("experiment"):
            raise ConfigError("Hay un experimento en marcha en este juego: termínalo o cancélalo antes de optimizar.")
        if self._guide_active(self._changes(game.id)):
            raise ConfigError("La guía de ajustes está en marcha en este juego: termínala o detenla antes de "
                              "optimizar.")
        done, problems = [], []
        held = [r for r in plan["rows"] if r["changes"] and not (r.get("risk") or {}).get("may_apply", True)]
        for row in held:
            row["changes"] = False
        pc_held = [r for r in plan["rows"] if r["changes"] and r["name"] in (hold or set())]
        for row in pc_held:
            row["changes"] = False
        file_rows = [r for r in plan["rows"] if r["changes"] and r["method"] == optimizer.FILE]
        save_rows = [r for r in file_rows if (r.get("file") or {}).get("format") == "gvas"]
        ini_rows = [r for r in file_rows if r not in save_rows]
        if file_rows or plan["hidden_file_changes"]:
            if plan["running"]:
                problems.append(f"{game.name} está abierto: sus ajustes no se han tocado. Ciérralo y vuelve a optimizar.")
            else:
                written_rows = []
                try:
                    if ini_rows or plan["hidden_file_changes"]:
                        self._graphics.apply(game.id, mode)
                        written_rows += ini_rows
                        count = len(ini_rows) + plan["hidden_file_changes"]
                        done.append("Ajustes del juego: 1 cambio escrito (se comprobará al abrir y cerrar el juego)"
                                    if count == 1 else f"Ajustes del juego: {count} cambios escritos "
                                    "(se comprobarán al abrir y cerrar el juego)")
                except Exception as exc:
                    problems.append(f"Ajustes del juego: {exc}")
                if save_rows:
                    try:
                        names = self._write_save_rows(game, save_rows)
                        written_rows += save_rows
                        done.append(f"Guardado de ajustes del juego ({', '.join(names)}): 1 cambio escrito, con "
                                    "copia (se comprobará al abrir y cerrar el juego)" if len(save_rows) == 1 else
                                    f"Guardado de ajustes del juego ({', '.join(names)}): {len(save_rows)} cambios "
                                    "escritos, con copia (se comprobarán al abrir y cerrar el juego)")
                    except (OSError, ConfigError, ue_save.WriteError) as exc:
                        problems.append(f"Guardado de ajustes del juego: {exc}")
                if written_rows:
                    written = self._changes(game.id)
                    written["batch"] = {
                        "written_at": datetime.now(timezone.utc).isoformat(), "mode_name": OPTIMIZE_MODES[mode],
                        "mode": mode, "baseline": verifier.fps_stats(self._history(game.id)[-120:]),
                        "items": [r["file"] for r in written_rows if r.get("file")]}
                    for r in written_rows:
                        if r.get("file"):
                            self._note_written(written, r["file"]["path"], r["file"]["section"], r["file"]["key"],
                                               r["file"]["target"], r["file"].get("before"))
                    self._save_changes(game.id, written)
        file_actions = len(done)
        engine_rows = [r for r in plan["rows"] if r["changes"] and r["method"] == optimizer.ENGINE]
        if engine_rows and plan["running"]:
            problems.append(f"{game.name} está abierto: su Engine.ini no se ha tocado. Ciérralo y vuelve a optimizar.")
        elif engine_rows:
            try:
                done.append(self._apply_engine(game, engine_rows, mode))
            except (OSError, StopIteration, KeyError) as exc:
                problems.append(f"Engine.ini del juego: {exc}")
        nvidia_done = 0
        for row in plan["rows"]:
            if row["changes"] and row["method"] == optimizer.NVIDIA:
                try:
                    self.set_nvidia(game.id, row["nvidia"]["key"], row["nvidia"]["value"])
                    nvidia_done += 1
                except ConfigError as exc:
                    problems.append(f"{row['name']}: {exc}")
        if nvidia_done:
            done.append(f"Controlador NVIDIA: {nvidia_done} opciones")
        # Controlador de AMD o de Intel: cada ajuste por separado. Un error en uno lo deja como estaba y no
        # interrumpe el resto de la optimización.
        _, driver = self._game_driver()
        driver_done = 0
        for row in plan["rows"]:
            if row["changes"] and row.get("driver") and driver is not None:
                try:
                    with self._lock:
                        mine = self._changes(game.id)
                        self._gpu_set(game, driver, row["driver"]["key"], row["driver"]["value"], mine)
                        self._save_changes(game.id, mine)
                    driver_done += 1
                except ConfigError as exc:
                    problems.append(f"{row['name']}: {exc}")
        if driver_done:
            done.append(f"{gpu_driver.method_name(driver.vendor)}: {driver_done} opciones"
                        + (" (se ponen al abrir el juego y se quitan al cerrarlo)"
                           if driver.scope == gpu_driver.SESSION else ""))
        for row in plan["rows"]:
            if row["changes"] and row["method"] == optimizer.WINDOWS:
                try:
                    if "values" in row["windows"]:           # las otras opciones de Windows por juego
                        for key, value in row["windows"]["values"].items():
                            self.set_windows_setting(game.id, key, value)
                        done.append(f"Windows: {row['name']}")
                    else:
                        self.set_windows_gpu(game.id, row["windows"]["gpu_preference"])
                        done.append("Windows: tarjeta gráfica preferida")
                except ConfigError as exc:
                    problems.append(f"Windows: {exc}")
        changes = self._changes(game.id)
        changes["optimized"] = {"mode": mode, "mode_name": OPTIMIZE_MODES[mode],
                                "at": datetime.now(timezone.utc).isoformat()}
        if done or problems:
            self._remember(changes, OPTIMIZE_MODES[mode], done, problems)
        self._save_changes(game.id, changes)
        self._record("optimize.apply", game=game.id, mode=mode, done=done, problems=problems)
        result = self.optimize_plan(game.id, mode)
        result["applied"] = done
        result["problems"] = problems
        result["mixed_changes"] = len(done) > file_actions or bool(plan["hidden_file_changes"])
        result["risk_held"] = [{"name": r["name"], **r["risk"]} for r in held]
        result["pc_held"] = [r["name"] for r in pc_held]
        return result

    @_locked
    def optimize_restore(self, game_id: str) -> dict:
        return self._optimize_restore(game_id)

    def _optimize_restore(self, game_id: str) -> dict:
        with self._ops_lock:
            self._ops.append("Restaurando la configuración")
        try:
            return self._optimize_restore_body(game_id)
        finally:
            with self._ops_lock:
                self._ops.remove("Restaurando la configuración")

    def _optimize_restore_body(self, game_id: str) -> dict:
        """Deshace todo lo que NEXUS cambió en este juego: archivo, controlador y Windows."""
        game = self._game(game_id)
        done, problems = [], []
        if self._running(game.id):
            raise ConfigError(f"{game.name} está abierto: ciérralo antes de restaurar.")
        experiment = self._changes(game.id).get("experiment")
        if experiment and experiment.get("auto"):
            self.cancel_experiment(game.id)                 # la prueba que puso AUTO AI se deshace con lo demás
            done.append("Ajuste en prueba")
        elif experiment:
            raise ConfigError("Hay un experimento en marcha: cancélalo antes de restaurar.")
        if self._graphics is not None:
            try:
                if self._restore_graphics(game).get("restored"):
                    done.append("Archivo de ajustes del juego")
            except Exception as exc:
                problems.append(f"Archivo del juego: {exc}")
        try:
            for name in self._restore_other_backups(game):
                done.append(f"Guardado de ajustes del juego ({name})")
        except OSError as exc:
            problems.append(f"Guardado de ajustes: {exc}")
        changes = self._changes(game.id)
        try:
            if self._door_drop(game, changes):                    # la sonda de la prueba de puertas, si estaba puesta
                self._save_changes(game.id, changes)
                done.append("Prueba de puertas")
        except OSError as exc:
            problems.append(f"Prueba de puertas: {exc}")
        if changes.get("engine_ini"):
            try:
                engine_ini.restore(changes["engine_ini"])
                changes["engine_ini"] = None
                self._save_changes(game.id, changes)
                done.append("Engine.ini del juego")
            except OSError as exc:
                problems.append(f"Engine.ini del juego: {exc}")
        if changes.get("nvidia"):
            try:
                self.restore_nvidia(game.id)
                done.append("Controlador NVIDIA")
            except ConfigError as exc:
                problems.append(f"Controlador NVIDIA: {exc}")
        with self._lock:                                  # controlador de AMD o de Intel, si NEXUS lo cambió
            driver_done, driver_problems = self._restore_drivers(game)
        done += driver_done
        problems += driver_problems
        if self._changes(game.id).get("windows"):
            try:
                self.restore_windows(game.id)
                done.append("Windows")
            except ConfigError as exc:
                problems.append(f"Windows: {exc}")
        changes = self._changes(game.id)
        changes["optimized"] = None
        if changes.get("coach") and not problems:
            changes["coach"] = {"mode": "suggest", "status": "restored"}
            changes.pop("coach_files", None)
        changes["batch"] = None      # ya no hay nada escrito que comprobar
        changes["written"] = {}
        if (changes.get("last_result") or {}).get("library_auto"):
            changes["last_result"]["auto_decided"] = True
        changes["auto_follow"] = False   # restaurar también detiene el seguimiento automático
        changes["last_auto"] = None
        changes["guide"] = None          # y la guía: lo que tuviera en prueba ya ha vuelto con lo demás
        changes["last_group"] = None
        changes["file_tests"] = None     # y las pruebas de AUTO AI en el archivo del juego
        if done or problems:
            self._remember(changes, "Restauración", done, problems)
        self._save_changes(game.id, changes)
        self._record("optimize.restore", game=game.id, done=done, problems=problems)
        return {"restored": done, "problems": problems}

    def _nexus_touched(self, game) -> bool:
        """¿Queda en este juego algo que NEXUS cambió y que «Restaurar todo» devolvería?"""
        changes = self._changes(game.id)
        if any(changes.get(key) for key in ("experiment", "engine_ini", "nvidia", "windows", "file_backups")):
            return True
        if any(state for key in ("gpu_driver", "gpu_profile") for state in (changes.get(key) or {}).values()):
            return True
        if self._guide_active(changes):
            return True
        backups = self._data_dir / "graphics" / "backups" / game.id      # las copias de los archivos del juego
        return backups.is_dir() and any(backups.iterdir())

    def restore_all(self) -> list[dict]:
        """Al desinstalar: «Restaurar todo» en cada juego en el que NEXUS cambió algo.

        Un juego abierto no se toca y un fallo no detiene a los demás: las dos cosas quedan anotadas
        en lo que se devuelve. Los juegos sin cambios de NEXUS no aparecen.
        """
        rows = []
        for game in self.library.games():
            row = {"id": game.id, "name": game.name, "open": False, "restored": [], "problems": []}
            try:
                if not self._nexus_touched(game):
                    continue
                rows.append(row)
                if self._running(game.id):
                    row["open"] = True
                    continue
                if self._changes(game.id).get("experiment"):
                    self.cancel_experiment(game.id)
                    row["restored"].append("Ajuste en prueba")
                result = self.optimize_restore(game.id)
                row["restored"] += result["restored"]
                row["problems"] += result["problems"]
            except Exception as exc:                      # nada de un juego puede dejar sin restaurar a los demás
                if row not in rows:
                    rows.append(row)
                row["problems"].append(str(exc) or type(exc).__name__)
        self._record("optimize.restore_all", games=[r["id"] for r in rows],
                     open=[r["id"] for r in rows if r["open"]],
                     problems=sum(len(r["problems"]) for r in rows))
        return rows

    def library_status(self, game_id: str) -> dict:
        """Resumen de la biblioteca. No inicia un análisis ni comprueba cambios pendientes."""
        game = self._game(game_id)
        target, enabled = self._fps_limit(game.id)
        try:
            report = json.loads(self._report_path(game.id).read_text(encoding="utf-8"))
            access = report["methods"]["game_files"]["state"]
        except (OSError, ValueError, KeyError, TypeError):
            access = None
        return {"file_state": access, "fps_target_enabled": enabled,
                "fps_target": (target or int(self._fps_target())) if enabled else None}

    def report(self, game_id: str) -> dict:
        """Último análisis guardado; si no hay, se hace ahora."""
        game = self._game(game_id)
        pending = self._changes(game.id)
        if pending.get("experiment") or pending.get("batch"):
            return self.analyze(game.id)   # con una comprobación en marcha el estado cambia solo
        try:
            return json.loads(self._report_path(game.id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self.analyze(game.id)

    def overview(self) -> list[dict]:
        rows = []
        for game in self.library.games():
            data = self.report(game.id)
            rows.append({
                "id": game.id, "name": game.name, "engine": data["engine"]["name"],
                "anticheat": data["anticheat"], "compatibility": data["compatibility"],
                "config_files": len(data["config_files"]), "counts": data["counts"],
                "methods": {name: method["state"] for name, method in data["methods"].items()},
                "analyzed_at": data["analyzed_at"],
            })
        return rows


class GameConfigModule(NexusModule):
    id = "game_config"
    name = "NEXUS Universal Game Configuration"
    stage = 13
    description = (
        "Descubre y lee los ajustes gráficos de cada juego por cuatro métodos (archivos del juego, "
        "controlador de la gráfica, Windows y menú del juego), con el estado real de cada uno."
    )

    def __init__(self, service: GameConfigService | None = None) -> None:
        self._service = service
        self.runtime = Monitor()
        self._stop = threading.Event()
        self._watcher: threading.Thread | None = None

    def start(self) -> None:
        """Vigila el cierre de los juegos para que AUTO AI siga sola después de cada partida."""
        if self._watcher is not None:
            return
        self._stop.clear()
        if self._service is None:                      # el servicio real del agente, no uno de prueba
            self._hook_launch()

        def loop() -> None:
            import time
            was_open: set = set()
            closed_at: dict = {}
            warmed: set = set()
            try:                                       # si NEXUS se cerró con una partida de AMD a medias
                self.service.session_recover()
            except Exception:
                pass
            from nexus_agent.core import lifecycle
            next_follow = 0.0
            while not self._stop.wait(1.5 if was_open else 15):
                if lifecycle.current().blocked():      # cerrándose: no se empieza nada tras una partida
                    continue
                if was_open:
                    try:
                        self.service.sample_settings()
                    except Exception as exc:
                        detector.LOG.warning("settings: %s", exc)
                now = time.monotonic()
                if now < next_follow:
                    continue
                next_follow = now + 15
                try:
                    was_open = self.service.follow_step(was_open, closed_at, now)
                except Exception:
                    pass
                try:                                   # lo que las lecturas ya no guardan ni comprueban
                    self.service.warm(warmed)
                except Exception:
                    pass

        self._watcher = threading.Thread(target=loop, name="nexus-auto-follow", daemon=True)
        self._watcher.start()

    def stop(self) -> None:
        self._stop.set()
        self.runtime.stop()
        watcher, self._watcher = self._watcher, None
        if watcher is not None and watcher is not threading.current_thread():
            watcher.join(timeout=30)                   # que termine su paso: nada se corta a medias
        if self._service is not None:
            try:                                       # el controlador vuelve a como estaba aunque el juego siga abierto
                self._service.session_stop()
            except Exception:
                pass

    def _hook_launch(self) -> None:
        """Antes de abrir un juego desde NEXUS se ponen sus ajustes del controlador («modo partida» de AMD)."""
        from nexus_agent.modules.game_center import MODULE as game_center

        def before_launch(game_id: str) -> None:
            self.service.session_begin(game_id, launched=True)

        game_center.before_launch = before_launch

    @property
    def service(self) -> GameConfigService:
        if self._service is None:
            from nexus_agent.modules.game_center import MODULE as game_center

            from nexus_agent.core.audit import AuditLog
            from nexus_agent.modules.smart_graphics import MODULE as smart_graphics

            settings = Settings.from_env()
            self._service = GameConfigService(
                game_center.library, settings.data_dir,
                history=lambda game_id: game_center.recorder.measurements(game_id, 720),
                audit=AuditLog(settings.audit_log_path), graphics=smart_graphics.service)
            # Smart Graphics pregunta aquí si el usuario autorizó ese juego con antitrampas.
            smart_graphics.service.anticheat_allowed = self._service.file_writes_allowed
        return self._service

    def probe(self) -> ModuleHealth:
        return ModuleHealth(ModuleState.READY, "Descubrimiento y lectura de ajustes por juego (fase 1)")

    def router(self) -> APIRouter:
        r = APIRouter()

        def guarded(fn):
            try:
                return fn()
            except KeyError as exc:
                raise HTTPException(404, str(exc).strip("'"))
            except ConfigError as exc:
                raise HTTPException(409, str(exc))

        def confirmed(flag: bool) -> None:
            if not flag:
                raise HTTPException(400, "Cambiar un ajuste requiere confirm=true")

        @r.get("/runtime")
        def runtime_status() -> dict:
            return self.runtime.status()

        @r.post("/runtime")
        def runtime_action(body: LabRequest) -> dict:
            from nexus_agent.core import lifecycle
            confirmed(body.confirm)
            if body.action == "stop":
                self.runtime.stop()
            else:
                if lifecycle.current().blocked():
                    raise HTTPException(409, "Solo lectura")
                try:
                    self.runtime.start(body.session, body.target, body.confirm)
                except (OSError, ValueError) as exc:
                    raise HTTPException(409, str(exc))
            return self.runtime.status()

        @r.get("/games")
        def overview() -> list[dict]:
            return self.service.overview()

        @r.get("/games/{game_id}")
        def report(game_id: str) -> dict:
            return guarded(lambda: self.service.report(game_id))

        @r.post("/games/{game_id}/analyze")
        def analyze(game_id: str, rescan: bool = False) -> dict:
            """Vuelve a analizar el juego. Solo lee: no modifica ningún archivo ni ajuste.

            rescan=true: el detector vuelve a buscar los archivos de ajustes sin usar su caché.
            """
            return guarded(lambda: self.service.analyze(game_id, rescan=rescan))

        @r.post("/games/{game_id}/config-file")
        def choose_config_file(game_id: str, body: ConfigFileRequest) -> dict:
            """Elige a mano el archivo de ajustes del juego. Solo cambia qué archivo lee NEXUS."""
            return guarded(lambda: self.service.set_config_file(game_id, body.path))

        @r.post("/games/{game_id}/config-file/clear")
        def clear_config_file(game_id: str) -> dict:
            return guarded(lambda: self.service.clear_config_file(game_id))

        @r.get("/games/{game_id}/detector/trace")
        def detector_trace(game_id: str) -> dict:
            return guarded(lambda: self.service.detector_trace(game_id))

        @r.post("/detector/scan-all")
        def scan_all(rescan: bool = False) -> dict:
            """Tabla de depuración del detector para todos los juegos. Solo lee."""
            return self.service.scan_all(rescan=rescan)

        # ---- investigación profunda: solo lee el juego

        @r.get("/games/{game_id}/research")
        def research_status(game_id: str) -> dict:
            return guarded(lambda: self.service.research_status(game_id))

        @r.post("/games/{game_id}/research/scan")
        def research_scan(game_id: str) -> dict:
            return guarded(lambda: self.service.research_scan(game_id))

        @r.post("/games/{game_id}/research/learn/start")
        def research_learn_start(game_id: str, body: LearnRequest) -> dict:
            return guarded(lambda: self.service.research_learn_start(game_id, body.option))

        @r.post("/games/{game_id}/research/learn/finish")
        def research_learn_finish(game_id: str, body: LearnRequest) -> dict:
            return guarded(lambda: self.service.research_learn_finish(game_id, body.value))

        @r.post("/games/{game_id}/research/learn/cancel")
        def research_learn_cancel(game_id: str) -> dict:
            return guarded(lambda: self.service.research_learn_cancel(game_id))

        # ---- toda la biblioteca de una vez, y el permiso para juegos con antitrampas

        @r.get("/events")
        def events() -> list[dict]:
            """Lo que NEXUS cambió sola después de las últimas partidas (para avisar en Windows)."""
            return self.service.events()

        @r.get("/library-auto")
        def library_auto() -> dict:
            return self.service.library_auto()

        @r.post("/library-auto")
        def set_library_auto(body: LibraryAutoRequest) -> dict:
            confirmed(body.confirm)
            return guarded(lambda: self.service.set_library_auto(body.enabled, body.goal))

        @r.post("/auto")
        def auto_all(body: AutoRequest) -> dict:
            """AUTO AI en todos los juegos: investigación profunda y aplicación."""
            confirmed(body.confirm)
            return guarded(self.service.auto_all)

        @r.post("/games/{game_id}/automation")
        def automation(game_id: str, body: CoachRequest) -> dict:
            confirmed(body.confirm)
            return guarded(lambda: self.service.coach.command(game_id, body.action, body.goal))

        @r.post("/games/{game_id}/auto")
        def auto_game(game_id: str, body: AutoRequest) -> dict:
            """AUTO AI en un juego: investiga, aplica, decide sobre lo probado y deja la siguiente prueba."""
            confirmed(body.confirm)
            return guarded(lambda: self.service.auto_game(game_id, body.goal))

        @r.post("/games/{game_id}/auto/pause")
        def pause_follow(game_id: str, body: AutoRequest) -> dict:
            confirmed(body.confirm)
            return guarded(lambda: self.service.pause_follow(game_id))

        @r.post("/games/{game_id}/fps-target")
        def fps_target(game_id: str, body: FpsTargetRequest) -> dict:
            """Objetivo de FPS de este juego (None lo quita) y su interruptor. Solo guarda la preferencia."""
            return guarded(lambda: self.service.set_fps_target(game_id, body.fps, body.enabled))

        @r.post("/games/{game_id}/allow-settings-file")
        def allow_settings_file(game_id: str, body: AllowRequest) -> dict:
            if body.allow:
                confirmed(body.confirm)
            return guarded(lambda: self.service.allow_file_writes(game_id, body.allow, body.untested))

        @r.post("/games/{game_id}/allow-engine-ini")
        def allow_engine_ini(game_id: str, body: AllowRequest) -> dict:
            """Permiso aparte para el Engine.ini de un juego con antitrampas (online puede verse como trampa)."""
            if body.allow:
                confirmed(body.confirm)
            return guarded(lambda: self.service.allow_engine_writes(game_id, body.allow))

        @r.post("/games/{game_id}/locks")
        def locks_set(game_id: str, body: LocksRequest) -> dict:
            """Lo que NEXUS no toca en este juego (lo que ya había cambiado ahí vuelve a como estaba)."""
            return guarded(lambda: self.service.set_locks(game_id, body.categories))

        # ---- guía de ajustes: cada ajuste por separado, medido; decide la persona

        @r.get("/games/{game_id}/guide")
        def guide_status(game_id: str) -> dict:
            """Lo medido de cada ajuste y lo que toca hacer ahora."""
            return guarded(lambda: self.service.guide_status(game_id))

        @r.post("/games/{game_id}/guide/start")
        def guide_start(game_id: str, body: GuideStartRequest) -> dict:
            confirmed(body.confirm)
            return guarded(lambda: self.service.guide_start(game_id))

        @r.post("/games/{game_id}/guide/stop")
        def guide_stop(game_id: str) -> dict:
            return guarded(lambda: self.service.guide_stop(game_id))

        @r.post("/games/{game_id}/guide/forget")
        def guide_forget(game_id: str, body: GuideStartRequest) -> dict:
            """Olvida lo comprobado en este PC sobre el juego para repetir la guía desde cero."""
            confirmed(body.confirm)
            return guarded(lambda: self.service.guide_forget(game_id))

        @r.post("/games/{game_id}/guide/apply")
        def guide_apply(game_id: str, body: GuideApplyRequest) -> dict:
            confirmed(body.confirm)
            return guarded(lambda: self.service.guide_apply(game_id, body.ids))

        # ---- optimización en un clic

        @r.get("/games/{game_id}/library-status")
        def library_status(game_id: str) -> dict:
            return guarded(lambda: self.service.library_status(game_id))

        @r.get("/games/{game_id}/optimize")
        def optimize_plan(game_id: str, mode: str = "auto") -> dict:
            """Valor actual y recomendado de cada ajuste para un objetivo. No cambia nada."""
            return guarded(lambda: self.service.optimize_plan(game_id, mode))

        @r.post("/games/{game_id}/optimize")
        def optimize_apply(game_id: str, body: OptimizeRequest) -> dict:
            confirmed(body.confirm)
            if body.coached:
                return guarded(lambda: self.service.coach.once(game_id, body.mode))
            return guarded(lambda: self.service.optimize_apply(game_id, body.mode))

        @r.post("/games/{game_id}/optimize/restore")
        def optimize_restore(game_id: str) -> dict:
            return guarded(lambda: self.service.optimize_restore(game_id))

        # ---- fase 2: cambios reversibles (permiso «graphics»)

        @r.post("/games/{game_id}/engine-var")
        def engine_var(game_id: str, body: EngineVarRequest) -> dict:
            """Prueba UNA variable del motor por Engine.ini (con copia; se mide al jugar)."""
            confirmed(body.confirm)
            return guarded(lambda: self.service.engine_try(game_id, body.cvar, body.value, body.accept_risk))

        @r.get("/games/{game_id}/intel")
        def intel(game_id: str) -> dict:
            """Ficha universal del juego (solo lectura)."""
            return guarded(lambda: self.service.intel(game_id))

        @r.get("/learning")
        def learning() -> dict:
            """Aprendizaje local (0.42): si está encendido y cuánto hay guardado en este PC."""
            return self.service.learning_status()

        @r.post("/learning")
        def learning_set(body: LearningRequest) -> dict:
            return self.service.set_learning(body.enabled)

        @r.post("/games/{game_id}/menu-reading")
        def menu_reading(game_id: str, body: MenuReading) -> dict:
            confirmed(body.confirm)
            return guarded(lambda: self.service.record_menu(game_id, body.rows, body.clear))

        @r.post("/learning/erase")
        def learning_erase(body: LearningEraseRequest) -> dict:
            """Borra lo aprendido (todo o de un juego). Pide confirm=true."""
            confirmed(body.confirm)
            return guarded(lambda: self.service.erase_learning(body.game_id or None))

        @r.get("/games/{game_id}/pcfit")
        def pc_fit(game_id: str, mode: str = "auto") -> dict:
            """Optimización recomendada para este PC (solo lectura: no aplica nada)."""
            return guarded(lambda: self.service.pc_fit(game_id, mode))

        @r.get("/games/{game_id}/risk")
        def risk_review(game_id: str) -> dict:
            """Avisos de riesgo pendientes y consentimientos dados en este juego."""
            return guarded(lambda: self.service.risk_review(game_id))

        @r.post("/games/{game_id}/risk-check")
        def risk_check(game_id: str, body: RiskCheckRequest) -> dict:
            """Clasifica una variable con su valor antes de probarla (solo lectura)."""
            return guarded(lambda: self.service.risk_check(game_id, body.cvar, body.value, body.file, body.section))

        @r.post("/games/{game_id}/risk-consent")
        def risk_consent(game_id: str, body: RiskConsentRequest) -> dict:
            """Acepta (o retira) el aviso de unas modificaciones concretas de este juego."""
            if body.accept:
                confirmed(body.confirm)
            return guarded(lambda: self.service.risk_consent(game_id, body.ids, body.accept))

        @r.post("/games/{game_id}/experiment")
        def experiment(game_id: str, body: ExperimentRequest) -> dict:
            """Prueba UN ajuste del archivo del juego. Con copia de seguridad previa."""
            confirmed(body.confirm)
            return guarded(lambda: self.service.start_experiment(game_id, body.key, body.value, body.anticheat_ack,
                                                                 body.file, body.accept_risk, body.section))

        @r.post("/games/{game_id}/experiment/cancel")
        def experiment_cancel(game_id: str) -> dict:
            return guarded(lambda: self.service.cancel_experiment(game_id))

        @r.post("/games/{game_id}/nvidia")
        def nvidia_set(game_id: str, body: NvidiaRequest) -> dict:
            confirmed(body.confirm)
            return guarded(lambda: self.service.set_nvidia(game_id, body.key, body.value))

        @r.post("/games/{game_id}/nvidia/restore")
        def nvidia_restore(game_id: str, body: NvidiaRestoreRequest) -> dict:
            return guarded(lambda: self.service.restore_nvidia(game_id, body.key))

        @r.post("/games/{game_id}/gpu-driver")
        def gpu_driver_set(game_id: str, body: GpuDriverRequest) -> dict:
            """Cambia un ajuste del controlador de la gráfica (NVIDIA, AMD o Intel) para este juego."""
            confirmed(body.confirm)
            return guarded(lambda: self.service.set_gpu_driver(game_id, body.key, body.value))

        @r.post("/games/{game_id}/gpu-driver/restore")
        def gpu_driver_restore(game_id: str, body: GpuDriverRestoreRequest) -> dict:
            return guarded(lambda: self.service.restore_gpu_driver(game_id, body.key))

        @r.get("/gpu-driver/diagnostics")
        def gpu_driver_diagnostics() -> dict:
            """Para «Exportar diagnóstico»: qué controlador se usa, si ADLX o IGCL cargaron y qué se escribió."""
            return self.service.gpu_diagnostics()

        @r.post("/games/{game_id}/windows")
        def windows_set(game_id: str, body: WindowsRequest) -> dict:
            confirmed(body.confirm)
            return guarded(lambda: self.service.set_windows_gpu(game_id, body.gpu_preference))

        @r.post("/games/{game_id}/windows/setting")
        def windows_setting(game_id: str, body: WindowsSettingRequest) -> dict:
            """Otra opción de Windows por juego: optimizaciones de ventana, frecuencia variable o HDR automático."""
            confirmed(body.confirm)
            return guarded(lambda: self.service.set_windows_setting(game_id, body.key, body.value))

        @r.post("/games/{game_id}/windows/restore")
        def windows_restore(game_id: str) -> dict:
            return guarded(lambda: self.service.restore_windows(game_id))

        return r


MODULE = GameConfigModule()
