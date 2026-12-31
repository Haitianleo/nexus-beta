"""GAME CENTER y SMART GRAPHICS sobre una biblioteca de Steam/Epic recreada en
una carpeta temporal: las pruebas nunca tocan la configuración real de un juego."""

import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from nexus_agent.api.app import create_app
from nexus_agent.core.audit import AuditLog
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules.game_center import GameCenterModule
from nexus_agent.modules.game_center.library import (
    EpicScanner, GameLibrary, SteamScanner, parse_vdf,
)
from nexus_agent.modules.game_center.recorder import PerformanceRecorder
from nexus_agent.modules.smart_graphics import SmartGraphicsModule
from nexus_agent.modules.smart_graphics.planner import SG_GROUPS, build_plan, texture_cap
from nexus_agent.modules.smart_graphics.service import GraphicsError, GraphicsService
from nexus_agent.modules.smart_graphics.ue_config import UEConfig

# Mismo formato que escribe Unreal: CRLF, claves repetidas y sección propia del juego.
INI = "\r\n".join([
    ";METADATA=(Diff=true, UseCommands=true)",
    "[ScalabilityGroups]",
    "sg.ResolutionQuality=100",
    "sg.ViewDistanceQuality=3",
    "sg.ShadowQuality=3",
    "sg.TextureQuality=3",
    "",
    "[/Script/ProjectX.XSettingsLocal]",
    "bUseVSync=False",
    "ResolutionSizeX=1920",
    "ResolutionSizeY=1080",
    "LastUserConfirmedResolutionSizeX=1920",
    "LastUserConfirmedResolutionSizeY=1080",
    "FrameRateLimit=60.000000",
    "LastGPUBenchmarkSteps=1259.462280",
    "LastGPUBenchmarkSteps=858.082214",
    "",
    "[Otra]",
    "Clave=Valor",
    "",
])
TV = {"name": "TCL Beyond TV", "width": 3840, "height": 2160, "refresh_hz": 144}


def make_ue_game(steam, appdata, app_id, name, folder, project, anticheat=False):
    (steam / "steamapps" / f"appmanifest_{app_id}.acf").write_text(
        f'"AppState"\n{{\n\t"appid"\t\t"{app_id}"\n\t"name"\t\t"{name}"\n'
        f'\t"installdir"\t\t"{folder}"\n}}\n', encoding="utf-8")
    install = steam / "steamapps" / "common" / folder
    (install / "Engine").mkdir(parents=True)
    (install / project / "Binaries" / "Win64").mkdir(parents=True)
    if anticheat:
        (install / "EasyAntiCheat").mkdir()
    config = appdata / project / "Saved" / "Config" / "Windows" / "GameUserSettings.ini"
    config.parent.mkdir(parents=True)
    config.write_bytes(INI.encode("utf-8"))
    return install, config


@pytest.fixture
def world(tmp_path):
    steam, appdata = tmp_path / "Steam", tmp_path / "AppData"
    (steam / "steamapps" / "common").mkdir(parents=True)
    path = str(steam).replace("\\", "\\\\")
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        f'"libraryfolders"\n{{\n\t"0"\n\t{{\n\t\t"path"\t\t"{path}"\n'
        '\t\t"apps"\n\t\t{\n\t\t\t"100"\t\t"1"\n\t\t}\n\t}\n}\n', encoding="utf-8")
    install, config = make_ue_game(steam, appdata, "100", "Juego X", "GameX", "ProjectX")
    make_ue_game(steam, appdata, "200", "Juego EAC", "GameEAC", "ProjectEAC", anticheat=True)
    # no es un juego / carpeta inexistente / juego sin configuración externa
    make_ue_game(steam, appdata, "228980", "Steamworks Common Redistributables", "Shared", "S")
    (steam / "steamapps" / "appmanifest_300.acf").write_text(
        '"AppState"\n{\n"appid" "300"\n"name" "Desinstalado"\n"installdir" "Nope"\n}\n')
    (steam / "steamapps" / "appmanifest_400.acf").write_text(
        '"AppState"\n{\n"appid" "400"\n"name" "Otro motor"\n"installdir" "Other"\n}\n')
    (steam / "steamapps" / "common" / "Other").mkdir()
    cover = steam / "appcache" / "librarycache" / "100" / "abc" / "library_600x900.jpg"
    cover.parent.mkdir(parents=True)
    cover.write_bytes(b"\xff\xd8jpg")

    epic = tmp_path / "Epic"
    epic.mkdir()
    (tmp_path / "EpicGame").mkdir()
    (epic / "a.item").write_text(json.dumps({
        "DisplayName": "Juego Epic", "AppName": "abc123", "bIsApplication": True,
        "AppCategories": ["public", "games", "applications"],
        "InstallLocation": str(tmp_path / "EpicGame")}))
    (epic / "b.item").write_text(json.dumps({
        "DisplayName": "Fab UE Plugin", "AppName": "Fab", "bIsApplication": False,
        "AppCategories": ["plugins"], "InstallLocation": str(tmp_path / "EpicGame")}))

    procs, opened = [], []
    library = GameLibrary([SteamScanner(steam), EpicScanner(epic)],
                          process_lister=lambda: procs, opener=opened.append)
    audit = AuditLog(tmp_path / "audit.jsonl")
    history = {}
    graphics = GraphicsService(
        library, tmp_path / "data", audit, display_provider=lambda: TV,
        vram_provider=lambda: 10.0, history_provider=history.get, local_appdata=appdata)

    class World:
        pass

    w = World()
    w.library, w.graphics, w.audit, w.config, w.install = library, graphics, audit, config, install
    w.procs, w.opened, w.history, w.tmp = procs, opened, history, tmp_path
    return w


