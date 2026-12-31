"""NEXUS AI Brain: órdenes en español o en inglés, entendidas en local.

No usa Internet ni ningún modelo externo: reconoce un conjunto cerrado de
órdenes por sus palabras clave. Las consultas se responden con los datos reales
que ya ofrecen los demás módulos. Las órdenes que cambian algo NO se ejecutan
aquí: se devuelven como una propuesta (método, ruta y cuerpo de la API de
NEXUS) que ejecuta quien la pidió. Así cada acción pasa por los permisos, las
confirmaciones y el registro de siempre, y AI Brain no puede hacer nada que la
API no permita ya.
"""

from __future__ import annotations

import re
import unicodedata

from fastapi import APIRouter
from pydantic import BaseModel, Field

from nexus_agent.core.audit import AuditLog
from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleHealth, ModuleState, NexusModule

GRAPHICS_MODES = [
    ("max_fps", "MAX FPS", ("max fps", "maximo fps", "maximos fps", "mas fps", "rendimiento", "maximo rendimiento",
                           "maximum fps", "more fps", "performance", "max performance")),
    ("ultra", "ULTRA QUALITY", ("ultra", "maxima calidad", "mejor calidad", "calidad maxima",
                                "max quality", "maximum quality", "best quality", "highest quality")),
    ("balanced", "BALANCED", ("equilibrado", "equilibrio", "balanceado", "balanced", "balance")),
    ("auto", "AUTO AI", ("auto", "automatico", "optimiza", "optimizar", "automatic", "optimize", "optimise")),
]
DISPLAY_PROFILES = [
    ("hdr_gaming", "HDR Gaming", ("hdr",)),
    ("competitive", "Competitive", ("competitivo", "competitive")),
    ("high_refresh", "High Refresh", ("alta frecuencia", "mas hercios", "144", "120 hz", "refresco",
                                      "high refresh", "more hertz", "refresh rate")),
    ("quality_4k", "4K Quality", ("4k",)),
]
START_WORDS = ("enciende", "encender", "activa", "activar", "inicia", "iniciar", "prende", "arranca",
               "turn on", "switch on", "start", "enable")
STOP_WORDS = ("apaga", "apagar", "deten", "detener", "para", "parar", "desactiva", "desactivar", "corta",
              "turn off", "switch off", "stop", "disable")
LAUNCH_WORDS = ("abre", "abrir", "lanza", "lanzar", "juega", "jugar", "ejecuta", "inicia", "arranca", "pon",
                "open", "launch", "play", "run", "start")
IGNORED_NAME_WORDS = {"the", "game", "of", "and", "el", "la", "los", "las", "de", "del"}
EXAMPLES = [
    "¿Qué temperatura tiene la gráfica?",
    "¿Cómo está el PC?",
    "¿A cuántos FPS va el juego?",
    "Abre Townfall",
    "Pon Townfall en máximo FPS",
    "Restaura los gráficos de Townfall",
    "Enciende la transmisión",
    "¿Cuánta batería tiene el mando?",
]
# Las mismas, para quien usa NEXUS en inglés: el intérprete entiende los dos idiomas.
EXAMPLES_EN = [
    "What's the GPU temperature?",
    "How is the PC doing?",
    "What FPS is the game running at?",
    "Open Townfall",
    "Set Townfall to max FPS",
    "Restore Townfall's graphics",
    "Turn on streaming",
    "How much battery does the controller have?",
]


def normalize(text: str) -> str:
    """Minúsculas, sin acentos ni signos: «¿Cuánta RAM?» -> «cuanta ram»."""
    stripped = "".join(c for c in unicodedata.normalize("NFD", text.lower())
                       if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9ñ ]", " ", stripped)).strip()


def _has(text: str, *phrases: str) -> bool:
    return any(re.search(rf"(?<![a-z0-9ñ]){re.escape(p)}(?![a-z0-9ñ])", text) for p in phrases)


def match_game(text: str, games: list[dict]) -> dict | None:
    """El juego nombrado en la orden. None si no hay ninguno o hay empate."""
    scored = []
    for game in games:
        name = normalize(game["name"])
        words = [w for w in name.split() if len(w) >= 4 and w not in IGNORED_NAME_WORDS]
        if name and name in text:
            score = 100
        else:
            score = sum(1 for word in words if _has(text, word))
        if score:
            scored.append((score, game))
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


