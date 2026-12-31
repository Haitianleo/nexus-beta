"""El controlador de AMD y el de Intel dentro del servicio (0.40): escritura segura, «modo partida» de
AMD con sus tres restauraciones, optimizador, guía, «Restaurar todo», rutas y diagnóstico.

Salvaguardas obligatorias (no se puede probar en una Radeon dedicada ni en una Intel Arc):
- el estado anterior se guarda en disco ANTES de cambiar nada;
- AMD se restaura al cerrar el juego, al detener el agente y al arrancar tras un cierre a medias;
- después de cada escritura se relee; si no coincide, se deshace y se dice;
- un error del controlador deja el ajuste como estaba y no interrumpe el resto."""

import json

import pytest
from fastapi.testclient import TestClient

from gpu_fakes import ARC, INTEL_IGPU, RADEON, RADEON_IGPU, RTX, FakeAdlx, FakeControlLib
from nexus_agent.api.app import create_app
from nexus_agent.core.audit import AuditLog
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules import game_config
from nexus_agent.modules.game_config import ConfigError, GameConfigModule, GameConfigService, guide, nvidia, optimizer
from nexus_agent.modules.game_config.gpu_driver import amd, intel
from nexus_agent.modules.security_core.policy import required_scope
from test_game_config import FakeGame, make_unreal
from test_game_optimize import by_name, setup
from test_guide import INI2, play

GAME = "steam-9"
APP = "MyGame-Win64-Shipping.exe"


class NoNvidia:
    """Un PC sin tarjeta NVIDIA: su controlador no está."""

    reason = "No hay controlador NVIDIA en este equipo"

    def read(self, executables):
        return {"available": False, "reason": self.reason}

    def write(self, executables, key, value):
        raise nvidia.NvidiaError(self.reason)

    def restore(self, executables, key, before):
        raise nvidia.NvidiaError(self.reason)


def amd_world(tmp_path, anticheat=None, cards=(RADEON, INTEL_IGPU)):
    service, ini, library, history, _, registry = setup(tmp_path, anticheat)
    fake = FakeAdlx()
    service._nvidia = NoNvidia()
    service._gpu_drivers = {"AMD": amd.AmdDriver(runner=fake, adapters=lambda: list(cards))}
    service._gpu_adapters = lambda: list(cards)
    return service, library, fake, history, ini


def intel_world(tmp_path, anticheat=None):
    service, ini, library, history, _, registry = setup(tmp_path, anticheat)
    lib = FakeControlLib()
    service._nvidia = NoNvidia()
    service._gpu_drivers = {"Intel": intel.IntelDriver(lib)}
    service._gpu_adapters = lambda: [ARC, RADEON_IGPU]
    return service, library, lib, history, ini


def saved(service, game_id=GAME):
    return json.loads(service._changes_path(game_id).read_text(encoding="utf-8"))


def setting(report, key):
    return next(s for s in report["methods"]["gpu_driver"]["settings"] if s["key"] == key)


def events(service):
    return [line for event in service.events() for line in event["lines"]]


# ---------------------------------------------------------------- NVIDIA: exactamente igual que antes


def test_nvidia_stays_as_it_was_and_the_common_method_mirrors_it(tmp_path):
    service, _, _, _, fake_nvidia, _ = setup(tmp_path)
    report = service.analyze(GAME)
    gpu = report["methods"]["gpu_driver"]
    assert gpu["vendor"] == "NVIDIA" and gpu["scope"] == "game" and gpu["state"] == report["methods"]["nvidia"]["state"]
    assert report["can_write_gpu_driver"] is report["can_write_nvidia"] is True
    assert report["gpu_driver_writable"] == report["nvidia_writable"]
    assert report["applied"]["gpu_driver"] == {} and report["applied"]["gpu_profile"] == {}
    # La ruta común, en un PC con NVIDIA, hace lo mismo que la de siempre
    service.set_gpu_driver(GAME, "power_mode", 1)
    assert fake_nvidia.profile == {"power_mode": 1} and "power_mode" in service._changes(GAME)["nvidia"]
    assert not service._changes(GAME).get("gpu_driver")
    service.restore_gpu_driver(GAME, "power_mode")
    assert fake_nvidia.profile == {} and not service._changes(GAME)["nvidia"]
    with pytest.raises(ConfigError):
        service.set_gpu_driver(GAME, "anti_lag", 1)                             # no es un ajuste de NVIDIA
    assert service.session_begin(GAME) is None and service.session_recover() == {"restored": [], "kept": None, "problems": []}

    # Con la tarjeta de juego NVIDIA y una Radeon integrada (el PC de Leo), nunca se elige el método AMD
    fake = FakeAdlx()
    service._gpu_adapters = lambda: [RTX, RADEON_IGPU]
    service._gpu_drivers = {"AMD": amd.AmdDriver(runner=fake, adapters=lambda: [RTX, RADEON_IGPU])}
    service._gpu_cards = None
    assert service.analyze(GAME)["methods"]["gpu_driver"]["vendor"] == "NVIDIA" and fake.runs == []
    service.optimize_apply(GAME, "max_fps")
    assert fake.runs == [] and not service._changes(GAME).get("gpu_profile")