# ------------------------------------------------------------- GAME CENTER


def test_vdf_parser_handles_nesting_and_escaped_paths():
    data = parse_vdf('"a"\n{\n\t"path"\t"C:\\\\Juegos\\\\Steam"\n\t"b"\n\t{\n\t\t"1" "x"\n\t}\n}')
    assert data == {"a": {"path": "C:\\Juegos\\Steam", "b": {"1": "x"}}}


def test_library_lists_only_real_installed_games(world):
    games = {g.id: g for g in world.library.games()}
    assert set(games) == {"steam-100", "steam-200", "steam-400", "epic-abc123"}
    assert games["steam-100"].name == "Juego X"
    assert games["steam-100"].launch_uri == "steam://rungameid/100"
    assert games["steam-200"].anticheat() == "Easy Anti-Cheat"
    assert games["steam-100"].anticheat() is None
    assert world.library.cover(games["steam-100"]).name == "library_600x900.jpg"
    assert world.library.cover(games["epic-abc123"]) is None


def test_running_detection_uses_executable_path(world):
    assert world.library.running() == {}
    exe = world.install / "ProjectX" / "Binaries" / "Win64" / "X-Shipping.exe"
    world.procs += [
        {"pid": 1, "name": "X-Shipping.exe", "exe": str(exe), "memory_bytes": 900},
        {"pid": 2, "name": "crash.exe", "exe": str(world.install / "crash.exe"), "memory_bytes": 5},
        {"pid": 3, "name": "notepad.exe", "exe": r"C:\Windows\notepad.exe", "memory_bytes": 1},
        # carpeta con el mismo prefijo: no es el juego
        {"pid": 4, "name": "y.exe", "exe": str(world.install) + "2\\y.exe", "memory_bytes": 1},
    ]
    running = world.library.running()
    assert list(running) == ["steam-100"]
    assert [p["pid"] for p in running["steam-100"]] == [1, 2]


def test_recorder_samples_only_while_a_game_runs_and_never_invents_fps(world):
    sample = {"gpu_usage_percent": 80, "vram_used_bytes": 6 * 2**30,
              "vram_total_bytes": 10 * 2**30, "gpu_temperature_c": 70,
              "gpu_power_watts": 250.0, "cpu_usage_percent": 30.0, "ram_usage_percent": 50.0}
    rec = PerformanceRecorder(world.library, world.tmp / "history", sampler=lambda: dict(sample))
    assert rec.sample_once() == [] and rec.summary("steam-100")["samples"] == 0
    world.procs.append({"pid": 1, "name": "x.exe", "exe": str(world.install / "x.exe"),
                        "memory_bytes": 4 * 2**30})
    rec.sample_once()
    sample["gpu_usage_percent"] = 100
    rec.sample_once()
    summary = rec.summary("steam-100")
    assert summary["samples"] == 2 and summary["gpu_usage_percent"] == {"avg": 90.0, "max": 100}
    assert summary["fps"] is None and "PresentMon" in summary["fps_note"]
    assert all(row["fps"] is None for row in rec.history("steam-100"))


