"""«Salir completamente de NEXUS» (cierre ordenado del agente) e «Iniciar NEXUS con Windows».

Pruebas en entornos controlados: carpetas temporales, juegos de prueba y un servidor uvicorn real en este mismo
proceso. Ninguna toca juegos reales, servicios de Windows ni procesos ajenos."""

import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient

from nexus_agent.api.app import create_app
from nexus_agent.core import lifecycle
from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules.game_config import ConfigError, GameConfigModule
from nexus_agent.modules.security_core.policy import required_scope

from test_game_config_phase2 import INI, world


@pytest.fixture
def life(tmp_path, monkeypatch):
    """Un ciclo de vida propio de la prueba (el del proceso real no se toca)."""
    lc = lifecycle.Lifecycle(tmp_path / "datos")
    monkeypatch.setattr(lifecycle, "LIFECYCLE", lc)
    return lc


class FakeServer:
    should_exit = False


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------- cierre ordenado

def test_shutdown_waits_for_a_write_and_can_be_cancelled_while_waiting(life):
    server = life.server = FakeServer()
    busy = {"op": "Restaurando la configuración"}
    life.busy = lambda: busy["op"]
    status = life.request_stop()
    assert status["stopping"] and status["busy"] == "Restaurando la configuración" and life.blocked()
    time.sleep(0.5)
    assert not server.should_exit                                       # no se corta la restauración
    assert not life.cancel_stop()["stopping"] and life.blocked() is None   # cancelar: sigue funcionando
    life.request_stop()
    busy["op"] = None                                                   # terminó la restauración
    for _ in range(50):
        if server.should_exit:
            break
        time.sleep(0.1)
    assert server.should_exit
    assert life.cancel_stop()["stopping"]                              # el servidor ya se para: no se cancela
    assert [e["action"] for e in life.history()][-3:] == ["stop.cancelled", "stop.requested", "stop.ready"]


def test_no_new_change_starts_while_closing_and_nothing_is_restored(tmp_path, life):
    service, ini, *_ = world(tmp_path)
    ini.write_text(INI.replace("sg.ShadowQuality=3", "sg.ShadowQuality=1"))     # lo que dejó una optimización
    applied = ini.read_text()
    life.request_stop()
    with pytest.raises(ConfigError, match="cerrando"):
        service.auto_game("steam-9")
    with pytest.raises(ConfigError, match="cerrando"):
        service.optimize_apply("steam-9", "max_fps")
    assert service.on_game_closed("steam-9") is None                   # AUTO AI tras una partida: no empieza
    assert ini.read_text() == applied                                   # salir no restaura los juegos


def test_the_real_server_finishes_the_write_before_stopping(tmp_path, monkeypatch):
    """Servidor uvicorn real: se pide salir en mitad de una escritura (alargada a propósito) y el servidor no se
    para hasta que la escritura termina; el archivo del juego queda completo."""
    import uvicorn
    lc = lifecycle.Lifecycle(tmp_path / "datos")
    monkeypatch.setattr(lifecycle, "LIFECYCLE", lc)
    from test_engine_ini import CVARS, teach
    from nexus_agent.modules.game_config import engine_ini
    service, ini, *_ = world(tmp_path / "w")
    teach(service)                                                      # una receta de Engine.ini que escribir
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    lc.busy = service.current_operation
    original = service.optimize_plan
    writing = threading.Event()

    def slow_plan(*args, **kwargs):
        if not writing.is_set():
            writing.set()
            time.sleep(1.5)                                             # una operación «larga» en curso
        return original(*args, **kwargs)
    service.optimize_plan = slow_plan
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(registry), host="127.0.0.1", port=port, log_level="error",
                                           timeout_graceful_shutdown=10))
    lc.server = server
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    import httpx
    base = f"http://127.0.0.1:{port}/api/v1"
    for _ in range(100):
        try:
            httpx.get(base + "/health", timeout=1)
            break
        except httpx.HTTPError:
            time.sleep(0.05)
    results = {}
    apply = threading.Thread(target=lambda: results.update(r=httpx.post(
        base + "/game_config/games/steam-9/optimize", json={"mode": "max_fps", "confirm": True}, timeout=30)))
    apply.start()
    assert writing.wait(10)
    state = httpx.post(base + "/agent/shutdown", json={"confirm": True}, timeout=5).json()
    assert state["stopping"] and state["busy"] == "Aplicando la optimización"
    time.sleep(0.5)
    assert thread.is_alive() and not server.should_exit                # sigue: está escribiendo
    apply.join(20)
    thread.join(20)
    assert not thread.is_alive()                                        # ahora sí se ha parado
    assert results["r"].status_code == 200                              # la operación terminó entera
    assert engine_ini.has(ini.parent / "Engine.ini", CVARS)            # y su escritura quedó completa
    assert [e["action"] for e in lc.history()][-2:] == ["stop.requested", "stop.ready"]