class Sources:
    """Datos reales de los demás módulos. Cada lectura es independiente: si un
    módulo falla, las demás consultas siguen funcionando."""

    def status(self) -> dict:
        from nexus_agent.modules.pc_control import metrics

        return metrics.status()

    def games(self) -> list[dict]:
        from nexus_agent.modules.game_center import MODULE

        return [{"id": g.id, "name": g.name} for g in MODULE.library.games()]

    def active(self) -> dict:
        from nexus_agent.modules.game_center import MODULE

        running = MODULE.library.running()
        return {"games": [
            {"id": g.id, "name": g.name, "last_sample": MODULE._last_sample(g.id)}
            for g in MODULE.library.games() if g.id in running]}

    def streaming(self) -> dict:
        from nexus_agent.modules.game_streaming import MODULE

        return MODULE.status()

    def gamepads(self) -> dict:
        from nexus_agent.modules.gamepad import MODULE

        return MODULE.status()


def _temp(value) -> str:
    return f"{value:.0f} °C" if isinstance(value, (int, float)) else "sin dato"


def _percent(value) -> str:
    return f"{value:.0f} %" if isinstance(value, (int, float)) else "sin dato"


def _gb(value) -> str:
    return f"{value / 1073741824:.1f} GB" if isinstance(value, (int, float)) else "sin dato"