class FakePresentMon:
    """Sustituye al proceso PresentMon: emite las líneas dadas por stdout/stderr."""

    def __init__(self, stdout="", stderr="", code=None, encoding="utf-16"):
        import io

        # PresentMon real escribe UTF-16 LE con BOM
        self.stdout = io.BytesIO(stdout.encode(encoding) if stdout else b"")
        self.stderr = io.BytesIO(stderr.encode(encoding) if stderr else b"")
        self.code, self.terminated = code, False

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        if self.code is None:
            raise subprocess.TimeoutExpired("presentmon", timeout)

    def terminate(self):
        self.terminated = True
        self.code = 1


def _meter(tmp_path, fake):
    import time

    from nexus_agent.modules.game_center.fps import FpsMeter

    (tmp_path / "PresentMon-2.6.0-x64.exe").write_bytes(b"")
    calls = []
    meter = FpsMeter(tmp_path, popen=lambda cmd, **kw: (calls.append(cmd), fake)[1],
                     runner=calls.append)
    assert meter.measure(77) is None  # la primera llamada solo inicia la captura
    time.sleep(0.2)  # deja leer a los hilos lectores
    return meter, calls


def test_fps_stats_come_from_frame_times():
    from nexus_agent.modules.game_center.fps import frame_stats

    assert frame_stats([]) is None
    stats = frame_stats([10.0] * 99 + [50.0])  # 99 fotogramas a 100 FPS y un tirón
    assert stats == {"frames": 100, "fps": 96.2, "fps_1pct_low": 20.0, "max_frame_ms": 50.0,
                     "hist": {"10.0": 99, "50.0": 1}}


def test_fps_meter_parses_presentmon_csv(tmp_path):
    csv = ("Application,ProcessID,SwapChainAddress,Runtime,SyncInterval,PresentFlags,"
           "Dropped,TimeInSeconds,msInPresentAPI,msBetweenPresents,AllowsTearing,PresentMode,"
           "msUntilRenderComplete,msUntilDisplayed,msBetweenDisplayChange,msFlipDelay,"
           "msUntilRenderStart,msGPUActive,msSinceInput\r\n"
           + "".join(f"x.exe,77,0x1,DXGI,1,0,0,{i}.5,0.6,8.0,0,Hardware Composed: "
                     "Independent Flip,0.9,16.0,8.0,0.0,-30.4,0.7,0.0\r\n" for i in range(50)))
    meter, calls = _meter(tmp_path, FakePresentMon(csv))
    utf8, _ = _meter(tmp_path, FakePresentMon(csv, encoding="utf-8"))
    assert utf8.measure(77)["frames"] == 50
    # una sola captura para todos los procesos, con nombre de sesión fijo
    assert "--process_id" not in calls[0] and "--output_stdout" in calls[0]
    assert calls[0][calls[0].index("--session_name") + 1] == "NexusFPS"
    assert "--stop_existing_session" in calls[0]
    assert meter.measure(88) is None  # otro proceso: sin fotogramas suyos
    assert meter.measure(77) == {"frames": 50, "fps": 125.0, "fps_1pct_low": 125.0, "max_frame_ms": 8.0,
                                    "hist": {"8.0": 50}}
    assert meter.measure(77) is None  # sin fotogramas nuevos no hay dato
    assert meter.status()["available"]


def test_fps_meter_splits_frames_by_process_and_stops_the_trace_cleanly(tmp_path):
    header = "Application,ProcessID,SwapChainAddress,msBetweenPresents\r\n"
    rows = "".join(f"game.exe,77,0x1,10.0\r\nchrome.exe,500,0x2,33.3\r\n" for _ in range(30))
    fake = FakePresentMon(header + rows)
    meter, calls = _meter(tmp_path, fake)
    meter.stop_all_except({77})  # lo acumulado de otros procesos se descarta
    assert meter.measure(500) is None
    assert meter.measure(77)["fps"] == 100.0

    meter.stop_all_except(set())  # sin juegos: se detiene la captura
    assert meter._session is None
    # primero el cierre ordenado de la sesión ETW; matar el proceso es el último recurso
    assert calls[1][1:] == ["--terminate_existing_session", "--session_name", "NexusFPS"]
    assert fake.terminated and calls[2] == ["logman", "stop", "NexusFPS", "-ets"]
    assert len([c for c in calls if "--output_stdout" in c]) == 1