def test_a_card_nexus_cannot_change_is_said_plainly(tmp_path):
    service, *_ = setup(tmp_path)
    service._nvidia = NoNvidia()
    assert service.analyze(GAME)["methods"]["gpu_driver"]["vendor"] is None      # Windows no dice qué tarjeta hay
    service._gpu_adapters, service._gpu_cards = (lambda: [ARC]), None            # Intel, pero sin su controlador
    gpu = service.analyze(GAME)["methods"]["gpu_driver"]
    assert gpu["vendor"] == "Intel" and gpu["state"] == "NO_DISPONIBLE" and "todavía no sabe" in gpu["reason"]
    assert service.analyze(GAME)["can_write_gpu_driver"] is False
    with pytest.raises(ConfigError):
        service.set_gpu_driver(GAME, "low_latency", 1)


# ---------------------------------------------------------------- Intel: por juego


def test_intel_saves_how_it_was_before_writing_then_verifies_and_restores_exactly(tmp_path):
    service, _, lib, _, _ = intel_world(tmp_path)
    report = service.analyze(GAME)
    gpu = report["methods"]["gpu_driver"]
    assert gpu["vendor"] == "Intel" and gpu["scope"] == "game" and gpu["state"] == "MODIFICABLE"
    assert report["can_write_gpu_driver"] is True and report["can_write_nvidia"] is False
    assert report["methods"]["nvidia"]["state"] == "NO_DISPONIBLE" and "solo para este juego" in gpu["note"]
    assert report["gpu_driver_writable"] == sorted(intel.SETTINGS)

    on_disk = []
    lib.on_set = lambda app, feature: on_disk.append(saved(service))
    report = service.set_gpu_driver(GAME, "low_latency", 1)
    first = on_disk[0]                                                          # en el momento de la primera escritura
    assert first["gpu_driver"]["Intel"]["low_latency"] == {"found": True, "value": 0}
    assert first["gpu_driver_state"]["Intel"] == {"application": APP, "app_mode": intel.APP_MODE_GLOBAL}
    assert lib.own(APP) == {intel.FEATURE_LOW_LATENCY: 1} and lib.mode(APP) == intel.APP_MODE_PER_APP
    assert setting(report, "low_latency")["value"] == 1
    assert report["applied"]["gpu_driver"] == {"Intel": [{"key": "low_latency", "before": {"found": True, "value": 0}}]}
    service.set_gpu_driver(GAME, "low_latency", 2)                               # otro valor: se conserva el ORIGINAL
    service.set_gpu_driver(GAME, "anisotropic", 16)
    assert saved(service)["gpu_driver"]["Intel"]["low_latency"] == {"found": True, "value": 0}

    service.restore_gpu_driver(GAME, "low_latency")
    assert lib.own(APP)[intel.FEATURE_LOW_LATENCY] == 0 and lib.mode(APP) == intel.APP_MODE_PER_APP   # queda otro cambio
    report = service.restore_gpu_driver(GAME)
    assert lib.own(APP)[intel.FEATURE_ANISOTROPIC] == 0 and lib.mode(APP) == intel.APP_MODE_GLOBAL    # todo como estaba
    after = saved(service)
    assert not after.get("gpu_driver") and not after.get("gpu_driver_state") and report["applied"]["gpu_driver"] == {}
    assert lib.global_sets == []                                                 # nunca los ajustes generales
    with pytest.raises(ConfigError):
        service.restore_gpu_driver(GAME, "low_latency")                         # ya no hay nada que restaurar
    with pytest.raises(ConfigError):
        service.set_gpu_driver(GAME, "endurance_gaming", 1)                     # valor fuera de la lista cerrada
    actions = [e["action"] for e in service._audit.read() if e["action"].startswith("gpu_driver.")]
    assert actions.count("gpu_driver.set") == 3 and actions.count("gpu_driver.restore") == 2