class Brain:
    def __init__(self, sources=None) -> None:
        self.sources = sources or Sources()

    # ---- respuesta común
    @staticmethod
    def _answer(intent: str, reply: str, action: dict | None = None, data: dict | None = None,
                understood: bool = True) -> dict:
        return {"understood": understood, "intent": intent, "reply": reply,
                "action": action, "data": data}

    @staticmethod
    def _action(label: str, method: str, path: str, body: dict | None = None,
                confirm: bool = False) -> dict:
        return {"label": label, "method": method, "path": path, "body": body or {},
                "needs_confirmation": confirm}

    def _game_for(self, text: str) -> tuple[dict | None, str]:
        """Juego al que se refiere la orden: el nombrado o, si no, el único abierto."""
        games = self.sources.games()
        game = match_game(text, games)
        if game:
            return game, ""
        active = self.sources.active()["games"]
        if len(active) == 1:
            return active[0], ""
        names = ", ".join(g["name"] for g in games) or "ninguno detectado"
        return None, f"No sé a qué juego te refieres. Juegos que conozco: {names}."

    # ---- intérprete
    def interpret(self, raw: str) -> dict:
        text = normalize(raw)
        if not text:
            return self._answer("empty", "Escribe una orden o una pregunta.", understood=False)
        if _has(text, "ayuda", "que puedes hacer", "que sabes hacer", "ejemplos", "help", "what can you do", "examples"):
            return self._answer("help", "Puedo consultar el estado del PC y proponerte acciones. "
                                "Prueba con: " + " · ".join(EXAMPLES), data={"examples": EXAMPLES})

        streaming_named = _has(text, "transmision", "streaming", "stream")
        if streaming_named and _has(text, *START_WORDS):
            return self._answer("streaming.start", "Puedo encender la transmisión al iPhone.",
                                self._action("Encender la transmisión", "POST", "/game_streaming/start",
                                             confirm=True))
        if streaming_named and _has(text, *STOP_WORDS):
            return self._answer("streaming.stop", "Puedo apagar la transmisión.",
                                self._action("Apagar la transmisión", "POST", "/game_streaming/stop"))
        if streaming_named:
            return self._streaming()

        if _has(text, "apaga", "apagar", "reinicia", "reiniciar", "suspende",
                "shut down", "shutdown", "turn off", "power off", "restart", "reboot", "sleep") and _has(
                text, "pc", "ordenador", "equipo", "computadora", "computador", "computer", "machine"):
            return self._answer("power", "Apagar o reiniciar el PC no lo hago por orden de texto: "
                                "exige doble confirmación. Hazlo en PC Control › Energía.")

        if _has(text, "restaura", "restaurar", "deshaz", "deshacer", "revierte", "restore", "undo", "revert", "reset") and _has(
                text, "grafico", "graficos", "ajustes", "configuracion", "perfil",
                "graphics", "settings", "config", "configuration", "profile"):
            game, problem = self._game_for(text)
            if not game:
                return self._answer("graphics.restore", problem, understood=False)
            return self._answer(
                "graphics.restore", f"Puedo devolver los gráficos de {game['name']} a como estaban.",
                self._action(f"Restaurar gráficos de {game['name']}", "POST",
                             f"/smart_graphics/games/{game['id']}/restore", confirm=True))

        display_named = _has(text, "pantalla", "tele", "tv", "television", "monitor", "display", "screen")
        for profile_id, title, words in DISPLAY_PROFILES:
            if display_named and _has(text, *words):
                return self._answer(
                    "display.profile", f"Puedo aplicar el perfil de pantalla {title}. "
                    "Tendrás 15 segundos para conservarlo o se deshace solo.",
                    self._action(f"Aplicar perfil {title}", "POST",
                                 f"/smart_display/profiles/{profile_id}/apply",
                                 {"confirm": True}, confirm=True))

        for mode, title, words in GRAPHICS_MODES:
            if _has(text, *words) and (_has(text, "pon", "poner", "aplica", "aplicar", "cambia", "modo",
                                            "optimiza", "optimizar", "configura", "graficos",
                                            "set", "put", "apply", "change", "switch", "mode", "optimize",
                                            "optimise", "configure", "graphics")):
                game, problem = self._game_for(text)
                if not game:
                    return self._answer("graphics.apply", problem, understood=False)
                return self._answer(
                    "graphics.apply",
                    f"Puedo poner {game['name']} en modo {title}. Se guarda copia de su "
                    "configuración y se puede restaurar.",
                    self._action(f"Aplicar {title} a {game['name']}", "POST",
                                 f"/smart_graphics/games/{game['id']}/apply",
                                 {"mode": mode, "confirm": True}, confirm=True))

        if _has(text, *LAUNCH_WORDS):
            game = match_game(text, self.sources.games())
            if game:
                return self._answer("game.launch", f"Puedo abrir {game['name']} en el PC.",
                                    self._action(f"Abrir {game['name']}", "POST",
                                                 f"/game_center/games/{game['id']}/launch"))

        return self._query(text)

    # ---- consultas (datos reales; lo que no se puede medir se dice)
    def _streaming(self) -> dict:
        status = self.sources.streaming()
        if not status.get("installed"):
            reply = "Esta instalación de NEXUS no incluye la transmisión."
        elif not status.get("running"):
            reply = "La transmisión está apagada."
        elif status.get("starting"):
            reply = "La transmisión está arrancando."
        else:
            clients = len(status.get("clients", []))
            reply = f"La transmisión está activa, con {clients} dispositivo(s) emparejado(s)."
        return self._answer("streaming.status", reply, data={"running": status.get("running")})

    def _query(self, text: str) -> dict:
        if _has(text, "mando", "mandos", "control", "controles", "bateria", "pila",
                "controller", "controllers", "gamepad", "battery"):
            pads = self.sources.gamepads().get("controllers", [])
            if not pads:
                return self._answer("gamepad", "No hay ningún mando encendido ahora mismo.")
            parts = []
            for pad in pads:
                name = pad.get("model") or ("Mando Xbox" if pad.get("family") == "xbox" else "Mando")
                battery = pad.get("battery_percent")
                parts.append(f"{name}: {_percent(battery) if battery is not None else 'batería sin dato'}")
            return self._answer("gamepad", "Mandos conectados: " + "; ".join(parts) + ".")

        if _has(text, "fps", "fotogramas", "frames", "framerate", "frame rate") or _has(
                text, "que juego", "juego abierto", "which game", "what game", "game running", "game open"):
            games = self.sources.active()["games"]
            if not games:
                return self._answer("game.active", "No hay ningún juego abierto ahora mismo.")
            parts = []
            for game in games:
                fps = (game.get("last_sample") or {}).get("fps")
                parts.append(f"{game['name']}: " + (f"{fps:.0f} FPS" if isinstance(fps, (int, float))
                                                     else "FPS sin medir todavía"))
            return self._answer("game.active", "Juego abierto: " + "; ".join(parts) + ".")

        status = self.sources.status()
        cpu = status.get("cpu", {})
        gpu = (status.get("gpu", {}).get("gpus") or [{}])[0]
        memory = status.get("memory", {})
        about_gpu = _has(text, "grafica", "gpu", "tarjeta", "rtx", "vram", "graphics card", "video card")
        about_cpu = _has(text, "cpu", "procesador", "ryzen", "processor")
        if _has(text, "ventilador", "ventiladores", "refrigeracion", "rpm", "fan", "fans", "cooling"):
            fans = status.get("cooling", {}).get("fans") or []
            if not fans:
                return self._answer("cooling", "No tengo datos de ventiladores: "
                                    + (status.get("cooling", {}).get("note") or "sin sensor disponible") + ".")
            return self._answer("cooling", "Ventiladores: " + "; ".join(
                f"{fan['name']} {fan['rpm']:.0f} rpm" for fan in fans[:6]) + ".")
        if _has(text, "vram"):
            return self._answer("gpu.vram", f"VRAM en uso: {_gb(gpu.get('vram_used_bytes'))} de "
                                f"{_gb(gpu.get('vram_total_bytes'))}.")
        if _has(text, "ram", "memoria", "memory"):
            return self._answer("memory", f"RAM en uso: {_gb(memory.get('used_bytes'))} de "
                                f"{_gb(memory.get('total_bytes'))} ({_percent(memory.get('usage_percent'))}).")
        if _has(text, "temperatura", "temperaturas", "caliente", "grados", "calor",
                "temperature", "temperatures", "temp", "temps", "hot", "degrees", "heat"):
            if about_gpu and not about_cpu:
                return self._answer("temperature", f"La gráfica está a {_temp(gpu.get('temperature_c'))}.")
            if about_cpu and not about_gpu:
                note = cpu.get("temperature_note")
                return self._answer("temperature", f"El procesador está a {_temp(cpu.get('temperature_c'))}."
                                    + (f" ({note})" if note else ""))
            return self._answer("temperature", f"Procesador: {_temp(cpu.get('temperature_c'))}. "
                                f"Gráfica: {_temp(gpu.get('temperature_c'))}.")
        if _has(text, "uso", "carga", "consumo", "vatios", "usage", "load", "watts", "power") and (about_gpu or about_cpu):
            if about_gpu:
                return self._answer("usage", f"La gráfica está al {_percent(gpu.get('usage_percent'))}"
                                    f" y consume {gpu.get('power_watts', 'sin dato')} W.")
            return self._answer("usage", f"El procesador está al {_percent(cpu.get('usage_percent'))}.")
        if _has(text, "estado", "resumen", "como esta", "como va", "pc", "ordenador", "equipo",
                "status", "summary", "how is", "how s", "computer", "machine"):
            return self._answer("summary", (
                f"Procesador al {_percent(cpu.get('usage_percent'))}, {_temp(cpu.get('temperature_c'))}. "
                f"Gráfica al {_percent(gpu.get('usage_percent'))}, {_temp(gpu.get('temperature_c'))}. "
                f"RAM al {_percent(memory.get('usage_percent'))}."))
        return self._answer("unknown", "No he entendido la orden. Escribe «ayuda» para ver ejemplos.",
                            understood=False)