def test_fps_meter_reports_a_capture_that_died_instead_of_silent_nulls(tmp_path):
    header = "Application,ProcessID,SwapChainAddress,msBetweenPresents\r\n"
    dead = FakePresentMon(header, stderr="error: something broke\r\n", code=0)
    meter, _ = _meter(tmp_path, dead)
    assert meter.measure(77) is None
    status = meter.status()
    assert not status["available"] and "dejó de capturar" in status["reason"]


def test_fps_meter_explains_missing_permission_instead_of_inventing(tmp_path):
    from nexus_agent.modules.game_center.fps import FpsMeter

    denied = FakePresentMon(stderr="error: failed to start trace session: access denied.\n", code=1)
    meter, _ = _meter(tmp_path, denied)
    assert meter.measure(77) is None
    status = meter.status()
    assert not status["available"] and "Performance Log Users" in status["reason"]

    unknown, _ = _meter(tmp_path, FakePresentMon("Columna1,Columna2\n1,2\n"))
    assert unknown.measure(77) is None and "no reconocido" in unknown.status()["reason"]
    assert FpsMeter(tmp_path / "vacio").status()["reason"].startswith("PresentMon no está instalado")


def test_recorder_stores_measured_fps(world):
    class Meter:
        def measure(self, pid):
            return {"frames": 600, "fps": 118.4, "fps_1pct_low": 92.0}

        def stop_all_except(self, pids):
            self.kept = pids

        def status(self):
            return {"reason": ""}

    meter = Meter()
    rec = PerformanceRecorder(world.library, world.tmp / "h2", sampler=dict, fps_meter=meter)
    world.procs.append({"pid": 5, "name": "x.exe", "exe": str(world.install / "x.exe"),
                        "memory_bytes": 1})
    rec.sample_once()
    assert meter.kept == {5}
    summary = rec.summary("steam-100")
    assert summary["fps"] == {"avg": 118.4, "min": 118.4, "max": 118.4, "samples": 1}
    assert summary["fps_1pct_low"] == 92.0 and summary["fps_note"] == ""


def test_recorder_measures_every_game_process_and_keeps_the_one_presenting(world):
    class Meter:
        def __init__(self):
            self.asked = []

        def measure(self, pid):
            self.asked.append(pid)
            # el proceso mayor (lanzador) no dibuja; el ejecutable real sí
            return {"frames": 300, "fps": 60.0, "fps_1pct_low": 48.0} if pid == 22 else None

        def stop_all_except(self, pids):
            self.kept = pids

        def status(self):
            return {"reason": ""}

    meter = Meter()
    rec = PerformanceRecorder(world.library, world.tmp / "h3", sampler=dict, fps_meter=meter)
    world.procs += [
        {"pid": 11, "name": "launcher.exe", "exe": str(world.install / "launcher.exe"),
         "memory_bytes": 900},
        {"pid": 22, "name": "X-Shipping.exe", "exe": str(world.install / "x.exe"),
         "memory_bytes": 500},
    ]
    row = rec.sample_once()[0]
    assert meter.asked == [11, 22] and meter.kept == {11, 22}
    assert row["fps"] == 60.0 and row["fps_1pct_low"] == 48.0


# ------------------------------------------------------------- archivo .ini


def test_ue_config_round_trip_is_byte_identical_and_edits_are_minimal():
    raw = INI.encode("utf-8")
    config = UEConfig(raw)
    assert config.dumps() == raw
    assert config.settings_section() == "/Script/ProjectX.XSettingsLocal"
    assert config.get("ScalabilityGroups", "sg.ShadowQuality") == "3"
    config.set("ScalabilityGroups", "sg.ShadowQuality", "2")
    config.set("ScalabilityGroups", "sg.FoliageQuality", "2")  # clave nueva
    out = config.dumps().decode()
    assert "sg.ShadowQuality=2\r\n" in out
    assert "sg.TextureQuality=3\r\nsg.FoliageQuality=2\r\n\r\n[/Script" in out
    assert out.count("LastGPUBenchmarkSteps=") == 2 and "[Otra]\r\nClave=Valor" in out
    with pytest.raises(KeyError):
        config.set("NoExiste", "a", "1")

    utf16 = UEConfig(INI.encode("utf-16"))
    assert utf16.encoding == "utf-16" and utf16.dumps().decode("utf-16") == INI


