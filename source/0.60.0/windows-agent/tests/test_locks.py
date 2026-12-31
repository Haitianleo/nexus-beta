"""«No tocar»: lo que la persona fija en un juego, NEXUS no lo cambia por ningún camino, y lo que
ya había cambiado ahí vuelve a como estaba. Pedido en la beta: «quiero el trazado de rayos
encendido y que ajuste el resto»."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from nexus_agent.api.app import create_app
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules.game_config import ConfigError, GameConfigModule, engine_ini, locks, optimizer
from nexus_agent.modules.security_core.policy import required_scope

from test_engine_ini import CVARS, teach
from test_game_config_phase2 import samples, world
from test_game_optimize import by_name, setup
from test_guide import INI2
from test_ue_exe import exe_of, fill_exe


def test_each_key_gets_the_type_the_player_sees():
    assert locks.category_of("r.RayTracing.ForceAllRayTracingEffects") == "Ray tracing"
    assert locks.category_of("r.Lumen.HardwareRayTracing") == "Ray tracing"
    assert locks.category_of("r.Shadow.MaxResolution") == "Sombras"          # de sombras, no de resolución
    assert locks.category_of("gq.ShadowQualityLevel") == "Sombras"
    assert locks.category_of("gq.LightingQualityLevel") == "Iluminación"
    assert locks.category_of("sg.PostProcessQuality") == "Efectos"
    assert locks.ordered({"Texturas", "Brillo", "Ray tracing", "Sombras"}) == ["Ray tracing", "Sombras", "Texturas"]


def test_a_locked_setting_is_never_changed_and_what_nexus_changed_goes_back(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path)
    plan = service.optimize_plan("steam-9", "max_fps")
    assert "Sombras" in plan["locks"]["lockable"] and plan["locks"]["locked"] == []
    service.optimize_apply("steam-9", "max_fps")                      # NEXUS baja las sombras de 3 a 1
    assert "sg.ShadowQuality=1" in ini.read_text()

    done = service.set_locks("steam-9", ["Sombras"])
    assert done["locked"] == ["Sombras"] and done["restored"] and not done["problems"]
    assert "sg.ShadowQuality=3" in ini.read_text()                     # como lo tenía la persona
    row = by_name(service.optimize_plan("steam-9", "max_fps"))[(optimizer.FILE, "Sombras")]
    assert row["locked"] and row["status"] == optimizer.OK and "Fijado por ti" in row["note"]
    service.optimize_apply("steam-9", "max_fps")
    assert "sg.ShadowQuality=3" in ini.read_text()                     # ni optimizando de nuevo

    assert service.set_locks("steam-9", [])["locked"] == []            # se quita y NEXUS vuelve a poder
    assert by_name(service.optimize_plan("steam-9", "max_fps"))[(optimizer.FILE, "Sombras")]["status"] == optimizer.PENDING


def test_locking_never_overwrites_what_the_player_changed_after_nexus(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path)
    service.optimize_apply("steam-9", "max_fps")                      # NEXUS: sombras de 3 a 1
    ini.write_text(ini.read_text().replace("sg.ShadowQuality=1", "sg.ShadowQuality=2"))   # luego, la persona
    done = service.set_locks("steam-9", ["Sombras"])
    assert done["restored"] == [] and "sg.ShadowQuality=2" in ini.read_text()            # manda su elección


def test_ray_tracing_locked_also_covers_engine_ini_recipes(tmp_path):
    service, ini, _, history, _, _ = world(tmp_path)
    teach(service)                                                    # receta «Trazado de rayos» por Engine.ini
    path = ini.parent / "Engine.ini"
    history.extend(samples(15, 45.0, datetime.now(timezone.utc) - timedelta(minutes=10)))
    service.optimize_apply("steam-9", "max_fps")
    assert engine_ini.has(path, CVARS)
    done = service.set_locks("steam-9", ["Ray tracing"])
    assert not path.exists() and any("Engine.ini" in line for line in done["restored"])
    plan = service.optimize_plan("steam-9", "max_fps")
    assert not [r for r in plan["rows"] if r["method"] == optimizer.ENGINE]
    service.optimize_apply("steam-9", "max_fps")
    assert not path.exists()


def test_auto_ai_and_the_guide_skip_locked_settings(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    service.set_locks("steam-9", ["Sombras"])
    history.extend(samples(15, 45.0, datetime.now(timezone.utc) - timedelta(seconds=900)))
    started = service.auto_game("steam-9")["explore"]["started"]
    assert started and started["cvar"] != "gq.ShadowQualityLevel"   # AUTO AI pasa a la siguiente

    other, ini2, _, _, _, _ = setup(tmp_path / "otro")
    ini2.write_text(INI2)
    assert "Sombras" in other.guide_status("steam-9")["names"]
    other.set_locks("steam-9", ["Sombras"])
    assert "Sombras" not in other.guide_status("steam-9")["names"]
    other.guide_start("steam-9")
    with pytest.raises(ConfigError, match="Detén la guía"):
        other.set_locks("steam-9", [])


def test_locks_api_needs_the_game_closed_and_a_known_setting(tmp_path):
    service, _, library, _, _, _ = setup(tmp_path)
    with pytest.raises(ConfigError, match="no existe"):
        service.set_locks("steam-9", ["Brillo"])
    library.open = True
    with pytest.raises(ConfigError, match="Cierra"):
        service.set_locks("steam-9", ["Sombras"])
    library.open = False

    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    url = "/api/v1/game_config/games/steam-9/locks"
    assert client.post(url, json={"categories": ["Sombras"]}).json()["locked"] == ["Sombras"]
    english = {"X-Nexus-Lang": "en"}              # la ventana en inglés devuelve el nombre que ve
    lockable = client.get("/api/v1/game_config/games/steam-9/optimize?mode=max_fps", headers=english).json()["locks"]
    assert "Shadows" in lockable["lockable"] and lockable["locked"] == ["Shadows"]
    assert client.post(url, json={"categories": ["Shadows", "Textures"]}, headers=english).json()["locked"] == [
        "Shadows", "Textures"]
    assert service.locked_categories("steam-9") == {"Sombras", "Texturas"}     # se guarda en español
    assert client.post(url, json={"categories": ["Inventado"]}).status_code == 409
    assert client.post(url, json={"categories": []}).json()["locked"] == []
    assert required_scope("POST", url) == "graphics"
