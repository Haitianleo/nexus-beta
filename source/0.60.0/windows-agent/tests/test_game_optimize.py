"""Optimizar en un clic: los tres métodos, sin llamar «aplicado» a lo que solo se recomienda."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nexus_agent.api.app import create_app
from nexus_agent.core.audit import AuditLog
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules.game_config import ConfigError, GameConfigModule, optimizer, windows_prefs
from nexus_agent.modules.security_core.policy import required_scope
from nexus_agent.modules.smart_graphics.service import GraphicsService

from test_game_config_phase2 import INI, samples, world

DISPLAY = {"name": "Pantalla", "width": 1920, "height": 1080, "refresh_hz": 60, "is_gaming_display": True}


def setup(tmp_path, anticheat=None, own_profile=True):
    service, ini, library, history, fake_nvidia, registry = world(tmp_path, anticheat, own_profile)
    service._graphics = GraphicsService(
        library, tmp_path / "data", AuditLog(tmp_path / "audit.jsonl"), display_provider=lambda: DISPLAY,
        vram_provider=lambda: 10.0, history_provider=lambda game_id: None,
        local_appdata=tmp_path / "home" / "AppData" / "Local")
    service._graphics.anticheat_allowed = service.file_writes_allowed   # como lo conecta el módulo real
    service._graphics.locked_key = service.is_locked_key
    service._graphics.fps_target = service._fps_limit
    # Windows de mentira que sí refleja lo que se escribe en su registro
    service._windows = lambda exes: windows_prefs.read(exes, reader=lambda: dict(registry), global_reader=lambda: [])
    return service, ini, library, history, fake_nvidia, registry


def by_name(plan):
    return {(r["method"], r["name"]): r for r in plan["rows"]}


def test_plan_shows_current_and_recommended_for_the_three_methods_and_changes_nothing(tmp_path):
    service, ini, _, _, fake_nvidia, registry = setup(tmp_path)
    plan = service.optimize_plan("steam-9", "max_fps")
    assert ini.read_text() == INI and fake_nvidia.profile == {} and registry == {}
    rows = by_name(plan)
    shadows = rows[(optimizer.FILE, "Sombras")]
    assert (shadows["current"], shadows["recommended"], shadows["status"]) == ("3 · Épico", "1 · Medio", optimizer.PENDING)
    power = rows[(optimizer.NVIDIA, "Modo de control de energía")] if (optimizer.NVIDIA, "Modo de control de energía") in rows else None
    assert power is None or power["status"] in (optimizer.PENDING, optimizer.OK)
    gpu = rows[(optimizer.WINDOWS, "Tarjeta gráfica preferida")]
    assert (gpu["current"], gpu["recommended"], gpu["status"]) == ("La decide Windows", "Alto rendimiento", optimizer.PENDING)
    assert plan["optimized"] is False and plan["pending"] >= 2 and plan["can_restore"] is False


def test_the_slider_moves_the_three_methods(tmp_path):
    service, _, _, _, _, _ = setup(tmp_path)
    fast, pretty = service.optimize_plan("steam-9", "max_fps"), service.optimize_plan("steam-9", "ultra")
    assert by_name(fast)[(optimizer.FILE, "Sombras")]["recommended"] == "1 · Medio"
    assert by_name(pretty)[(optimizer.FILE, "Calidad de texturas")]["recommended"] == "3 · Épico"
    assert optimizer.NVIDIA_TARGETS["max_fps"]["power_mode"] == 1 and optimizer.NVIDIA_TARGETS["ultra"]["power_mode"] == 5
    assert optimizer.NVIDIA_TARGETS["max_fps"]["vsync"] != optimizer.NVIDIA_TARGETS["balanced"]["vsync"]
    with pytest.raises(ConfigError):
        service.optimize_plan("steam-9", "turbo")
    # AUTO decide el controlador por lo medido, y dice por qué
    assert optimizer.nvidia_mode("auto", {"available": True, "limited_by": "tarjeta gráfica"})[0] == "max_fps"
    assert optimizer.nvidia_mode("auto", {"available": False})[0] == "balanced"


def test_optimize_applies_everything_and_restore_all_returns_every_original(tmp_path):
    service, ini, library, history, fake_nvidia, registry = setup(tmp_path)

    class Driver(type(fake_nvidia)):          # controlador que informa de sus ajustes, como el real
        def read(self, executables):
            settings = [{"key": "power_mode", "label": "Modo de control de energía", "category": "Energía",
                         "value": self.profile.get("power_mode", 5), "source": "perfil del juego" if "power_mode" in self.profile else "perfil global",
                         "text": "Máximo rendimiento" if self.profile.get("power_mode") == 1 else "Normal (óptimo)"}]
            return {"available": True, "has_own_profile": True, "profile_name": "Juego", "settings": settings,
                    "predefined_by_nvidia": True}

    fake_nvidia.__class__ = Driver
    result = service.optimize_apply("steam-9", "max_fps")
    assert result["problems"] == [] and len(result["applied"]) == 3
    text = ini.read_text()
    assert "sg.ShadowQuality=1" in text and "bUseVSync=False" in text          # archivo del juego
    assert fake_nvidia.profile == {"power_mode": 1}                               # controlador
    exe = next(iter(registry))
    assert registry[exe] == "GpuPreference=2;"                                    # Windows
    assert result["optimized"] is True and result["can_restore"] is True and result["pending"] == 0
    # lo escrito todavía no está verificado: falta que el juego lo conserve
    assert not any(r["verified"] for r in result["rows"]) and result["batch_check"]["state"] == "ESPERANDO"

    restored = service.optimize_restore("steam-9")
    assert restored["problems"] == [] and len(restored["restored"]) == 3
    assert ini.read_text() == INI and fake_nvidia.profile == {} and registry == {}
    again = service.optimize_plan("steam-9", "max_fps")
    assert again["can_restore"] is False and again["optimized"] is False


def test_after_playing_what_the_game_kept_is_verified_and_what_it_reverted_is_menu_only(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path)
    service.optimize_apply("steam-9", "max_fps")
    library.open = True
    history.extend(samples(15, 70.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    assert service.optimize_plan("steam-9", "max_fps")["batch_check"]["state"] == "JUGANDO"
    ini.write_text(ini.read_text().replace("bUseVSync=False", "bUseVSync=True"))   # el juego pisa UN ajuste al salir
    library.open = False
    plan = service.optimize_plan("steam-9", "max_fps")
    check = plan["batch_check"]
    assert check["state"] == "CONCLUIDO" and "sg.ShadowQuality" in check["kept"] and check["lost"] == ["bUseVSync"]
    rows = by_name(plan)
    assert rows[(optimizer.FILE, "Sombras")]["proof"] == "ACEPTADO" and rows[(optimizer.FILE, "Sombras")]["status"] == optimizer.OK
    assert plan["ladder"]["state"] == "ACEPTADO"       # conservado, pero sin resultado medido ni perfil completo
    vsync = rows[(optimizer.MENU, "Sincronización vertical")]
    assert vsync["status"] == optimizer.OK or vsync["status"] == optimizer.MANUAL
    assert "menú" in vsync["note"] and vsync["changes"] is False                  # ya no se promete escribirlo


def test_anticheat_game_gets_driver_and_windows_but_its_file_is_only_a_recommendation(tmp_path):
    service, ini, _, _, fake_nvidia, registry = setup(tmp_path, anticheat="Easy Anti-Cheat")
    plan = service.optimize_plan("steam-9", "max_fps")
    shadows = by_name(plan)[(optimizer.MENU, "Sombras")]
    assert shadows["status"] == optimizer.MANUAL and shadows["changes"] is False and "Easy Anti-Cheat" in shadows["note"]
    result = service.optimize_apply("steam-9", "max_fps")
    assert ini.read_text() == INI                                                 # el archivo no se toca
    assert len(registry) == 1                                                     # Windows sí
    assert result["manual"] >= 1 and not any("Ajustes del juego" in line for line in result["applied"])


def test_game_without_driver_profile_is_told_so(tmp_path):
    service, _, _, _, fake_nvidia, _ = setup(tmp_path, own_profile=False)
    result = service.optimize_apply("steam-9", "max_fps")
    assert fake_nvidia.profile == {} and any("perfil propio" in note for note in result["notes"])


def test_open_game_and_running_experiment_are_respected(tmp_path):
    service, ini, library, _, _, registry = setup(tmp_path)
    library.open = True
    result = service.optimize_apply("steam-9", "max_fps")
    assert ini.read_text() == INI and any("está abierto" in problem for problem in result["problems"])
    assert len(registry) == 1                      # lo que no depende del juego sí se aplicó
    library.open = False
    service.optimize_restore("steam-9")
    service.start_experiment("steam-9", "sg.ShadowQuality", "1")
    with pytest.raises(ConfigError, match="experimento"):
        service.optimize_apply("steam-9", "max_fps")


def test_api_and_scopes(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path)
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    base = "/api/v1/game_config/games/steam-9/optimize"
    assert client.get(base, params={"mode": "balanced"}).json()["mode_name"] == "BALANCED"
    assert client.post(base, json={"mode": "max_fps"}).status_code == 400 and ini.read_text() == INI
    assert client.post(base, json={"mode": "max_fps", "confirm": True}).json()["optimized"] is True
    assert client.post(base + "/restore").json()["problems"] == [] and ini.read_text() == INI
    assert required_scope("POST", base) == "graphics" and required_scope("POST", base + "/restore") == "graphics"
    assert required_scope("GET", base) == "monitor"


def test_the_seven_states_are_climbed_one_by_one_and_only_with_internal_graphics(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path)
    history.extend(samples(20, 50.0, datetime.now(timezone.utc) - timedelta(minutes=30)))   # referencia: 50 FPS
    assert service.optimize_plan("steam-9", "max_fps")["ladder"]["state"] == "MODIFICABLE"
    applied = service.optimize_apply("steam-9", "max_fps")
    assert applied["ladder"]["state"] == "APLICADO"                  # escrito no es aceptado
    library.open = True
    history.extend(samples(20, 68.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    assert service.optimize_plan("steam-9", "max_fps")["ladder"]["state"] == "APLICADO"
    library.open = False                                              # el juego conservó todo
    plan = service.optimize_plan("steam-9", "max_fps")
    check = plan["batch_check"]
    assert check["result_verified"] and check["fps_delta"] == 18.0 and check["effect"] == "sube los FPS"
    assert plan["ladder"]["state"] == "OPTIMIZADO"
    assert [s["done"] for s in plan["ladder"]["steps"]] == [True] * 7


def test_max_fps_that_did_not_raise_fps_is_accepted_but_never_optimized(tmp_path):
    service, _, library, history, _, _ = setup(tmp_path)
    history.extend(samples(20, 60.0, datetime.now(timezone.utc) - timedelta(minutes=30)))
    service.optimize_apply("steam-9", "max_fps")
    library.open = True
    history.extend(samples(20, 60.5, datetime.now(timezone.utc) + timedelta(seconds=5)))    # sin mejora real
    library.open = False
    plan = service.optimize_plan("steam-9", "max_fps")
    assert plan["batch_check"]["effect"] == "sin efecto medible" and not plan["batch_check"]["result_verified"]
    assert plan["ladder"]["state"] == "ACEPTADO"


def test_driver_and_windows_alone_never_climb_the_ladder(tmp_path):
    # Con antitrampas NEXUS solo cambia controlador y Windows: los gráficos internos quedan como recomendación.
    service, ini, _, _, fake_nvidia, registry = setup(tmp_path, anticheat="Easy Anti-Cheat")
    before = service.optimize_plan("steam-9", "max_fps")["ladder"]["state"]
    result = service.optimize_apply("steam-9", "max_fps")
    assert len(registry) == 1 and result["external"]["windows"] is True    # lo externo sí se aplicó…
    assert result["ladder"]["state"] == before == "ANALIZADO"              # …y no sube ningún peldaño
    assert "nunca" in result["external"]["note"] and result["pending_internal"] == 0


def test_a_correct_restore_is_not_an_optimization(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path)
    service.optimize_apply("steam-9", "max_fps")
    service.optimize_restore("steam-9")
    plan = service.optimize_plan("steam-9", "max_fps")
    assert ini.read_text() == INI and plan["ladder"]["state"] == "MODIFICABLE"


def test_the_owner_can_authorize_the_settings_file_of_an_anticheat_game(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path, anticheat="Easy Anti-Cheat")
    blocked = service.optimize_plan("steam-9", "max_fps")
    assert blocked["pending_internal"] == 0 and blocked["ladder"]["state"] == "ANALIZADO"
    report = service.allow_file_writes("steam-9", True)
    assert report["anticheat_authorized"] and report["counts"]["MODIFICABLE"] > 0
    plan = service.optimize_plan("steam-9", "max_fps")
    shadows = by_name(plan)[(optimizer.FILE, "Sombras")]
    assert shadows["status"] == optimizer.PENDING and plan["ladder"]["state"] == "MODIFICABLE"
    applied = service.optimize_apply("steam-9", "max_fps")
    assert "sg.ShadowQuality=1" in ini.read_text() and applied["ladder"]["state"] == "APLICADO"
    service.optimize_restore("steam-9")
    assert ini.read_text() == INI
    service.allow_file_writes("steam-9", False)                    # y se puede retirar el permiso
    assert service.optimize_plan("steam-9", "max_fps")["pending_internal"] == 0


def test_withdrawing_the_extended_permission_undoes_what_it_changed(tmp_path):
    service, ini, library, _, _, _ = setup(tmp_path, anticheat="Easy Anti-Cheat")
    service.allow_file_writes("steam-9", True)
    service.optimize_apply("steam-9", "max_fps")
    assert "sg.ShadowQuality=1" in ini.read_text()
    library.open = True
    with pytest.raises(ConfigError):                                # con el juego abierto, no
        service.allow_file_writes("steam-9", False)
    library.open = False
    done = service.allow_file_writes("steam-9", False)
    assert done["restored"] == ["Archivo de ajustes del juego"] and ini.read_text() == INI
    assert not done["anticheat_authorized"]
    assert service.allow_file_writes("steam-9", False)["restored"] == []        # ya estaba quitado: nada que deshacer


def test_auto_ai_for_the_whole_library_researches_and_applies_and_reports_honestly(tmp_path):
    service, ini, library, _, _, registry = setup(tmp_path)
    result = service.auto_all()
    (game,) = result["games"]
    assert game["research"]["complete"] is True and game["research"]["counts"]["ANALIZADO"] >= 1
    assert game["problems"] == [] and any("Ajustes del juego" in line for line in game["applied"])
    assert game["state"] == "APLICADO" and "abrir y cerrar" in game["next"].lower()   # aplicado no es optimizado
    assert ini.read_text() != INI and len(registry) == 1
    # con el juego abierto no se toca su archivo, y se dice
    service.optimize_restore("steam-9")
    library.open = True
    again = service.auto_all()["games"][0]
    assert ini.read_text() == INI and any("está abierto" in problem for problem in again["problems"])


def test_auto_and_authorization_need_confirmation_and_graphics_scope(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path, anticheat="Easy Anti-Cheat")
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    assert client.post("/api/v1/game_config/auto", json={}).status_code == 400
    allow = "/api/v1/game_config/games/steam-9/allow-settings-file"
    assert client.post(allow, json={"allow": True}).status_code == 400 and not service.file_writes_allowed("steam-9")
    assert client.post(allow, json={"allow": True, "confirm": True}).json()["anticheat_authorized"] is True
    assert client.post("/api/v1/game_config/auto", json={"confirm": True}).json()["games"][0]["state"] == "APLICADO"
    assert required_scope("POST", "/api/v1/game_config/auto") == "graphics" and required_scope("POST", allow) == "graphics"


def test_the_anticheat_name_is_always_written_as_its_maker_writes_it(tmp_path):
    service, *_ = setup(tmp_path, anticheat="Easy Anti-Cheat")
    texts = json.dumps([service.analyze("steam-9"), service.optimize_plan("steam-9", "max_fps")], ensure_ascii=False)
    assert "Easy Anti-Cheat" in texts and "easy anti-cheat" not in texts
    # capitalize() pondría en minúsculas el resto de la frase, también el nombre del antitrampas
    source = Path(__file__).resolve().parent.parent
    offenders = [str(p) for folder in ("nexus_agent", "nexus_desktop", "nexus_service")
                 for p in (source / folder).rglob("*.py") if ".capitalize()" in p.read_text(encoding="utf-8")]
    assert offenders == []


# ---- 0.40.1: objetivo de FPS con interruptor, el número como límite real y V-Sync coherente en AUTO

def at_144(service):
    service._graphics._display = lambda: {**DISPLAY, "refresh_hz": 144}


def limit_row(plan):
    return by_name(plan)[(optimizer.FILE, "Límite de FPS")]


def limit_change(service, mode="balanced"):
    return next((c for c in service._graphics.plan("steam-9", mode)["changes"] if c["key"] == "FrameRateLimit"), None)


def test_the_fps_target_switch_is_on_for_whoever_already_used_the_app_and_off_asks_for_no_limit(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path)
    at_144(service)
    plan = service.optimize_plan("steam-9", "balanced")
    assert plan["fps_target_enabled"] is True and "fps_target_enabled" not in service._changes("steam-9")
    assert limit_row(plan)["changes"] and limit_row(plan)["recommended"] == "144.000000"   # como en la 0.40.0
    # apagado: no sale ningún cambio de FrameRateLimit, con número guardado o sin él
    off = service.set_fps_target("steam-9", 90, enabled=False)
    assert off["fps_target_enabled"] is False and off["fps_target"] == 90
    assert service._changes("steam-9")["fps_target_enabled"] is False
    for mode in ("auto", "balanced", "ultra", "max_fps"):
        assert limit_change(service, mode) is None
    row = limit_row(service.optimize_plan("steam-9", "balanced"))
    assert row["changes"] is False and row["recommended"] == row["current"] == "0.000000"
    assert service.optimize_apply("steam-9", "balanced")["problems"] == []
    assert "FrameRateLimit=0.000000" in ini.read_text()                 # se queda el que tenía el juego
    service.optimize_restore("steam-9")
    # encenderlo de nuevo conserva el número
    assert service.set_fps_target("steam-9", 90, enabled=True)["fps_target_enabled"] is True
    assert limit_change(service)["target"] == "90.000000"


def test_the_fps_target_number_is_the_real_limit_written_to_the_game(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path)
    at_144(service)
    service.set_fps_target("steam-9", 90)
    change = limit_change(service)
    assert change["target"] == "90.000000" and "Tu objetivo de FPS" in change["reason"]
    plan = service.optimize_plan("steam-9", "balanced")
    assert limit_row(plan)["recommended"] == "90.000000" and not any("V-Sync" in n for n in plan["notes"])
    service.optimize_apply("steam-9", "balanced")
    assert "FrameRateLimit=90.000000" in ini.read_text() and "bUseVSync=True" in ini.read_text()
    service.optimize_restore("steam-9")
    # sin número: los Hz de la pantalla, y el motivo lo dice
    service.set_fps_target("steam-9", None)
    change = limit_change(service)
    assert change["target"] == "144.000000" and "144 Hz de la pantalla" in change["reason"]


def test_a_target_above_the_screen_is_capped_by_vsync_and_says_so(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path)
    at_144(service)
    service.set_fps_target("steam-9", 200)
    plan = service.optimize_plan("steam-9", "balanced")
    assert limit_row(plan)["recommended"] == "144.000000"
    assert [n for n in plan["notes"] if "Con V-Sync el juego no pasa de 144 Hz" in n and "200" in n]
    assert "V-Sync" in limit_change(service)["reason"]
    service.optimize_apply("steam-9", "balanced")
    assert "FrameRateLimit=144.000000" in ini.read_text()


def test_auto_ai_does_not_keep_lowering_quality_for_a_target_vsync_cannot_reach(tmp_path):
    from test_ue_exe import exe_of, fill_exe

    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    service._fps_target = lambda: 144.0                      # pantalla de 144 Hz
    path = ini.parent / "Engine.ini"
    service.set_fps_target("steam-9", 200)
    history.extend(samples(15, 144.0, datetime.now(timezone.utc) - timedelta(seconds=900)))
    done = service.auto_game("steam-9")["explore"]
    # al llegar a 144 no prueba nada más, y dice por qué
    assert done["started"] is None and "no pasa de los 144 Hz" in done["message"] and not path.exists()
    # con el objetivo apagado, la referencia para parar vuelven a ser los Hz de la pantalla
    service.set_fps_target("steam-9", 200, enabled=False)
    off = service.auto_game("steam-9")["explore"]
    assert off["started"] is None and "pantalla de 144 Hz" in off["message"] and not path.exists()
    # MAX FPS no usa objetivo: sigue buscando, como en la 0.40.0
    more = service.auto_game("steam-9", "max_fps")["explore"]
    assert more["started"]["cvar"] == "gq.ShadowQualityLevel" and "Objetivo MAX FPS" in more["message"]


def test_auto_ai_still_explores_below_a_capped_target_and_with_the_switch_off(tmp_path):
    from test_ue_exe import exe_of, fill_exe

    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    service._fps_target = lambda: 144.0
    service.set_fps_target("steam-9", 200, enabled=False)
    history.extend(samples(15, 100.0, datetime.now(timezone.utc) - timedelta(seconds=900)))
    started = service.auto_game("steam-9")["explore"]
    assert started["started"]["cvar"] == "gq.ShadowQualityLevel" and "objetivo 144" in started["message"]


def gpu_limited(service, vsync_value, vsync_text):
    """Informe de un juego al que limita la gráfica, con un controlador NVIDIA que enseña su V-Sync."""
    report = service.analyze("steam-9")
    report["diagnosis"] = {"available": True, "limited_by": "tarjeta gráfica"}
    report["methods"]["nvidia"]["settings"] = [
        {"key": "vsync", "label": "Sincronización vertical", "category": "Sincronización vertical",
         "value": vsync_value, "text": vsync_text},
        {"key": "power_mode", "label": "Modo de control de energía", "category": "Energía", "value": 5,
         "text": "Normal (óptimo)"}]
    return report


def test_auto_with_the_gpu_as_the_limit_does_not_force_vsync_off_in_the_driver(tmp_path):
    service, _, _, _, _, _ = setup(tmp_path)
    report = gpu_limited(service, optimizer.VSYNC_APP, "La decide el juego")
    auto = by_name(optimizer.build(report, service._graphics.plan("steam-9", "auto"), "", "auto", "AUTO AI"))
    vsync = auto[(optimizer.NVIDIA, "Sincronización vertical")]
    assert (vsync["recommended"], vsync["changes"], vsync["nvidia"]["value"]) == ("La decide el juego", False, optimizer.VSYNC_APP)
    # lo demás de MAX FPS del controlador se queda igual
    assert auto[(optimizer.NVIDIA, "Modo de control de energía")]["recommended"] == "Máximo rendimiento"
    # y es coherente con el archivo del juego, donde AUTO deja V-Sync activado
    assert "bUseVSync=False" not in str(service._graphics.plan("steam-9", "auto")["changes"])
    # un controlador que la tenía apagada vuelve a «la decide el juego»
    forced = by_name(optimizer.build(gpu_limited(service, optimizer.VSYNC_OFF, "Desactivada"), None, "", "auto", "AUTO AI"))
    assert forced[(optimizer.NVIDIA, "Sincronización vertical")]["nvidia"]["value"] == optimizer.VSYNC_APP
    # AMD e Intel: lo mismo, y el resto de sus ajustes de MAX FPS no cambia
    assert optimizer.driver_targets("AMD", "auto", "max_fps") == {"anti_lag": 1, "chill": 0, "vsync": 1}
    assert optimizer.driver_targets("Intel", "auto", "max_fps") == {"low_latency": 1, "sync_mode": 1, "endurance_gaming": 0}
    assert optimizer.driver_targets("NVIDIA", "auto", "balanced") == optimizer.NVIDIA_TARGETS["balanced"]
    for vendor, key in (("AMD", "vsync"), ("Intel", "sync_mode")):
        gpu = {"vendor": vendor, "available": True, "settings": [
            {"key": key, "label": "V-Sync", "category": "Sincronización vertical", "supported": True, "writable": True,
             "value": 0 if vendor == "AMD" else 2, "text": "Apagada",
             "options": [[0 if vendor == "AMD" else 2, "Apagada"], [1, "La decide el juego"]]}]}
        rows, _ = optimizer.driver_rows({"methods": {"gpu_driver": gpu}, "can_write_gpu_driver": True}, "max_fps", "auto")
        assert [(r["recommended"], r["driver"]["value"], r["changes"]) for r in rows] == [("La decide el juego", 1, True)]
        rows, _ = optimizer.driver_rows({"methods": {"gpu_driver": gpu}, "can_write_gpu_driver": True}, "max_fps", "max_fps")
        assert [(r["recommended"], r["changes"]) for r in rows] == [("Apagada", False)]       # MAX FPS: como estaba


def test_max_fps_chosen_by_the_person_is_the_same_as_in_0_40_0(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path)
    at_144(service)
    service.set_fps_target("steam-9", 90)                    # en MAX FPS el objetivo no se usa
    changes = {c["key"]: c["target"] for c in service._graphics.plan("steam-9", "max_fps")["changes"]}
    assert changes["bUseVSync"] == "False" and "FrameRateLimit" not in changes      # el juego ya estaba sin límite (0)
    ini.write_text(ini.read_text().replace("FrameRateLimit=0.000000", "FrameRateLimit=60.000000"))
    assert limit_change(service, "max_fps")["target"] == "0.000000"
    # el controlador: V-Sync apagada en los tres fabricantes, como antes
    assert optimizer.driver_targets("NVIDIA", "max_fps", "max_fps") == optimizer.NVIDIA_TARGETS["max_fps"]
    assert optimizer.NVIDIA_TARGETS["max_fps"]["vsync"] == optimizer.VSYNC_OFF
    assert optimizer.driver_targets("AMD", "max_fps", "max_fps") == {"anti_lag": 1, "chill": 0, "vsync": 0}
    assert optimizer.driver_targets("Intel", "max_fps", "max_fps") == {"low_latency": 1, "sync_mode": 2, "endurance_gaming": 0}
    report = gpu_limited(service, optimizer.VSYNC_APP, "La decide el juego")
    fast = by_name(optimizer.build(report, None, "", "max_fps", "MAX FPS"))
    assert fast[(optimizer.NVIDIA, "Sincronización vertical")]["recommended"] == "Desactivada"


def test_the_fps_target_api_takes_the_switch_and_defaults_to_on(tmp_path):
    service, _, _, _, _, _ = setup(tmp_path)
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    url = "/api/v1/game_config/games/steam-9/fps-target"
    off = client.post(url, json={"fps": 90, "enabled": False}).json()
    assert (off["fps_target"], off["fps_target_enabled"]) == (90, False)
    on = client.post(url, json={"fps": 90}).json()                       # sin el campo: encendido, como la 0.40.0
    assert (on["fps_target"], on["fps_target_enabled"]) == (90, True)
    assert client.post(url, json={"fps": None, "enabled": False}).json()["fps_target"] is None
    assert client.get("/api/v1/game_config/games/steam-9/optimize").json()["fps_target_enabled"] is False


def test_library_status_uses_last_analysis_and_never_scans(tmp_path, monkeypatch):
    service, _, _, _, _, _ = setup(tmp_path)
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    url = "/api/v1/game_config/games/steam-9/library-status"
    assert client.get(url).json()["file_state"] is None
    service.set_fps_target("steam-9", 90)
    monkeypatch.setattr(service, "analyze", lambda *a, **kw: pytest.fail("unexpected scan"))
    assert client.get(url).json() == {"fps_target": 90, "fps_target_enabled": True, "file_state": "MODIFICABLE"}
    report = service._report_path("steam-9")
    report.parent.mkdir(exist_ok=True, parents=True)
    report.write_text('{"methods":{"game_files":{"state":"BLOQUEADO"}}}', encoding="utf-8")
    assert client.get(url).json()["file_state"] == "BLOQUEADO"
    service._save_changes("steam-9", {"fps_target": 90, "fps_target_enabled": False})
    assert client.get(url).json() == {"fps_target": None, "fps_target_enabled": False, "file_state": "BLOQUEADO"}
    assert client.get(url.replace("steam-9", "other")).status_code >= 400