class CommandRequest(BaseModel):
    text: str = Field(min_length=1, max_length=300)


class AIBrainModule(NexusModule):
    id = "ai_brain"
    name = "NEXUS AI Brain"
    stage = 8
    description = "Órdenes y consultas en español o en inglés, entendidas en local y sin Internet."

    def __init__(self, brain: Brain | None = None, settings: Settings | None = None) -> None:
        self.brain = brain or Brain()
        self._settings = settings

    @property
    def audit(self) -> AuditLog:
        if self._settings is None:
            self._settings = Settings.from_env()
        return AuditLog(self._settings.audit_log_path)

    def probe(self) -> ModuleHealth:
        return ModuleHealth(ModuleState.READY, "Intérprete local de órdenes (sin Internet)")

    def router(self) -> APIRouter:
        router = APIRouter()

        @router.get("/examples")
        def examples() -> dict:
            return {"examples": EXAMPLES, "engine": "local", "uses_internet": False}

        @router.post("/command")
        def command(request: CommandRequest) -> dict:
            try:
                result = self.brain.interpret(request.text)
            except Exception as exc:  # un módulo que falla no debe tumbar el asistente
                result = Brain._answer("error", f"No pude consultar ese dato: {exc}", understood=False)
            self.audit.record("ai_brain", "command", "ok" if result["understood"] else "no entendida",
                              text=request.text, intent=result["intent"],
                              proposes=(result["action"] or {}).get("path"))
            return result

        return router


MODULE = AIBrainModule()