def test_a_change_the_intel_driver_ignores_or_refuses_is_undone_and_explained(tmp_path):
    service, _, lib, _, _ = intel_world(tmp_path)
    lib.silent = {intel.FEATURE_LOW_LATENCY}
    with pytest.raises(ConfigError, match="no aceptó el cambio.*dejado como estaba"):
        service.set_gpu_driver(GAME, "low_latency", 1)
    after = saved(service)
    assert not after.get("gpu_driver") and not after.get("gpu_driver_state")    # no queda nada a medias
    assert lib.mode(APP) == intel.APP_MODE_GLOBAL and after["gpu_rejected"] == {"Intel": {"low_latency": 1}}
    lib.silent, lib.reject = set(), {intel.FEATURE_GAMING_FLIP_MODES}
    with pytest.raises(ConfigError, match="rechazó el cambio.*dejado como estaba"):
        service.set_gpu_driver(GAME, "sync_mode", 2)
    assert lib.own(APP).get(intel.FEATURE_GAMING_FLIP_MODES, 1) == 1 and lib.mode(APP) == intel.APP_MODE_GLOBAL

    # El optimizador no insiste con lo que el controlador no quiso, y lo demás sigue adelante
    lib.reject = set()
    rows = by_name(service.optimize_plan(GAME, "max_fps"))
    for name in ("Modo de baja latencia", "Sincronización de la imagen"):
        refused = rows[(optimizer.INTEL_DRIVER, name)]
        assert refused["status"] == optimizer.MANUAL and not refused["changes"] and "no aceptó" in refused["note"]
    applied = service.optimize_apply(GAME, "max_fps")
    assert lib.own(APP) == {intel.FEATURE_ENDURANCE_GAMING: {"control": 0, "mode": 1}}   # solo lo que no rechazó
    assert "Controlador Intel: 1 opciones" in applied["applied"] and applied["problems"] == []
    service.set_gpu_driver(GAME, "low_latency", 1)                                # a mano se puede volver a intentar
    assert "low_latency" not in saved(service).get("gpu_rejected", {}).get("Intel", {})
    assert lib.own(APP)[intel.FEATURE_LOW_LATENCY] == 1

    # Un error del controlador en un ajuste no interrumpe el resto de la optimización
    other, _, lib2, _, _ = intel_world(tmp_path / "otro")
    lib2.reject = {intel.FEATURE_ENDURANCE_GAMING}
    result = other.optimize_apply(GAME, "max_fps")
    assert lib2.own(APP) == {intel.FEATURE_LOW_LATENCY: 1, intel.FEATURE_GAMING_FLIP_MODES: 2}
    assert len(result["problems"]) == 1 and "Endurance Gaming" in result["problems"][0]
    assert "dejado como estaba" in result["problems"][0]
    assert "Controlador Intel: 2 opciones" in result["applied"]
    assert any(line.startswith("Windows") for line in result["applied"])         # y lo de Windows también entró


def test_a_failure_inside_the_intel_library_does_not_break_the_analysis_or_the_optimization(tmp_path):
    service, _, lib, _, _ = intel_world(tmp_path)
    service.analyze(GAME)
    lib.crash = True
    report = service.analyze(GAME)                                                # no lanza nada
    gpu = report["methods"]["gpu_driver"]
    assert gpu["state"] == "NO_DISPONIBLE" and "IGCL falló" in gpu["reason"] and report["can_write_gpu_driver"] is False
    assert report["methods"]["windows"]["state"] == "MODIFICABLE"
    with pytest.raises(ConfigError):
        service.set_gpu_driver(GAME, "low_latency", 1)
    result = service.optimize_apply(GAME, "max_fps")
    assert any(line.startswith("Windows") for line in result["applied"]) and not saved(service).get("gpu_driver")


def test_optimize_and_restore_all_include_the_intel_driver(tmp_path):
    service, _, lib, _, ini = intel_world(tmp_path)
    original = ini.read_text()
    plan = service.optimize_plan(GAME, "max_fps")
    rows = by_name(plan)
    latency = rows[(optimizer.INTEL_DRIVER, "Modo de baja latencia")]
    assert (latency["current"], latency["recommended"], latency["status"]) == ("Desactivado", "Activado", optimizer.PENDING)
    assert rows[(optimizer.INTEL_DRIVER, "Sincronización de la imagen")]["recommended"] == "Sincronización vertical desactivada"
    assert rows[(optimizer.INTEL_DRIVER, "Endurance Gaming")]["recommended"] == "Desactivado"
    assert plan["by_method"][optimizer.INTEL_DRIVER] == 3 and plan["by_method"][optimizer.NVIDIA] == 0
    assert not any(r["method"] == optimizer.NVIDIA for r in plan["rows"]) and lib.own(APP) == {}
    assert latency["internal"] is False and latency["driver"] == {"vendor": "Intel", "key": "low_latency", "value": 1}

    result = service.optimize_apply(GAME, "max_fps")
    assert result["problems"] == [] and "Controlador Intel: 3 opciones" in result["applied"]
    assert lib.own(APP) == {intel.FEATURE_LOW_LATENCY: 1, intel.FEATURE_GAMING_FLIP_MODES: 2,
                            intel.FEATURE_ENDURANCE_GAMING: {"control": 0, "mode": 1}}
    assert result["by_method"][optimizer.INTEL_DRIVER] == 0 and result["can_restore"] is True
    assert result["external"]["gpu_driver"] == {"Intel": ["endurance_gaming", "low_latency", "sync_mode"]}
    assert service.optimize_plan(GAME, "balanced")["by_method"][optimizer.INTEL_DRIVER] == 1   # la sincronización, al juego

    restored = service.optimize_restore(GAME)
    assert restored["problems"] == [] and "Controlador Intel" in restored["restored"]
    assert lib.own(APP) == {intel.FEATURE_LOW_LATENCY: 0, intel.FEATURE_GAMING_FLIP_MODES: 1,
                            intel.FEATURE_ENDURANCE_GAMING: {"control": 2, "mode": 1}}
    assert lib.mode(APP) == intel.APP_MODE_GLOBAL and ini.read_text() == original and lib.global_sets == []
    assert service.optimize_plan(GAME, "max_fps")["can_restore"] is False