# ------------------------------------------------------------- planificador


def test_texture_cap_follows_vram_and_resolution():
    assert texture_cap(10, 2160)[0] == 2  # RTX 3080 a 4K
    assert texture_cap(10, 1440)[0] == 3
    assert texture_cap(24, 2160)[0] == 3
    assert texture_cap(4, 2160)[0] == 1
    assert texture_cap(None, 2160)[0] == 2


def _targets(plan):
    return {c["key"]: c["target"] for c in plan["changes"]}


def test_modes_produce_distinct_explained_plans():
    sg = {"sg.TextureQuality": 3, "sg.ShadowQuality": 3}
    st = {"ResolutionSizeX": "1920", "ResolutionSizeY": "1080", "bUseVSync": "False",
          "FrameRateLimit": "60.000000"}
    ultra = build_plan("ultra", sg, st, 10, TV)
    assert "sg.TextureQuality" not in _targets(ultra)  # ya estaba en 3
    assert _targets(ultra)["sg.ReflectionQuality"] == "3 (Épico)"
    assert any("VRAM" in w for w in ultra["warnings"])

    balanced = _targets(build_plan("balanced", sg, st, 10, TV))
    assert balanced["sg.TextureQuality"] == "2 (Alto)" and balanced["sg.ShadowQuality"] == "2 (Alto)"
    assert balanced["ResolutionSizeX"] == "3840" and balanced["LastUserConfirmedResolutionSizeY"] == "2160"
    assert balanced["bUseVSync"] == "True" and balanced["FrameRateLimit"] == "144.000000"

    fps = _targets(build_plan("max_fps", sg, st, 10, TV))
    assert fps["sg.ShadowQuality"] == "1 (Medio)" and fps["sg.TextureQuality"] == "2 (Alto)"
    assert fps["FrameRateLimit"] == "0.000000" and "bUseVSync" not in fps  # ya era False

    plan = build_plan("balanced", sg, st, 10, TV)
    assert all(c["reason"] for c in plan["changes"])
    assert any("DLSS" in n for n in plan["not_configurable"])
    with pytest.raises(ValueError):
        build_plan("turbo", sg, st, 10, TV)


def test_the_fps_target_is_the_frame_limit_and_vsync_caps_it():
    # 0.40.1. TV es una pantalla de 144 Hz; el juego tiene el límite en 60.
    sg = {"sg.TextureQuality": 3, "sg.ShadowQuality": 3}
    st = {"ResolutionSizeX": "3840", "ResolutionSizeY": "2160", "bUseVSync": "True", "FrameRateLimit": "60.000000"}

    def limit(mode, **more):
        plan = build_plan(mode, sg, st, 10, TV, **more)
        return next((c for c in plan["changes"] if c["key"] == "FrameRateLimit"), None), plan["warnings"]

    # sin parámetros nuevos, lo de siempre: los Hz de la pantalla
    assert limit("balanced")[0]["target"] == "144.000000"
    # número 90 en pantalla de 144 Hz: límite 90, sin aviso, y el motivo dice de dónde sale
    change, warnings = limit("balanced", fps_target=90)
    assert change["target"] == "90.000000" and "Tu objetivo de FPS" in change["reason"] and not warnings
    assert "no pusiste un objetivo" in limit("auto", fps_target=None)[0]["reason"]
    # número 200 con V-Sync: límite 144 y aviso
    for mode in ("auto", "balanced", "ultra"):
        change, warnings = limit(mode, fps_target=200)
        assert change["target"] == "144.000000" and "V-Sync" in change["reason"]
        assert [w for w in warnings if "Con V-Sync el juego no pasa de 144 Hz" in w]
    # igual a los Hz no es «mayor»: sin aviso
    assert not [w for w in limit("balanced", fps_target=144)[1] if "V-Sync" in w]
    # interruptor apagado: no sale fila de FrameRateLimit en ningún modo
    for mode in ("auto", "balanced", "ultra", "max_fps"):
        assert limit(mode, fps_target=90, fps_limit_enabled=False)[0] is None
    # MAX FPS: como en la 0.40.0, sin límite y sin mirar el número
    change, warnings = limit("max_fps", fps_target=90)
    assert change["target"] == "0.000000" and not [w for w in warnings if "V-Sync" in w]
    assert _targets(build_plan("max_fps", sg, st, 10, TV, fps_target=200))["bUseVSync"] == "False"
    # ya está en su número: no se pide nada
    assert limit("balanced", fps_target=60)[0] is None