def test_the_busy_label_says_what_nexus_is_changing(tmp_path, life):
    service, *_ = world(tmp_path)
    seen = []
    original = service.optimize_plan

    def spy(*args, **kwargs):
        seen.append(service.current_operation())
        return original(*args, **kwargs)
    service.optimize_plan = spy
    service.optimize_apply("steam-9", "max_fps")
    assert "Aplicando la optimización" in seen and service.current_operation() is None


# ---------------------------------------------------------------- inicio con Windows

def test_autostart_is_on_by_default_persists_and_stops_the_logon_start(tmp_path, monkeypatch):
    lc = lifecycle.Lifecycle(tmp_path)
    assert lc.autostart()
    lc.set_autostart(False)
    assert not lifecycle.Lifecycle(tmp_path).autostart()             # sigue apagado tras reiniciar
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path))
    from nexus_agent import __main__ as agent_main
    assert agent_main._serve(False, at_logon=True) == 0               # al iniciar sesión: sale sin arrancar
    assert lifecycle.Lifecycle(tmp_path).history()[-1]["action"] == "start.skipped"
    lc.set_autostart(True)
    assert lifecycle.Lifecycle(tmp_path).autostart()


def test_the_logon_tasks_pass_the_flag_and_nothing_else_starts_nexus():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[1] / "packaging" / "postinstall.ps1").read_text(encoding="utf-8")
    assert '"serve --no-phone --at-logon"' in script and '"serve --remote --at-logon"' in script
    assert '-Argument "--hidden --at-logon"' in script
    assert "CurrentVersion\\Run" not in script and "Startup" not in script      # ninguna otra vía de inicio


# ---------------------------------------------------------------- API

def test_lifecycle_api_needs_confirmation_and_is_only_for_this_pc(tmp_path, life):
    registry = ModuleRegistry()
    service, *_ = world(tmp_path / "w")
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    assert client.get("/api/v1/agent/state").json()["state"] == "running"
    assert client.post("/api/v1/agent/autostart", json={"enabled": False}).json()["autostart"] is False
    assert client.post("/api/v1/agent/shutdown", json={}).status_code == 400
    assert client.post("/api/v1/agent/shutdown", json={"confirm": True}).json()["stopping"]
    assert client.post("/api/v1/agent/shutdown/cancel").json()["stopping"] is False
    assert client.post("/api/v1/agent/pause", json={"confirm": True}).status_code in (404, 405)   # no existe
    for path in ("/api/v1/agent/shutdown", "/api/v1/agent/shutdown/cancel", "/api/v1/agent/autostart"):
        assert required_scope("POST", path) == "admin"                 # un teléfono sin «admin» no puede


# ---------------------------------------------------------------- la ventana (puente) y el menú del icono

def test_own_processes_are_only_the_one_listening_on_nexus_port(tmp_path):
    import os
    from nexus_desktop.bridge import AgentBridge
    with socket.socket() as listener:                                     # un «agente» de prueba: este proceso
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        assert AgentBridge(Settings(port=port, data_dir=tmp_path)).own_agent_pids() == [os.getpid()]
    assert AgentBridge(Settings(port=free_port(), data_dir=tmp_path)).own_agent_pids() == []   # nada ajeno