def test_an_anticheat_game_still_gets_the_vendor_driver_like_it_does_with_nvidia(tmp_path):
    service, _, lib, _, ini = intel_world(tmp_path, anticheat="Easy Anti-Cheat")
    original = ini.read_text()
    status = service.guide_status(GAME)                                         # la guía, solo con el controlador
    assert status["available"] and status["route"] == guide.DRIVER and status["names"] == ["Modo de baja latencia"]
    result = service.optimize_apply(GAME, "max_fps")
    assert ini.read_text() == original                                          # los archivos del juego, intactos
    assert lib.own(APP)[intel.FEATURE_LOW_LATENCY] == 1 and "Controlador Intel: 3 opciones" in result["applied"]
    assert not any(row["changes"] and row["method"] == optimizer.FILE for row in result["rows"])


# ---------------------------------------------------------------- AMD: «modo partida»


def test_amd_settings_are_kept_for_the_game_and_do_not_touch_the_driver_while_it_is_closed(tmp_path):
    service, _, fake, _, _ = amd_world(tmp_path)
    report = service.analyze(GAME)
    gpu = report["methods"]["gpu_driver"]
    assert gpu["vendor"] == "AMD" and gpu["scope"] == "session" and gpu["state"] == "MODIFICABLE"
    assert gpu["gpu"] == "AMD Radeon RX 7800 XT" and gpu["session_active"] is False
    assert gpu["note"].startswith("AMD no permite guardar estos ajustes por juego desde fuera: NEXUS los pone al abrir "
                                  "el juego y los quita al cerrarlo.") and "en negro un momento" in gpu["note"]
    assert report["can_write_gpu_driver"] is True and report["can_write_nvidia"] is False
    report = service.set_gpu_driver(GAME, "anti_lag", 1)
    row = setting(report, "anti_lag")
    assert row["in_profile"] and row["profile_value"] == 1 and row["profile_text"] == "Activado" and row["value"] == 0
    assert fake.sets == [] and service._session() is None                       # el controlador, sin tocar
    assert report["applied"]["gpu_profile"] == {"AMD": {"anti_lag": 1}} and report["applied"]["gpu_driver"] == {}
    with pytest.raises(ConfigError, match="Chill no puede ir"):
        service.set_gpu_driver(GAME, "chill", 1)                                # ADLX apagaría uno de los dos
    with pytest.raises(ConfigError, match="no admite"):
        service.set_gpu_driver(GAME, "afmf", 1)                                 # esta gráfica no lo tiene
    with pytest.raises(ConfigError):
        service.set_gpu_driver(GAME, "vsync", 9)
    report = service.restore_gpu_driver(GAME, "anti_lag")
    assert report["applied"]["gpu_profile"] == {} and "in_profile" not in setting(report, "anti_lag") and fake.sets == []


def test_amd_session_goes_in_when_the_game_opens_and_out_when_it_closes(tmp_path):
    service, library, fake, _, _ = amd_world(tmp_path)
    fake.state["chill"] = 1                                                      # la persona usa Radeon Chill
    service.set_gpu_driver(GAME, "anti_lag", 1)
    service.set_gpu_driver(GAME, "vsync", 0)
    seen = []
    fake.on_set = lambda key, value: seen.append((key, saved(service), service._session()))
    library.open = True
    opened = service.follow_step(set(), {}, 0.0)                                  # el vigilante ve el juego abierto
    assert (fake.state["anti_lag"], fake.state["vsync"], fake.state["chill"]) == (1, 0, 0)   # ADLX apagó Chill
    for key, disk, journal in seen:                                             # ANTES de cada escritura ya estaba en disco
        assert disk["gpu_driver"]["AMD"][key]["found"] and journal["game_id"] == GAME
        assert disk["gpu_driver_state"]["AMD"]["snapshot"]["chill"]["value"] == 1
    assert seen[0][1]["gpu_driver"]["AMD"]["anti_lag"]["value"] == 0
    session = service._session()
    assert session["vendor"] == "AMD" and session["seen"] is True and session["game"] == "My Game"
    assert service.analyze(GAME)["methods"]["gpu_driver"]["session_active"] is True
    service.follow_step(opened, {}, 15.0)                                         # sigue abierto: no se toca nada más
    assert len(seen) == 2

    library.open = False
    service.follow_step(opened, {}, 30.0)                                         # se cerró: se quita enseguida
    assert (fake.state["anti_lag"], fake.state["vsync"], fake.state["chill"]) == (0, 1, 1)   # y Chill vuelve
    assert service._session() is None
    after = saved(service)
    assert not after.get("gpu_driver") and not after.get("gpu_driver_state")
    assert after["gpu_profile"] == {"AMD": {"anti_lag": 1, "vsync": 0}}          # sus ajustes siguen para la próxima
    library.open = True
    service.follow_step(set(), {}, 60.0)
    assert fake.state["anti_lag"] == 1 and service._session()["game_id"] == GAME
    actions = [e["action"] for e in service._audit.read()]
    assert actions.count("gpu_session.begin") == 2 and actions.count("gpu_session.end") == 1