def test_auto_uses_measured_history_when_available():
    sg, st = {}, {}
    base = build_plan("auto", sg, st, 10, TV)
    assert _targets(base)["sg.TextureQuality"] == "2 (Alto)"
    assert any("no hay historial" in d for d in base["decisions"])

    hot = {"samples": 50, "vram_used_bytes": {"max": 9.6 * 2**30}, "vram_total_bytes": 10 * 2**30,
           "gpu_usage_percent": {"avg": 98}}
    plan = build_plan("auto", sg, st, 10, TV, hot)
    assert _targets(plan)["sg.TextureQuality"] == "1 (Medio)"
    assert any("96 %" in d for d in plan["decisions"])

    idle = {"samples": 50, "vram_used_bytes": {"max": 5 * 2**30}, "vram_total_bytes": 10 * 2**30,
            "gpu_usage_percent": {"avg": 55.0}}
    assert _targets(build_plan("auto", sg, st, 10, TV, idle))["sg.ShadowQuality"] == "3 (Épico)"

    # con FPS medidos, mandan los FPS
    slow = {"samples": 50, "fps": {"avg": 41.0, "samples": 50}, "gpu_usage_percent": {"avg": 99}}
    plan = build_plan("auto", sg, st, 10, TV, slow)
    assert _targets(plan)["sg.ShadowQuality"] == "1 (Medio)"
    assert any("41.0 FPS" in d for d in plan["decisions"])
    fast = {"samples": 50, "fps": {"avg": 143.0, "samples": 50}, "gpu_usage_percent": {"avg": 60}}
    assert _targets(build_plan("auto", sg, st, 10, TV, fast))["sg.ReflectionQuality"] == "3 (Épico)"
    ok = {"samples": 50, "fps": {"avg": 90.0, "samples": 50}, "gpu_usage_percent": {"avg": 60}}
    assert _targets(build_plan("auto", sg, st, 10, TV, ok))["sg.ShadowQuality"] == "2 (Alto)"

    # sin pantalla detectada no se inventa resolución ni límite
    blind = build_plan("auto", sg, st, 10, None)
    assert "ResolutionSizeX" not in _targets(blind) and "FrameRateLimit" not in _targets(blind)


# ------------------------------------------------------------- servicio


def test_apply_writes_backup_profile_and_restore_is_byte_identical(world):
    original = world.config.read_bytes()
    result = world.graphics.apply("steam-100", "balanced")
    assert result["applied"]
    config = UEConfig.load(world.config)
    assert config.get("ScalabilityGroups", "sg.ShadowQuality") == "2"
    assert config.get("ScalabilityGroups", "sg.ReflectionQuality") == "2"  # añadida
    assert config.get("ScalabilityGroups", "sg.ResolutionQuality") == "100"  # no se toca
    section = "/Script/ProjectX.XSettingsLocal"
    assert config.get(section, "ResolutionSizeX") == "3840"
    assert config.get(section, "FrameRateLimit") == "144.000000"
    assert world.graphics.active_profile("steam-100")["mode_name"] == "BALANCED"
    assert world.graphics.plan("steam-100", "balanced")["changes"] == []

    world.graphics.apply("steam-100", "max_fps")  # no pisa la copia original
    assert world.graphics.active_profile("steam-100")["mode"] == "max_fps"
    assert world.graphics.restore("steam-100")["restored"]
    assert world.config.read_bytes() == original
    assert world.graphics.active_profile("steam-100") is None
    assert world.graphics.restore("steam-100")["restored"] is False
    assert [e["action"] for e in world.audit.read()] == ["apply", "apply", "restore"]


