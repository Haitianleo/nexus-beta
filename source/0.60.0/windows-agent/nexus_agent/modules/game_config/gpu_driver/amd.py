"""Ajustes 3D del controlador de AMD, con ADLX (SDK de AMD, licencia propia), a través de `nexus-amd.exe`.

ADLX no guarda estos ajustes por juego: son de toda la gráfica (`GetAntiLag(IADLXGPU*, …)`). Por eso
`scope = "session"`: NEXUS los pone al abrir el juego y los devuelve a como estaban al cerrarlo; de
eso se encarga el servicio (game_config), que guarda antes cómo estaba todo.

`nexus-amd.exe` es una pieza aparte (third_party/nexus-amd, compilada en GitHub Actions con el SDK
de ADLX en el commit 32b5a740d42295c5dfe9026b9f52683da0f3af91). Recibe por la entrada estándar una
línea JSON por petición y contesta una línea JSON por cada una, con una lista cerrada de
operaciones: `info`, `read` y `set {key, value}`. Al ser otro proceso, si el controlador falla no
se cae el agente. Si ADLX no carga (no hay gráfica AMD o el controlador es antiguo), contesta
`available: false` con el motivo.

La pieza solo se ejecuta si Windows ve una gráfica AMD: en cualquier otro equipo ni se arranca
(el SDK de ADLX no es MIT: lleva el «ADLX SDK License Agreement» de AMD, que es para usar con
productos de AMD). En la 0.40.0 la pieza no va en el instalador (falta el acuerdo de usuario que
pide esa licencia): sin ella, el controlador de AMD sale como no disponible, con su motivo.

Incompatibilidades que documenta ADLX (I3DSettings.h de ese commit): Radeon Chill no puede ir con
Anti-Lag ni con Boost, y Enhanced Sync no puede ir con la sincronización vertical; al activar una,
el controlador apaga la otra. Por eso antes de la primera escritura se guarda cómo está TODO
(`begin`) y al terminar se devuelve también lo que el controlador cambió por su cuenta (`end`).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from .base import AMD, SESSION, DriverError, GpuDriver, has_vendor, real_adapters, setting_row

EXE_NAME = "nexus-amd.exe"
PROTOCOL = 1
TIMEOUT = 25.0            # segundos; iniciar ADLX tarda poco, pero un cambio puede dejar la pantalla en negro un momento
READ_TTL = 4.0            # una lectura vale unos segundos: el análisis de un juego pregunta varias veces seguidas
MISSING_TTL = 60.0        # sin pieza o sin gráfica AMD no se vuelve a intentar a cada momento
CARD_TTL = 30.0           # cada cuánto se vuelve a mirar si Windows ve una gráfica AMD
MISSING = ("Esta versión de NEXUS todavía no incluye la pieza para el controlador de AMD (nexus-amd.exe): "
           "sus ajustes llegarán en una versión próxima")
NO_AMD_CARD = "No hay ninguna gráfica AMD en este equipo"
TOGGLE, NUMBER, MODE, LIMIT, ANISO, TESS = "toggle", "number", "mode", "limit", "aniso", "tess"
TESS_OVERRIDE = 2         # T_MODE_OVERRIDE_APP_SETTINGS
TESS_BASE = 1000          # teselado forzado a un nivel: 1000 + nivel (ADLX_TESSELLATION_LEVEL)
ON_OFF = {0: "Desactivado", 1: "Activado"}

# Lo único que NEXUS puede cambiar en el controlador de AMD: ajuste -> valores admitidos.
# Enumeraciones de ADLXDefines.h (commit 32b5a740…): ADLX_WAIT_FOR_VERTICAL_REFRESH_MODE (0-3),
# ADLX_ANISOTROPIC_FILTERING_LEVEL (2, 4, 8, 16), ADLX_TESSELLATION_MODE (0-2) y
# ADLX_TESSELLATION_LEVEL (1 = desactivado, 2, 4, 6, 8, 16, 32, 64).
SETTINGS = {
    "anti_lag": {"label": "Radeon Anti-Lag", "category": "Latencia", "kind": TOGGLE, "group": "anti_lag"},
    "chill": {"label": "Radeon Chill", "category": "Energía", "kind": TOGGLE, "group": "chill"},
    "chill_min_fps": {"label": "Radeon Chill: FPS mínimos", "category": "Energía", "kind": NUMBER, "group": "chill",
                      "field": "min_fps"},
    "chill_max_fps": {"label": "Radeon Chill: FPS máximos", "category": "Energía", "kind": NUMBER, "group": "chill",
                      "field": "max_fps"},
    "boost": {"label": "Radeon Boost", "category": "Resolución dinámica", "kind": TOGGLE, "group": "boost"},
    "vsync": {"label": "Esperar a la actualización vertical", "category": "Sincronización vertical", "kind": MODE,
              "group": "vsync",
              "values": {0: "Siempre desactivada", 1: "Desactivada, salvo que el juego la pida",
                         2: "Activada, salvo que el juego la quite", 3: "Siempre activada"}},
    # «Frame Rate Target Control» en el programa de AMD
    "frame_limit": {"label": "Límite de FPS", "category": "Límite de FPS", "kind": LIMIT,
                    "group": "frame_limit"},
    "enhanced_sync": {"label": "Radeon Enhanced Sync", "category": "Sincronización vertical", "kind": TOGGLE,
                      "group": "enhanced_sync"},
    "sharpening": {"label": "Radeon Image Sharpening", "category": "Nitidez", "kind": TOGGLE, "group": "sharpening"},
    "anisotropic": {"label": "Filtrado anisótropo", "category": "Texturas", "kind": ANISO, "group": "anisotropic",
                    "values": {0: "Lo decide el juego", 2: "2x", 4: "4x", 8: "8x", 16: "16x"}},
    "tessellation": {"label": "Teselado", "category": "Teselado", "kind": TESS, "group": "tessellation",
                     "values": {0: "Optimizado por AMD", 1: "Lo decide el juego", 1001: "Desactivado", 1002: "2x",
                                1004: "4x", 1006: "6x", 1008: "8x", 1016: "16x", 1032: "32x", 1064: "64x"}},
    "afmf": {"label": "AMD Fluid Motion Frames", "category": "Generación de fotogramas", "kind": TOGGLE,
             "group": "afmf"},
}
REASONS = {"no_library": "no hay controlador de AMD con ADLX en este equipo", "adlx_init": "ADLX no se pudo iniciar",
           "no_gpu": "ADLX no encontró ninguna gráfica AMD", "no_services": "el controlador no ofrece los ajustes 3D",
           "unknown_key": "ajuste desconocido", "bad_value": "valor fuera de lo que admite el controlador",
           "not_supported": "esta gráfica no admite el ajuste", "adlx": "el controlador devolvió un error"}


def find_exe(data_dir=None) -> Path | None:
    candidates = []
    override = os.environ.get("NEXUS_AMD_DIR")
    if override:
        candidates.append(Path(override))
    if getattr(sys, "frozen", False):          # instalado: <NEXUS>\agent\nexus-agent.exe
        candidates.append(Path(sys.executable).resolve().parent.parent / "tools" / "amd")
    if data_dir:
        candidates.append(Path(data_dir) / "tools" / "amd")
    for directory in candidates:
        if (directory / EXE_NAME).is_file():
            return directory / EXE_NAME
    return None


def _reason(reply: dict) -> str:
    text = REASONS.get(str(reply.get("error") or reply.get("reason") or ""), "error desconocido")
    return f"{text}, código {reply['code']}" if isinstance(reply.get("code"), int) and reply["code"] else text


class AmdDriver(GpuDriver):
    """Ajustes 3D de toda la gráfica AMD («modo partida»)."""

    vendor, scope = AMD, SESSION
    settings = SETTINGS

    def __init__(self, data_dir=None, runner=None, clock=time.monotonic, adapters=real_adapters) -> None:
        self._data_dir = data_dir
        self._runner = runner                # las pruebas inyectan un controlador de mentira: (peticiones) -> respuestas
        self._clock = clock
        self._adapters = adapters            # las tarjetas que ve Windows (inyectable en las pruebas)
        self._card: tuple[float, bool] | None = None
        self._lock = threading.RLock()
        self._cache: tuple[float, dict] | None = None        # (cuándo, última lectura buena)
        self._down: tuple[float, str] | None = None          # (cuándo, por qué no está disponible)
        self._ranges: dict[str, tuple[int, int]] = {}
        self.error = ""

    # ---- la pieza aparte

    def has_card(self) -> bool:
        """¿Ve Windows alguna gráfica AMD? Sin ella, nexus-amd.exe no se ejecuta nunca."""
        now = self._clock()
        if self._card is None or now - self._card[0] >= CARD_TTL:
            try:
                found = has_vendor(self._adapters(), AMD)
            except Exception:
                found = False
            self._card = (now, found)
        return self._card[1]

    def _run(self, requests: list[dict]) -> list[dict]:
        if not self.has_card():              # antes que nada: en un equipo sin AMD la pieza ni se arranca
            raise DriverError(NO_AMD_CARD)
        if self._runner is not None:
            replies = self._runner(requests)
        else:
            exe = find_exe(self._data_dir)
            if exe is None:
                raise DriverError(MISSING)
            payload = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in requests).encode("ascii")
            try:
                done = subprocess.run([str(exe)], input=payload, capture_output=True, timeout=TIMEOUT,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired:
                raise DriverError("El controlador de AMD no respondió a tiempo")
            except OSError as exc:
                raise DriverError(f"No se pudo usar nexus-amd.exe: {exc}")
            try:
                replies = [json.loads(line) for line in done.stdout.decode("utf-8", errors="replace").splitlines()
                           if line.strip()]
            except ValueError:
                raise DriverError("nexus-amd.exe contestó algo que no se entiende")
            if len(replies) != len(requests):
                raise DriverError(f"El controlador de AMD dejó de responder, código {done.returncode}")
        if len(replies) != len(requests) or not all(isinstance(r, dict) for r in replies):
            raise DriverError("El controlador de AMD no contestó a todo")
        return replies

    def _fresh(self) -> dict:
        """Lectura nueva de todos los ajustes (otro proceso: lo guardado, no lo pendiente)."""
        with self._lock:
            self._cache = None
            try:
                reply = self._run([{"op": "read"}])[0]
            except DriverError as exc:
                self._down = (self._clock(), str(exc))
                raise
            if not reply.get("available"):
                self._down = (self._clock(), f"AMD: {_reason(reply)}")
                raise DriverError(self._down[1])
            self._down = None
            self._cache = (self._clock(), reply)
            for key, spec in SETTINGS.items():
                limits = (reply.get("settings") or {}).get(spec["group"], {}).get("range")
                if spec["kind"] in (NUMBER, LIMIT) and isinstance(limits, list) and len(limits) >= 2:
                    self._ranges[key] = (int(limits[0]), int(limits[1]))
            return reply

    def _state(self, fresh: bool = False) -> dict:
        with self._lock:
            now = self._clock()
            if not fresh and self._cache and now - self._cache[0] < READ_TTL:
                return self._cache[1]
            if not fresh and self._down and now - self._down[0] < MISSING_TTL:
                raise DriverError(self._down[1])
            return self._fresh()

    def forget(self) -> None:
        with self._lock:
            self._cache = self._down = self._card = None

    # Fichas confirmadas mediante una prueba A/B en el mismo juego, GPU y versión
    # de ADLX. Sin evidencia real no se habilita un cambio en mitad de la partida.
    LIVE_VALIDATIONS: frozenset[tuple] = frozenset()

    def verified_live(self, game_id, key, value):
        if not self.LIVE_VALIDATIONS or not self.allowed(key, value):
            return False
        info = self.info()
        return bool(info.get("available") and info.get("gpu") and info.get("version")
                    and (game_id, info["gpu"], info["version"], key, value) in self.LIVE_VALIDATIONS)

    def info(self) -> dict:
        base = {"vendor": AMD, "scope": SESSION, "library": "amdadlx64.dll", "tool": EXE_NAME}
        try:
            reply = self._run([{"op": "info"}])[0]
        except DriverError as exc:
            return {**base, "available": False, "version": None, "error": str(exc), "gpu": None}
        available = bool(reply.get("available"))
        chosen = next((g for g in reply.get("gpus") or [] if isinstance(g, dict) and g.get("selected")), {})
        return {**base, "available": available, "version": reply.get("adlx") if available else None,
                "error": None if available else f"AMD: {_reason(reply)}", "gpu": chosen.get("name"),
                "integrated": chosen.get("type") == "integrated" if chosen else None,
                "gpus": [{"name": g.get("name"), "type": g.get("type"), "vram_mb": g.get("vram_mb")}
                         for g in reply.get("gpus") or [] if isinstance(g, dict)]}

    # ---- de lo que dice la pieza a los ajustes de NEXUS

    @staticmethod
    def _parse(key: str, data: dict) -> dict:
        """Estado de un ajuste: su valor para NEXUS y, en `raw`, lo que hace falta para dejarlo igual."""
        spec = SETTINGS[key]
        block = (data.get("settings") or {}).get(spec["group"]) or {}
        if not block.get("supported"):
            return {"found": False}
        kind, group = spec["kind"], spec["group"]
        try:
            if kind == TOGGLE:
                on = int(bool(block["enabled"]))
                return {"found": True, "value": on, "raw": {group: on}}
            if kind == NUMBER:
                value = int(block[spec["field"]])
                return {"found": True, "value": value, "raw": {key: value}}
            if kind == MODE:
                value = int(block["mode"])
                return {"found": True, "value": value, "raw": {group: value}}
            if kind == LIMIT:
                on, fps = int(bool(block["enabled"])), int(block["fps"])
                return {"found": True, "value": fps if on else 0, "raw": {"frame_limit": on, "frame_limit_fps": fps}}
            if kind == ANISO:
                on, level = int(bool(block["enabled"])), int(block["level"])
                return {"found": True, "value": level if on else 0, "raw": {"anisotropic": on, "anisotropic_level": level}}
            mode, level = int(block["mode"]), int(block["level"])
            return {"found": True, "value": TESS_BASE + level if mode == TESS_OVERRIDE else mode,
                    "raw": {"tessellation_mode": mode, "tessellation_level": level}}
        except (KeyError, TypeError, ValueError):
            return {"found": False}

    @staticmethod
    def _text(key: str, value) -> str:
        spec = SETTINGS[key]
        if value is None:
            return "Sin dato"
        if spec["kind"] == TOGGLE:
            return ON_OFF.get(value, f"valor {value}")
        if spec["kind"] == NUMBER:
            return f"{value} FPS"
        if spec["kind"] == LIMIT:
            return "Sin límite" if value == 0 else f"{value} FPS"
        return spec["values"].get(value, f"valor {value}")

    def describe(self, key: str, value) -> str:
        return self._text(key, value) if key in SETTINGS else str(value)

    @staticmethod
    def _steps(key: str, value: int) -> list[tuple[str, int]]:
        """Las órdenes a la pieza para dejar un ajuste en ese valor, en orden."""
        kind, group = SETTINGS[key]["kind"], SETTINGS[key]["group"]
        if kind in (TOGGLE, MODE):
            return [(group, value)]
        if kind == NUMBER:
            return [(key, value)]
        if kind == LIMIT:
            return [("frame_limit", 0)] if value == 0 else [("frame_limit", 1), ("frame_limit_fps", value)]
        if kind == ANISO:
            return [("anisotropic", 0)] if value == 0 else [("anisotropic", 1), ("anisotropic_level", value)]
        if value >= TESS_BASE:
            return [("tessellation_mode", TESS_OVERRIDE), ("tessellation_level", value - TESS_BASE)]
        return [("tessellation_mode", value)]

    @staticmethod
    def _back(key: str, before: dict, now: dict | None) -> list[tuple[str, int]]:
        """Las órdenes para dejar un ajuste como estaba: también el número que tenía aunque estuviera apagado."""
        kind = SETTINGS[key]["kind"]
        raw, current = before.get("raw") or {}, (now or {}).get("raw") or {}
        if kind == LIMIT:
            switch, number, on = "frame_limit", "frame_limit_fps", 1
        elif kind == ANISO:
            switch, number, on = "anisotropic", "anisotropic_level", 1
        elif kind == TESS:
            switch, number, on = "tessellation_mode", "tessellation_level", TESS_OVERRIDE
        else:
            return list(raw.items())
        # El número (FPS, nivel) se pone con el ajuste encendido; después el ajuste vuelve a su estado.
        steps, state = [], current.get(switch)
        if number in raw and current.get(number) != raw[number]:
            if state != on:
                steps.append((switch, on))
                state = on
            steps.append((number, raw[number]))
        if switch in raw and state != raw[switch]:
            steps.append((switch, raw[switch]))
        return steps

    @staticmethod
    def _same(key: str, before: dict, after: dict) -> bool:
        """¿Ha quedado como estaba? Cuenta lo que hace efecto: el valor y si está encendido."""
        return bool(after.get("found")) and after.get("value") == before.get("value")

    def _send(self, steps: list[tuple[str, int]], lead: list[dict] | None = None) -> list[dict]:
        requests = list(lead or []) + [{"op": "set", "key": name, "value": int(value)} for name, value in steps]
        with self._lock:
            self._cache = None
            return self._run(requests)

    # ---- contrato común

    def allowed(self, key: str, value) -> bool:
        spec = SETTINGS.get(key)
        if spec is None or isinstance(value, bool) or not isinstance(value, int):
            return False
        kind = spec["kind"]
        if kind == TOGGLE:
            return value in (0, 1)
        if kind in (NUMBER, LIMIT):
            low, high = self._ranges.get(key, (15, 1000))
            return (kind == LIMIT and value == 0) or low <= value <= high
        return value in spec["values"]

    @staticmethod
    def conflict(wanted: dict) -> str:
        """Lo que ADLX no deja tener encendido a la vez (el controlador apagaría una de las dos)."""
        if wanted.get("chill") == 1 and (wanted.get("anti_lag") == 1 or wanted.get("boost") == 1):
            return "Radeon Chill no puede ir con Radeon Anti-Lag ni con Radeon Boost: el controlador apagaría uno de los dos."
        if wanted.get("enhanced_sync") == 1 and wanted.get("vsync") in (2, 3):
            return "Radeon Enhanced Sync no puede ir con la sincronización vertical activada: el controlador apagaría una de las dos."
        return ""

    def read(self, executables: list[str]) -> dict:
        try:
            data = self._state()
        except DriverError as exc:
            self.error = str(exc)
            return {"available": False, "reason": str(exc)}
        rows = []
        for key, spec in SETTINGS.items():
            state = self._parse(key, data)
            if not state["found"]:
                rows.append(setting_row(key, spec, text="No lo admite esta gráfica"))
                continue
            row = setting_row(key, spec, value=state["value"], text=self._text(key, state["value"]), supported=True,
                              writable=True, source="toda la gráfica")
            if spec["kind"] in (NUMBER, LIMIT):
                low, high = self._ranges.get(key, (15, 1000))
                row["range"] = {"min": low, "max": high, "unit": "FPS", **({"off": 0} if spec["kind"] == LIMIT else {})}
            else:
                row["options"] = [[value, text] for value, text in (spec.get("values") or ON_OFF).items()]
            rows.append(row)
        return {"available": True, "gpu": data.get("gpu"), "library_version": data.get("adlx"),
                "has_own_profile": False, "profile_name": "Ajustes de toda la gráfica", "settings": rows}

    def snapshot(self, executables: list[str], key: str) -> dict:
        if key not in SETTINGS:
            raise DriverError("Ajuste no admitido")
        state = self._parse(key, self._state(fresh=True))
        if not state["found"]:
            raise DriverError("Esta gráfica AMD no admite ese ajuste")
        return state

    def begin(self, executables: list[str]) -> dict | None:
        """Cómo está TODA la gráfica antes de la partida (el controlador apaga solo lo incompatible). Solo lee."""
        data = self._state(fresh=True)
        states = {key: self._parse(key, data) for key in SETTINGS}
        return {"snapshot": {key: state for key, state in states.items() if state["found"]}}

    def write(self, executables: list[str], key: str, value) -> dict:
        """Cambia UN ajuste de la gráfica y comprueba, releyéndolo en otro proceso, que quedó puesto."""
        if key not in SETTINGS or not self.allowed(key, value):
            raise DriverError("Ajuste o valor no admitido")
        replies = self._send(self._steps(key, value), lead=[{"op": "read"}])
        if not replies[0].get("available"):
            raise DriverError(f"AMD: {_reason(replies[0])}")
        before = self._parse(key, replies[0])
        if not before["found"]:
            raise DriverError("Esta gráfica AMD no admite ese ajuste")
        failed = next((r for r in replies[1:] if not r.get("ok")), None)
        after = self._parse(key, self._state(fresh=True))
        if failed is not None:
            raise DriverError(f"El controlador de AMD rechazó el cambio: {_reason(failed)}")
        return {"key": key, "before": before, "after": after,
                "confirmed": bool(after["found"]) and after["value"] == value}

    def restore(self, executables: list[str], key: str, before: dict) -> dict:
        """Deja el ajuste como estaba antes de la partida."""
        if key not in SETTINGS:
            raise DriverError("Ajuste no admitido")
        if not isinstance(before, dict) or not before.get("found"):
            raise DriverError("NEXUS no guardó cómo estaba este ajuste: no lo toca")
        now = self._parse(key, self._state(fresh=True))
        steps = self._back(key, before, now)
        failed = next((r for r in self._send(steps) if not r.get("ok")), None) if steps else None
        after = self._parse(key, self._state(fresh=True))
        if failed is not None and not self._same(key, before, after):
            raise DriverError(f"El controlador de AMD rechazó la restauración: {_reason(failed)}")
        return {"key": key, "after": after, "restored": self._same(key, before, after)}

    def end(self, executables: list[str], state: dict | None) -> list[str]:
        """Al acabar la partida: lo que el controlador cambió por su cuenta también vuelve a como estaba."""
        saved = (state or {}).get("snapshot") or {}
        if not saved:
            return []
        try:
            data = self._state(fresh=True)
            changed = {key: before for key, before in saved.items()
                       if key in SETTINGS and not self._same(key, before, self._parse(key, data))}
            # Primero lo que estaba apagado y después lo que estaba encendido: encender algo apaga lo incompatible.
            for key in sorted(changed, key=lambda name: bool(changed[name].get("value"))):
                steps = self._back(key, changed[key], self._parse(key, data))
                if steps:
                    self._send(steps)
            data = self._state(fresh=True)
        except DriverError as exc:
            return [str(exc)]
        return [f"{SETTINGS[key]['label']} no volvió a como estaba." for key, before in saved.items()
                if key in SETTINGS and not self._same(key, before, self._parse(key, data))]