def test_amd_session_is_restored_when_the_agent_stops(tmp_path):
    service, library, fake, _, _ = amd_world(tmp_path)
    service.set_gpu_driver(GAME, "boost", 1)
    library.open = True
    service._session_tick({GAME})
    assert fake.state["boost"] == 1
    module = GameConfigModule(service)
    module.stop()                                                                # se detiene el agente con el juego abierto
    assert fake.state["boost"] == 0 and service._session() is None and not saved(service).get("gpu_driver")
    assert service._audit.read()[-1]["detail"]["reason"] == "se detuvo el agente"
    module.stop()                                                                # y pararlo otra vez no hace nada
    assert service.session_stop() is None


def second_run(service, library, fake):
    """Otro arranque de NEXUS sobre los mismos datos (como tras cerrarse a medias)."""
    return GameConfigService(
        library, service._data_dir, locations=service._locations, nvidia=NoNvidia(),
        windows=service._windows, audit=service._audit,
        gpu_drivers={"AMD": amd.AmdDriver(runner=fake, adapters=lambda: [RADEON])}, gpu_adapters=lambda: [RADEON])


def test_amd_session_is_restored_at_startup_when_nexus_closed_halfway(tmp_path):
    service, library, fake, _, _ = amd_world(tmp_path)
    fake.state["chill"] = 1
    service.set_gpu_driver(GAME, "anti_lag", 1)
    library.open = True
    service._session_tick({GAME})
    assert fake.state["anti_lag"] == 1 and fake.state["chill"] == 0
    # NEXUS se cierra de golpe (sin parar nada) y el juego también se cierra después
    library.open = False
    again = second_run(service, library, fake)
    result = again.session_recover()
    assert result == {"restored": [GAME], "kept": None, "problems": []}
    assert (fake.state["anti_lag"], fake.state["chill"]) == (0, 1) and again._session() is None
    assert not saved(again).get("gpu_driver") and saved(again)["gpu_profile"] == {"AMD": {"anti_lag": 1}}
    assert again.session_recover() == {"restored": [], "kept": None, "problems": []}   # ya no queda nada


def test_at_startup_a_game_still_open_keeps_its_session_and_lost_journals_are_found(tmp_path):
    service, library, fake, _, _ = amd_world(tmp_path)
    service.set_gpu_driver(GAME, "anti_lag", 1)
    library.open = True
    service._session_tick({GAME})
    again = second_run(service, library, fake)
    assert again.session_recover()["kept"] == GAME and fake.state["anti_lag"] == 1   # sigue jugando: no se toca
    library.open = False
    again._session_tick(set())
    assert fake.state["anti_lag"] == 0 and again._session() is None                  # se deshace al cerrarlo

    # El diario se perdió, pero quedó en los cambios del juego cómo estaba: también se deshace
    library.open = True
    again._session_tick({GAME})
    assert fake.state["anti_lag"] == 1
    again._session_path().unlink()
    library.open = False
    third = second_run(service, library, fake)
    assert third.session_recover()["restored"] == [GAME] and fake.state["anti_lag"] == 0
    assert not saved(third).get("gpu_driver")


def test_launching_from_nexus_sets_the_driver_first_and_gives_up_if_the_game_never_opens(tmp_path):
    service, library, fake, _, _ = amd_world(tmp_path)
    service.set_gpu_driver(GAME, "anti_lag", 1)
    module = GameConfigModule(service)
    assert module.service.session_begin(GAME, launched=True)["applied"] == ["anti_lag"]     # antes de abrirlo
    assert fake.state["anti_lag"] == 1 and service._session()["seen"] is False
    start = service._session()["since"]
    service._session_tick(set(), now=start + 60)                                 # todavía arrancando: se espera
    assert fake.state["anti_lag"] == 1
    service._session_tick(set(), now=start + game_config.SESSION_LAUNCH_GRACE + 1)   # no llegó a abrirse
    assert fake.state["anti_lag"] == 0 and service._session() is None
    assert service._audit.read()[-1]["detail"]["reason"] == "el juego no llegó a abrirse"

    # Game Center llama a ese paso antes de lanzar, y un fallo ahí no impide abrir el juego
    from nexus_agent.modules.game_center import GameCenterModule

    class Launcher:
        def __init__(self):
            self.launched = []

        def get(self, game_id):
            game = FakeGame(game_id, "Juego", tmp_path)
            game.launch_uri = "steam://rungameid/9"
            return game

        def launch(self, game):
            self.launched.append(game.id)

    launcher, order = Launcher(), []
    center = GameCenterModule(library=launcher, audit=AuditLog(tmp_path / "launch.jsonl"))
    registry = ModuleRegistry()
    registry.register(center)
    client = TestClient(create_app(registry))
    center.before_launch = lambda game_id: order.append(("antes", game_id, list(launcher.launched)))
    assert client.post("/api/v1/game_center/games/steam-9/launch").status_code == 200
    assert order == [("antes", "steam-9", [])] and launcher.launched == ["steam-9"]

    def broken(game_id):
        raise RuntimeError("el controlador falló")

    center.before_launch = broken
    assert client.post("/api/v1/game_center/games/steam-9/launch").status_code == 200
    assert launcher.launched == ["steam-9", "steam-9"]