def test_apply_is_refused_for_anticheat_running_or_unsupported_games(world):
    eac = world.graphics.plan("steam-200", "balanced")
    assert eac["changes"] and not eac["apply_allowed"]  # recomienda, pero no escribe
    with pytest.raises(GraphicsError, match="Easy Anti-Cheat"):
        world.graphics.apply("steam-200", "balanced")

    info = world.graphics.analyze("steam-400")
    assert info["external_config"] is False and info["engine"] is None
    with pytest.raises(GraphicsError, match="propio menú"):
        world.graphics.apply("steam-400", "auto")

    before = world.config.read_bytes()
    world.procs.append({"pid": 9, "name": "x.exe", "exe": str(world.install / "x.exe"),
                        "memory_bytes": 1})
    with pytest.raises(GraphicsError, match="está abierto"):
        world.graphics.apply("steam-100", "ultra")
    assert world.config.read_bytes() == before
    with pytest.raises(GraphicsError, match="desconocido"):
        world.graphics.analyze("steam-999")


# ------------------------------------------------------------- API


def test_api_game_center_and_graphics(world):
    registry = ModuleRegistry()
    registry.register(GameCenterModule(
        library=world.library, audit=world.audit,
        recorder=PerformanceRecorder(world.library, world.tmp / "history"),
        profile_reader=world.graphics.active_profile))
    registry.register(SmartGraphicsModule(service=world.graphics))
    client = TestClient(create_app(registry))

    games = {g["id"]: g for g in client.get("/api/v1/game_center/games").json()}
    assert games["steam-100"]["cover_url"] and games["steam-100"]["running"] is False
    assert games["steam-200"]["anticheat"] == "Easy Anti-Cheat"
    assert client.get(games["steam-100"]["cover_url"]).content == b"\xff\xd8jpg"
    assert client.get("/api/v1/game_center/games/epic-abc123/cover").status_code == 404
    assert client.get("/api/v1/game_center/games/nope").status_code == 404
    assert client.post("/api/v1/game_center/games/steam-100/launch").status_code == 200
    assert world.opened == ["steam://rungameid/100"]
    assert client.get("/api/v1/game_center/games/steam-100/summary").json()["fps"] is None

    g = "/api/v1/smart_graphics/games/steam-100"
    assert client.get(f"{g}/plan", params={"mode": "ultra"}).json()["mode_name"] == "ULTRA QUALITY"
    assert client.get(f"{g}/plan", params={"mode": "x"}).status_code == 422
    assert client.post(f"{g}/apply", json={"mode": "auto"}).status_code == 400
    assert client.post(f"{g}/apply", json={"mode": "auto", "confirm": True}).json()["applied"]
    profile = client.get("/api/v1/game_center/games/steam-100").json()["graphics_profile"]
    assert profile["mode_name"] == "AUTO AI"
    assert client.post(f"{g}/restore").json()["restored"]
    eac = "/api/v1/smart_graphics/games/steam-200/apply"
    assert client.post(eac, json={"mode": "auto", "confirm": True}).status_code == 409


def test_presence_says_ready_only_when_the_game_owns_the_screen():
    from nexus_agent.modules.game_center.presence import presence

    assert presence(set()) == {"running": False, "window": False, "foreground": False,
                               "fullscreen": False, "ready": False}
    # proceso arrancado pero todavía sin ventana (cargando)
    loading = presence({10}, windows=[])
    assert loading["running"] and not loading["window"] and not loading["ready"]
    # pantalla de presentación pequeña, con el foco: aún no
    splash = presence({10}, windows=[{"pid": 10, "width": 600, "height": 300, "coverage": 0.09, "foreground": True}])
    assert splash["foreground"] and not splash["fullscreen"] and not splash["ready"]
    # a pantalla completa pero detrás de otra ventana (un lanzador encima): tampoco
    behind = presence({10}, windows=[{"pid": 10, "width": 1920, "height": 1080, "coverage": 1.0, "foreground": False}])
    assert behind["fullscreen"] and not behind["ready"]
    # en modo TV el juego tiene su propia pantalla: no se le exige el foco
    assert presence({10}, windows=[{"pid": 10, "width": 3840, "height": 2160, "coverage": 1.0,
                                    "foreground": False}], shared=True)["ready"]
    ready = presence({10}, windows=[
        {"pid": 10, "width": 300, "height": 100, "coverage": 0.01, "foreground": False},
        {"pid": 10, "width": 1920, "height": 1080, "coverage": 1.0, "foreground": True}])
    assert ready["ready"] and ready["foreground"] and ready["fullscreen"]