class ScriptedBridge:
    """El puente con el agente simulado: qué procesos hay y qué contesta, paso a paso."""

    def __init__(self, steps):
        from nexus_desktop.bridge import AgentBridge
        self.real = AgentBridge.__new__(AgentBridge)
        self.steps = list(steps)
        self.calls = []
        self.real.own_agent_pids = lambda: [42] if self.steps and self.steps[0] != "gone" else []
        self.real.request = self.request
        self.real.t = lambda text, *values: text.replace("{}", str(values[0])) if values else text
        self.real.close_connections = lambda: self.calls.append("closed")
        self.real._quick_state = self.quick_state

    def quick_state(self, timeout=2.0):
        self.calls.append("/agent/state")
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        return {"busy": step if step not in ("quiet", "gone") else None}

    def request(self, method, path, body=None):
        self.calls.append(path)
        if path == "/agent/state":
            step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
            return {"ok": True, "data": {"busy": step if step not in ("quiet", "gone") else None}}
        return {"ok": True, "data": {}}


def test_exit_waits_for_the_operation_tells_the_user_and_confirms_the_agent_is_gone():
    sb = ScriptedBridge(["AUTO AI está aplicando cambios", "AUTO AI está aplicando cambios", "quiet", "gone"])
    told = []
    result = sb.real.exit_everything(notify=lambda title, text: told.append(text), sleep=lambda s: None)
    assert result == {"ok": True} and "/agent/shutdown" in sb.calls and sb.calls[-1] == "closed"
    assert told == ["AUTO AI está aplicando cambios. Se cerrará en cuanto acabe, sin dejar nada a medias."]


def test_exit_gives_up_safely_when_an_operation_does_not_finish(monkeypatch):
    sb = ScriptedBridge(["Restaurando la configuración"])
    clock = iter(range(0, 10_000, 10))
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))
    result = sb.real.exit_everything(sleep=lambda s: None)
    assert not result["ok"] and "sigue funcionando" in result["error"].lower()
    assert "/agent/shutdown/cancel" in sb.calls                           # NEXUS sigue como estaba


def test_exit_with_no_agent_running_is_immediate(tmp_path):
    from nexus_desktop.bridge import AgentBridge
    assert AgentBridge(Settings(port=free_port(), data_dir=tmp_path)).exit_everything() == {"ok": True}


def test_autostart_from_the_window_is_saved_even_with_the_agent_stopped(tmp_path):
    from nexus_desktop.bridge import AgentBridge
    bridge = AgentBridge(Settings(port=free_port(), data_dir=tmp_path))
    assert bridge.autostart() is True
    assert bridge.set_autostart(False) is False and lifecycle.Lifecycle(tmp_path).autostart() is False
    assert bridge.set_autostart(True) is True


def test_the_tray_menu_separates_closing_the_window_from_exiting():
    from nexus_desktop import tray
    calls = []
    on = {"autostart": True}
    t = tray.Tray("x.ico", "NEXUS", lambda: calls.append("open"), lambda: calls.append("exit"),
                  on_close=lambda: calls.append("close"), autostart=lambda: on["autostart"],
                  set_autostart=lambda v: on.update(autostart=v))
    t._on_command(None, None, tray.MENU_CLOSE, 0)
    t._on_command(None, None, tray.MENU_QUIT, 0)
    t._on_command(None, None, tray.MENU_AUTOSTART, 0)
    assert calls == ["close", "exit"] and on["autostart"] is False


def test_the_window_package_includes_every_module_the_window_imports():
    """Visto en la Dev 0.42.0 instalada: el paquete de la ventana excluía psutil y «Salir» fallaba en silencio."""
    import ast
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    spec = (root / "packaging" / "nexus-desktop.spec").read_text(encoding="utf-8")
    excluded = set(re.findall(r'"([A-Za-z_][\w.]*)"', spec.split("excluded = [", 1)[1].split("]", 1)[0]))
    used = set()
    for path in (root / "nexus_desktop").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                used |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                used.add(node.module.split(".")[0])
    assert not used & excluded, f"la ventana usa módulos que su paquete excluye: {used & excluded}"


def test_the_quick_state_check_never_waits_long_for_a_closing_agent(tmp_path):
    """Visto en la Dev instalada: la salida tardaba casi un minuto preguntando con la conexión normal (20 s)."""
    from nexus_desktop.bridge import AgentBridge
    with socket.socket() as mute:                    # acepta conexiones pero no contesta nunca (agente cerrándose)
        mute.bind(("127.0.0.1", 0))
        mute.listen()
        bridge = AgentBridge(Settings(port=mute.getsockname()[1], data_dir=tmp_path))
        start = time.monotonic()
        assert bridge._quick_state(timeout=0.5) is None
        assert time.monotonic() - start < 3