class TwoGames:
    def __init__(self, games):
        self._games, self.open = {g.id: g for g in games}, set()

    def games(self):
        return list(self._games.values())

    def get(self, game_id):
        return self._games[game_id]

    def running(self):
        return {game_id: [{}] for game_id in self.open}


def test_a_failing_session_step_never_stops_the_watcher_and_is_logged_once(tmp_path):
    service, library, fake, _, _ = amd_world(tmp_path)

    def broken(open_now, now=None):
        raise RuntimeError("fallo raro del controlador")

    service._session_tick = broken
    library.open = True
    opened = service.follow_step(set(), {}, 0.0)
    assert opened == {GAME}                                                       # el vigilante sigue con lo suyo
    service.follow_step(opened, {}, 15.0)
    service.follow_step(opened, {}, 30.0)
    errors = [e for e in service._audit.read() if e["action"] == "gpu_session.error"]
    assert len(errors) == 1 and errors[0]["detail"]["error"] == "fallo raro del controlador"


def test_with_two_games_open_the_first_one_keeps_the_driver_and_the_other_is_told(tmp_path):
    first = FakeGame("steam-1", "Primero", make_unreal(tmp_path / "a", project="Uno"))
    second = FakeGame("steam-2", "Segundo", make_unreal(tmp_path / "b", project="Dos"))
    library, fake = TwoGames([first, second]), FakeAdlx()
    service = GameConfigService(
        library, tmp_path / "data", nvidia=NoNvidia(), audit=AuditLog(tmp_path / "audit.jsonl"),
        windows=lambda exes: {"available": False, "reason": "sin registro en la prueba"},
        gpu_drivers={"AMD": amd.AmdDriver(runner=fake, adapters=lambda: [RADEON])}, gpu_adapters=lambda: [RADEON])
    for game_id, key in (("steam-1", "anti_lag"), ("steam-2", "boost")):
        changes = service._changes(game_id)
        changes["gpu_profile"] = {"AMD": {key: 1}}
        service._save_changes(game_id, changes)
    library.open = {"steam-1"}
    service._session_tick(set(library.open))
    library.open = {"steam-1", "steam-2"}
    service._session_tick(set(library.open))
    service._session_tick(set(library.open))
    assert (fake.state["anti_lag"], fake.state["boost"]) == (1, 0)                # manda el primero
    told = [line for line in events(service) if "Segundo" in line]
    assert len(told) == 1 and "Primero ya tiene puestos sus ajustes del controlador AMD" in told[0]   # se avisa una vez
    library.open = {"steam-2"}                                                    # el primero se cierra
    service._session_tick(set(library.open))
    assert (fake.state["anti_lag"], fake.state["boost"]) == (0, 1) and service._session()["game_id"] == "steam-2"
    library.open = set()
    service._session_tick(set())
    assert (fake.state["anti_lag"], fake.state["boost"]) == (0, 0) and service._session() is None


def test_what_the_amd_driver_refuses_is_undone_reported_and_does_not_stop_the_rest(tmp_path):
    service, library, fake, _, _ = amd_world(tmp_path)
    service.set_gpu_driver(GAME, "boost", 1)
    service.set_gpu_driver(GAME, "anti_lag", 1)
    service.set_gpu_driver(GAME, "vsync", 0)
    fake.silent = {"boost"}                                                      # dice que sí y no cambia nada
    fake.reject = {"vsync"}                                                      # da un error
    library.open = True
    service._session_tick({GAME})
    assert fake.state["anti_lag"] == 1 and fake.state["boost"] == 0 and fake.state["vsync"] == 1   # lo demás sí entró
    after = saved(service)
    assert set(after["gpu_driver"]["AMD"]) == {"anti_lag"}                        # solo queda apuntado lo que cambió
    assert after["gpu_profile"]["AMD"] == {"anti_lag": 1}                         # no se insiste cada partida
    assert after["gpu_rejected"]["AMD"] == {"boost": 1, "vsync": 0}
    told = " ".join(events(service))
    assert "Radeon Boost" in told and "no aceptó el cambio" in told and "rechazó el cambio" in told
    assert "dejado como estaba" in told
    report = service.analyze(GAME)
    assert setting(report, "boost")["rejected_value"] == 1
    library.open = False
    service._session_tick(set())
    assert fake.state["anti_lag"] == 0 and service._session() is None

    # Con el juego abierto, un cambio a mano que el controlador rechaza se dice en el momento
    library.open = True
    service._session_tick({GAME})
    with pytest.raises(ConfigError, match="dejado como estaba"):
        service.set_gpu_driver(GAME, "boost", 1)
    assert "boost" not in saved(service)["gpu_profile"]["AMD"]
    fake.silent = set()
    service.set_gpu_driver(GAME, "boost", 1)                                     # y cuando sí lo acepta, entra ya
    assert fake.state["boost"] == 1 and "boost" in saved(service)["gpu_driver"]["AMD"]
    service.restore_gpu_driver(GAME, "boost")                                    # y se quita ya, sin esperar a cerrar
    assert fake.state["boost"] == 0 and fake.state["anti_lag"] == 1
    service.restore_gpu_driver(GAME)
    assert fake.state["anti_lag"] == 0 and service._session() is None and not saved(service).get("gpu_profile")