def test_notification_state_is_read_only_and_never_guesses(monkeypatch):
    import importlib

    module = importlib.import_module("nexus_agent.modules.game_center.presence")

    state = module.notification_state()
    assert set(state) == {"state", "suppressed", "detail"}
    assert state["suppressed"] in (True, False, None)
    names = {name for name, _, _ in module.NOTIFICATION_STATES.values()}
    assert state["state"] in names | {"unknown"}
    # el estado normal de escritorio debe contar como "se mostrarían avisos"
    assert module.NOTIFICATION_STATES[5][1] is False and module.NOTIFICATION_STATES[3][1] is True
    import pathlib

    source = pathlib.Path(module.__file__).read_text(encoding="utf-8")
    for forbidden in ("SetForegroundWindow", "ShowWindow", "winreg", "SetWindowPos"):
        assert forbidden not in source          # solo consulta: no toca ventanas ni registro


def test_notifications_endpoint_reports_the_windows_state(tmp_path):
    from nexus_agent.modules.security_core.policy import required_scope

    registry = ModuleRegistry()
    registry.register(GameCenterModule())
    reply = TestClient(create_app(registry)).get("/api/v1/game_center/notifications")
    assert reply.status_code == 200 and set(reply.json()) == {"state", "suppressed", "detail"}
    assert required_scope("GET", "/api/v1/game_center/notifications") == "monitor"


def test_anticheat_is_found_where_unreal_games_keep_it(tmp_path):
    from nexus_agent.modules.game_center.library import Game

    def game(folder):
        return Game(id="steam-1", name="X", launcher="steam", app_id="1", install_dir=folder, launch_uri="")

    aion = tmp_path / "AION2"                                       # NCGuard entre los complementos
    (aion / "Aion2" / "Plugins" / "NCGuardSDK").mkdir(parents=True)
    assert game(aion).anticheat() == "NCGuard"
    ark = tmp_path / "ARK"                                          # BattlEye junto al ejecutable
    (ark / "ShooterGame" / "Binaries" / "Win64" / "BattlEye").mkdir(parents=True)
    assert game(ark).anticheat() == "BattlEye"
    ea = tmp_path / "EA"
    ea.mkdir()
    (ea / "EAAntiCheat.GameServiceLauncher.exe").write_bytes(b"")
    assert game(ea).anticheat() == "EA Anti-Cheat"
    clean = tmp_path / "Clean"
    (clean / "Clean" / "Plugins" / "Wwise").mkdir(parents=True)
    (clean / "Clean" / "Binaries" / "Win64").mkdir(parents=True)
    (clean / "Clean" / "Binaries" / "Win64" / "Clean-Win64-Shipping.exe").write_bytes(b"")
    assert game(clean).anticheat() is None
    assert game(tmp_path / "no-existe").anticheat() is None


def test_auto_keeps_what_the_game_has_unless_there_is_a_reason():
    """Auditoría de la Beta (26-11-2026): sin motivo (VRAM o FPS medidos) AUTO AI no cambia la calidad."""
    sg = {k: 3 for k in SG_GROUPS}                                       # todo en Épico
    quiet = _targets(build_plan("auto", sg, {}, 16, TV))
    assert not [k for k in quiet if k.startswith("sg.")]                    # sin mediciones: nada de calidad
    small = _targets(build_plan("auto", sg, {}, 4, TV))
    assert small.get("sg.TextureQuality") and not [k for k in small if k.startswith("sg.") and k != "sg.TextureQuality"]
    ok = {"samples": 50, "fps": {"avg": 90.0, "samples": 50}, "gpu_usage_percent": {"avg": 60}}
    assert not [k for k in _targets(build_plan("auto", sg, {}, 16, TV, ok)) if k.startswith("sg.")]   # sin motivo
    slow = {"samples": 50, "fps": {"avg": 41.0, "samples": 50}, "gpu_usage_percent": {"avg": 99}}
    assert _targets(build_plan("auto", sg, {}, 16, TV, slow))["sg.ShadowQuality"] == "2 (Alto)"      # uno menos