def test_if_the_driver_cannot_be_put_back_nexus_keeps_trying_and_restore_all_does_it(tmp_path):
    service, library, fake, _, _ = amd_world(tmp_path)
    service.set_gpu_driver(GAME, "anti_lag", 1)
    library.open = True
    service._session_tick({GAME}, now=1000.0)
    fake.dead = True                                                             # la pieza deja de responder al cerrar
    library.open = False
    service._session_tick(set(), now=1010.0)
    session = service._session()
    assert session["problems"] and "anti_lag" in saved(service)["gpu_driver"]["AMD"]   # no se olvida cómo estaba
    assert any("no pudo devolver el controlador AMD" in line for line in events(service))
    count, runs = len(events(service)), len(fake.runs)
    service._session_tick(set(), now=1020.0)                                     # todavía no toca reintentar
    assert len(fake.runs) == runs and len(events(service)) == count
    fake.dead = False
    service._gpu_drivers["AMD"].forget()
    service._session_tick(set(), now=1010.0 + game_config.SESSION_RETRY + 1)     # reintento: ahora sí
    assert fake.state["anti_lag"] == 0 and service._session() is None and len(events(service)) == count

    # «Restaurar todo» también deshace una partida que quedó a medias
    library.open = True
    service._session_tick({GAME}, now=2000.0)
    library.open = False
    service._session_path().unlink()
    restored = service.optimize_restore(GAME)
    assert "Controlador AMD" in restored["restored"] and restored["problems"] == []
    assert fake.state["anti_lag"] == 0 and not saved(service).get("gpu_profile") and not saved(service).get("gpu_driver")


def test_optimize_auto_ai_and_restore_all_include_the_amd_driver(tmp_path):
    service, library, fake, _, ini = amd_world(tmp_path)
    original = ini.read_text()
    fake.state.update(chill=1, vsync=3)
    plan = service.optimize_plan(GAME, "max_fps")
    rows = by_name(plan)
    assert rows[(optimizer.AMD_DRIVER, "Radeon Anti-Lag")]["recommended"] == "Activado"
    assert rows[(optimizer.AMD_DRIVER, "Radeon Chill")]["recommended"] == "Desactivado"
    assert rows[(optimizer.AMD_DRIVER, "Esperar a la actualización vertical")]["recommended"] == "Siempre desactivada"
    assert plan["by_method"][optimizer.AMD_DRIVER] == 3 and plan["by_method"][optimizer.INTEL_DRIVER] == 0
    assert any(note.startswith("AMD no permite guardar estos ajustes por juego") for note in plan["notes"])
    assert not any(r["method"] == optimizer.AMD_DRIVER and r["name"] == "Radeon Boost" for r in plan["rows"])  # no se decide

    result = service.optimize_apply(GAME, "max_fps")
    assert result["problems"] == []
    assert "Controlador AMD: 3 opciones (se ponen al abrir el juego y se quitan al cerrarlo)" in result["applied"]
    assert fake.sets == [] and saved(service)["gpu_profile"] == {"AMD": {"anti_lag": 1, "chill": 0, "vsync": 0}}
    assert result["by_method"][optimizer.AMD_DRIVER] == 0 and result["can_restore"] is True     # ya está pedido
    assert result["external"]["gpu_driver"] == {"AMD": ["anti_lag", "chill", "vsync"]}
    entry = service.auto_game(GAME, "max_fps")                                   # AUTO AI no lo vuelve a pedir
    assert not any("Controlador AMD" in line for line in entry["applied"]) and entry["problems"] == []

    library.open = True
    service._session_tick({GAME})
    assert (fake.state["anti_lag"], fake.state["chill"], fake.state["vsync"]) == (1, 0, 0)
    with pytest.raises(ConfigError):
        service.optimize_restore(GAME)                                           # con el juego abierto no se restaura
    library.open = False
    service._session_tick(set())
    assert (fake.state["anti_lag"], fake.state["chill"], fake.state["vsync"]) == (0, 1, 3)   # como lo tenía la persona
    restored = service.optimize_restore(GAME)
    assert "Controlador AMD" in restored["restored"] and restored["problems"] == [] and ini.read_text() == original
    assert not saved(service).get("gpu_profile") and service.optimize_plan(GAME, "max_fps")["can_restore"] is False


def test_the_guide_tests_the_vendor_driver_one_setting_per_session_and_puts_it_back(tmp_path):
    service, library, fake, history, ini = amd_world(tmp_path, anticheat="Easy Anti-Cheat")
    ini.write_text(INI2)
    status = service.guide_status(GAME)                                          # con antitrampas: solo el controlador
    assert status["available"] and status["route"] == guide.DRIVER
    assert status["names"] == ["Radeon Boost", "Radeon Anti-Lag"]
    service.guide_start(GAME)
    play(history, 60.0, 5)                                                       # referencia
    service.on_game_closed(GAME)
    assert saved(service)["gpu_profile"] == {"AMD": {"boost": 1}} and fake.sets == []   # la prueba, para la próxima partida
    library.open = True
    service._session_tick({GAME})
    assert fake.state["boost"] == 1                                              # se juega con el ajuste puesto
    library.open = False
    service._session_tick(set())
    play(history, 66.0, 200)
    service.on_game_closed(GAME)
    assert fake.state["boost"] == 0 and saved(service)["gpu_profile"]["AMD"] == {"anti_lag": 1}   # vuelve; empieza la otra
    play(history, 60.1, 400)
    service.on_game_closed(GAME)
    status = service.guide_status(GAME)
    assert status["guide"]["phase"] == guide.FINISHED and not saved(service).get("gpu_profile", {}).get("AMD")
    steps = {s["id"]: s for s in status["guide"]["steps"]}
    assert steps["driver:boost"]["result"]["verdict"] == "MEJORA" and steps["driver:boost"]["vendor"] == "AMD"
    applied = service.guide_apply(GAME, ["driver:boost"])
    assert applied["applied"] == ["Radeon Boost: Desactivado → Activado"] and applied["problems"] == []
    assert saved(service)["gpu_profile"] == {"AMD": {"boost": 1}} and ini.read_text() == INI2
    service.optimize_restore(GAME)
    assert not saved(service).get("gpu_profile")

    intel_service, _, lib, _, _ = intel_world(tmp_path / "intel")
    assert intel_service.guide_status(GAME)["names"][-1] == "Modo de baja latencia"


# ---------------------------------------------------------------- rutas, permisos y diagnóstico


def test_routes_ask_for_confirmation_and_the_graphics_permission(tmp_path):
    service, _, lib, _, _ = intel_world(tmp_path)
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    base = f"/api/v1/game_config/games/{GAME}/gpu-driver"
    assert required_scope("POST", base) == "graphics" and required_scope("POST", base + "/restore") == "graphics"
    assert required_scope("GET", "/api/v1/game_config/gpu-driver/diagnostics") == "monitor"
    assert client.post(base, json={"key": "low_latency", "value": 1}).status_code == 400          # sin confirmar
    done = client.post(base, json={"key": "low_latency", "value": 1, "confirm": True})
    assert done.status_code == 200 and lib.own(APP) == {intel.FEATURE_LOW_LATENCY: 1}
    assert done.json()["applied"]["gpu_driver"]["Intel"][0]["key"] == "low_latency"
    assert client.post(base, json={"key": "low_latency", "value": 9, "confirm": True}).status_code == 409
    assert client.post(base, json={"key": "low_latency", "value": "alto", "confirm": True}).status_code == 422
    assert client.post(base.replace(GAME, "otro"), json={"key": "low_latency", "value": 1, "confirm": True}).status_code == 404
    assert client.post(base + "/restore", json={}).status_code == 200 and lib.own(APP)[intel.FEATURE_LOW_LATENCY] == 0
    assert client.post(base + "/restore", json={"key": "low_latency"}).status_code == 409
    # las rutas de NVIDIA siguen donde estaban
    assert client.post(f"/api/v1/game_config/games/{GAME}/nvidia/restore", json={}).status_code == 409


def test_diagnostics_say_which_driver_was_chosen_what_loaded_and_what_was_written_without_personal_data(tmp_path):
    service, library, fake, _, _ = amd_world(tmp_path)
    service._gpu_drivers["Intel"] = intel.IntelDriver(FakeControlLib(init=0x40000020))
    service.set_gpu_driver(GAME, "anti_lag", 1)
    library.open = True
    service._session_tick({GAME})
    library.open = False
    service._session_tick(set())
    data = service.gpu_diagnostics()
    assert data["chosen"]["vendor"] == "AMD" and data["chosen"]["gpu"] == "AMD Radeon RX 7800 XT"
    amd_info, intel_info = data["libraries"]["AMD"], data["libraries"]["Intel"]
    assert amd_info["available"] and amd_info["version"] == "2.0.0.125" and amd_info["error"] is None
    assert {row["key"] for row in amd_info["read"]["settings"]} == set(amd.SETTINGS)       # lo que leyó read()
    assert intel_info["available"] is False and "plataforma no admitida" in intel_info["error"]   # o su error
    game = data["games"][0]
    assert game["launcher"] == "Steam" and game["vendor"] == "AMD" and game["scope"] == "session"
    assert game["profile"] == {"AMD": {"anti_lag": 1}} and game["changed"] == {}
    actions = [row["action"] for row in data["history"]]
    assert actions == ["gpu_profile.set", "gpu_driver.set", "gpu_session.begin", "gpu_driver.restore", "gpu_session.end"]
    assert data["history"][1]["key"] == "anti_lag" and data["history"][1]["value"] == 1 and data["history"][1]["confirmed"]
    assert all(row["launcher"] == "Steam" for row in data["history"]) and data["session"] is None
    text = json.dumps(data, ensure_ascii=False)
    assert GAME not in text and "My Game" not in text and str(tmp_path) not in text       # ni juegos ni rutas
    assert "MyGame" not in text
