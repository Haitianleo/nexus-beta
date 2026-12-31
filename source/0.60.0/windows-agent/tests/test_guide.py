"""Guía de ajustes: cada ajuste por separado, medido frente a una referencia, devuelto a como
estaba, y aplicado solo si la persona lo elige."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from nexus_agent.api.app import create_app
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules.game_config import ConfigError, GameConfigModule, engine_ini, guide, verifier
from nexus_agent.modules.security_core.policy import required_scope

from test_game_config_phase2 import samples, world
from test_game_optimize import setup
from test_ue_exe import exe_of, fill_exe

INI2 = ("[ScalabilityGroups]\nsg.ShadowQuality=3\nsg.GlobalIlluminationQuality=3\nsg.ReflectionQuality=0\n"
        "sg.TextureQuality=2\n\n[/Script/MyGame.Settings]\nResolutionSizeX=1920\nbUseVSync=True\n"
        "FrameRateLimit=0.000000\n")


def play(history, fps, seconds_from_now, count=15):
    history.extend(samples(count, fps, datetime.now(timezone.utc) + timedelta(seconds=seconds_from_now)))


def noisy(history, low, high, seconds_from_now, count=8):
    rows = samples(count, low, datetime.now(timezone.utc) + timedelta(seconds=seconds_from_now))
    for index, row in enumerate(rows):
        row["fps"] = high if index % 2 else low
    history.extend(rows)


def steps(service):
    return {s["id"]: s for s in service.guide_status("steam-9")["guide"]["steps"]}


def test_impact_says_gain_no_effect_or_unclear_and_never_guesses():
    start = datetime.now(timezone.utc)
    ref = verifier.fps_stats(samples(30, 60.0, start))
    gain = verifier.impact(ref, verifier.fps_stats(samples(10, 70.0, start), minimum=6))
    assert (gain["verdict"], gain["fps_delta"], gain["fps_pct"]) == ("MEJORA", 10.0, 16.7)
    assert gain["low_delta"] == 8.0                                    # 1 % más bajo: 48 → 56
    assert verifier.impact(ref, verifier.fps_stats(samples(10, 60.5, start), minimum=6))["verdict"] == "SIN_EFECTO"
    assert verifier.impact(ref, verifier.fps_stats(samples(10, 52.0, start), minimum=6))["verdict"] == "EMPEORA"
    wild = [dict(r, fps=40.0 if i % 2 else 85.0) for i, r in enumerate(samples(8, 60.0, start))]
    assert verifier.impact(ref, verifier.fps_stats(wild, minimum=6))["verdict"] == "DUDOSO"
    short = verifier.impact(ref, verifier.fps_stats(samples(3, 90.0, start), minimum=6))
    assert short["verdict"] == "DUDOSO" and short["fps_delta"] is None


def test_the_guide_measures_each_setting_alone_puts_it_back_and_applies_only_what_you_choose(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path)
    ini.write_text(INI2)
    before = service.guide_status("steam-9")
    assert before["available"] and not before["active"]
    assert before["names"] == ["Sombras", "Iluminación global"] and before["skipped"] == ["Reflejos"]   # ya en Bajo

    library.open = True
    with pytest.raises(ConfigError, match="Cierra"):
        service.guide_start("steam-9")
    library.open = False
    started = service.guide_start("steam-9")
    assert started["active"] and started["guide"]["phase"] == guide.REFERENCE and "referencia" in started["message"]
    assert ini.read_text() == INI2                                     # la referencia se juega sin cambios
    # mientras tanto AUTO AI espera y nada más escribe en el juego
    with pytest.raises(ConfigError, match="guía"):
        service.optimize_apply("steam-9", "max_fps")
    assert "guía" in service.auto_game("steam-9")["skipped"] and ini.read_text() == INI2

    play(history, 60.0, 5)                                              # partida de referencia
    service.on_game_closed("steam-9")
    status = service.guide_status("steam-9")
    assert status["guide"]["reference"]["fps_avg"] == 60.0 and status["guide"]["phase"] == guide.TESTING
    assert "sg.ShadowQuality=2" in ini.read_text() and "sg.GlobalIlluminationQuality=3" in ini.read_text()
    assert "Sombras, Épico → Alto" in status["message"]

    play(history, 70.0, 200)                                            # con sombras en Alto
    service.on_game_closed("steam-9")
    shadows = steps(service)["sg.shadowquality"]
    assert shadows["status"] == guide.MEASURED and shadows["result"]["verdict"] == "MEJORA"
    assert shadows["result"]["fps_delta"] == 10.0 and shadows["accepted"] is True
    text = ini.read_text()                                              # vuelve a como estaba y empieza la siguiente
    assert "sg.ShadowQuality=3" in text and "sg.GlobalIlluminationQuality=2" in text

    play(history, 60.4, 400)                                            # iluminación en Alto: no se nota
    service.on_game_closed("steam-9")
    status = service.guide_status("steam-9")
    assert status["guide"]["phase"] == guide.FINISHED and not status["active"]
    assert steps(service)["sg.globalilluminationquality"]["result"]["verdict"] == "SIN_EFECTO"
    assert ini.read_text() == INI2                                      # nada quedó cambiado sin pedirlo

    events = service.events()
    assert any("Sombras: Épico → Alto, +10.0 FPS de media (mejora clara)." in e["text"] for e in events)

    with pytest.raises(ConfigError, match="Marca"):
        service.guide_apply("steam-9", ["sg.reflectionquality"])
    applied = service.guide_apply("steam-9", ["sg.shadowquality"])     # solo lo que la persona marca
    assert applied["applied"] == ["Sombras: Épico → Alto"] and applied["problems"] == []
    text = ini.read_text()
    assert "sg.ShadowQuality=2" in text and "sg.GlobalIlluminationQuality=3" in text
    assert steps(service)["sg.shadowquality"]["status"] == guide.APPLIED
    service.optimize_restore("steam-9")                                 # «Restaurar todo» lo deshace
    assert ini.read_text() == INI2 and service.guide_status("steam-9")["guide"] is None


def test_when_the_game_puts_its_file_back_the_guide_switches_to_engine_ini_and_remembers(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path)
    ini.write_text(INI2)
    engine = ini.parent / "Engine.ini"
    service.guide_start("steam-9")
    play(history, 60.0, 5)                                              # referencia
    service.on_game_closed("steam-9")
    assert "sg.ShadowQuality=2" in ini.read_text()
    ini.write_text(INI2)                                                # el juego lo devuelve a su valor al salir
    play(history, 75.0, 200)
    service.on_game_closed("steam-9")
    # esa prueba no cuenta, y la guía no gasta más partidas con el archivo: sigue por Engine.ini
    status = service.guide_status("steam-9")
    shadows = steps(service)["sg.shadowquality"]
    assert status["guide"]["route"] == guide.ENGINE and shadows["kind"] == guide.ENGINE and shadows["group"]
    assert shadows["status"] == guide.IN_TEST and shadows["file_rejected"] and "result" not in shadows
    assert ini.read_text() == INI2 and engine_ini.read(engine) == {"sg.shadowquality": "2"}
    assert steps(service)["sg.globalilluminationquality"]["kind"] == guide.ENGINE
    events = " ".join(e["text"] for e in service.events())
    assert "no aceptó el cambio" in events and "por Engine.ini" in events

    play(history, 70.0, 400)                                            # sombras en Alto, por Engine.ini
    service.on_game_closed("steam-9")
    shadows = steps(service)["sg.shadowquality"]
    assert shadows["status"] == guide.MEASURED and shadows["result"]["verdict"] == "MEJORA"
    assert shadows["accepted"] is None                                  # el juego no lo deja escrito: vale la medición
    assert engine_ini.read(engine) == {"sg.globalilluminationquality": "2"} and ini.read_text() == INI2
    play(history, 60.3, 600)
    service.on_game_closed("steam-9")
    assert service.guide_status("steam-9")["guide"]["phase"] == guide.FINISHED and not engine.exists()

    applied = service.guide_apply("steam-9", ["sg.shadowquality"])
    assert applied["applied"] == ["Sombras: Épico → Alto"] and engine_ini.read(engine) == {"sg.shadowquality": "2"}
    assert "manda sobre el menú" in applied["message"] and ini.read_text() == INI2
    # se recuerda: la próxima guía de este juego va directa por Engine.ini
    assert "devolvió a su valor" in service.knowledge.learned("steam-9")["guide_file_ignored"]
    service.optimize_restore("steam-9")
    assert not engine.exists() and ini.read_text() == INI2
    again = service.guide_status("steam-9")
    assert again["route"] == guide.ENGINE and again["names"] == ["Sombras", "Iluminación global"]


def test_unclear_results_get_one_more_session(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path)
    ini.write_text(INI2)
    service.guide_start("steam-9")
    play(history, 60.0, 5)
    service.on_game_closed("steam-9")
    noisy(history, 35.0, 85.0, 200)                                     # partida corta y muy irregular
    service.on_game_closed("steam-9")
    shadows = steps(service)["sg.shadowquality"]
    assert shadows["status"] == guide.IN_TEST and "todavía no es clara" in service.guide_status("steam-9")["message"]
    assert "sg.ShadowQuality=2" in ini.read_text()                      # la misma prueba sigue otra partida
    noisy(history, 35.0, 85.0, 400)
    service.on_game_closed("steam-9")
    shadows = steps(service)["sg.shadowquality"]
    assert shadows["status"] == guide.UNCLEAR and shadows["accepted"] is True
    text = ini.read_text()                                              # dudoso, devuelto, y sigue la siguiente
    assert "sg.ShadowQuality=3" in text and "sg.GlobalIlluminationQuality=2" in text


def test_a_rejection_after_an_accepted_setting_only_leaves_that_setting_out(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path)
    ini.write_text(INI2)
    service.guide_start("steam-9")
    play(history, 60.0, 5)
    service.on_game_closed("steam-9")
    play(history, 70.0, 200)                                            # sombras: el juego lo conserva
    service.on_game_closed("steam-9")
    assert "sg.GlobalIlluminationQuality=2" in ini.read_text()
    ini.write_text(INI2)                                                # pero la iluminación la devuelve
    play(history, 61.0, 400)
    service.on_game_closed("steam-9")
    done = steps(service)
    assert done["sg.shadowquality"]["status"] == guide.MEASURED
    assert done["sg.globalilluminationquality"]["status"] == guide.REJECTED     # no cuenta y no cambia de vía
    assert service.guide_status("steam-9")["guide"]["route"] == guide.FILE
    assert "guide_file_ignored" not in service.knowledge.learned("steam-9")


def test_without_another_route_the_guide_stops_at_the_first_rejection(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path, anticheat="Easy Anti-Cheat")
    ini.write_text(INI2)
    service.allow_file_writes("steam-9", True)                          # su archivo sí; Engine.ini no
    service.guide_start("steam-9")
    play(history, 60.0, 5)
    service.on_game_closed("steam-9")
    ini.write_text(INI2)
    play(history, 75.0, 200)
    service.on_game_closed("steam-9")
    status = service.guide_status("steam-9")
    assert status["guide"]["phase"] == guide.FINISHED and "se ha detenido" in status["message"]
    assert "permiso aparte para Engine.ini" in status["message"]
    assert steps(service)["sg.globalilluminationquality"]["status"] == guide.PENDING   # no se juega para nada
    assert ini.read_text() == INI2 and not (ini.parent / "Engine.ini").exists()
    assert not status["available"] and "permiso aparte para Engine.ini" in status["reason"]


def test_a_guide_the_game_rejected_with_an_older_version_is_remembered(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path)
    ini.write_text(INI2)
    changes = service._changes("steam-9")
    changes["guide"] = {"phase": guide.FINISHED, "route": guide.FILE, "steps": [
        {"id": "sg.shadowquality", "kind": guide.FILE, "name": "Sombras", "key": "sg.ShadowQuality",
         "target_text": "Alto", "status": guide.REJECTED, "accepted": False},
        {"id": "sg.globalilluminationquality", "kind": guide.FILE, "name": "Iluminación global",
         "key": "sg.GlobalIlluminationQuality", "target_text": "Alto", "status": guide.REJECTED, "accepted": False}]}
    service._save_changes("steam-9", changes)
    status = service.guide_status("steam-9")
    assert status["route"] == guide.ENGINE and status["names"] == ["Sombras", "Iluminación global"]
    assert "guía de ajustes" in service.knowledge.learned("steam-9")["guide_file_ignored"]


def test_stopping_the_guide_puts_back_what_was_on_trial_and_keeps_what_was_measured(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path)
    ini.write_text(INI2)
    service.guide_start("steam-9")
    play(history, 60.0, 5)
    service.on_game_closed("steam-9")
    play(history, 70.0, 200)
    service.on_game_closed("steam-9")
    assert "sg.GlobalIlluminationQuality=2" in ini.read_text()
    stopped = service.guide_stop("steam-9")
    assert stopped["guide"]["phase"] == guide.FINISHED and ini.read_text() == INI2
    assert steps(service)["sg.globalilluminationquality"]["status"] == guide.PENDING
    assert steps(service)["sg.shadowquality"]["status"] == guide.MEASURED
    with pytest.raises(ConfigError):
        service.guide_stop("steam-9")


def test_games_that_ignore_their_file_are_tested_through_engine_ini(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    service.knowledge.save("steam-9", {"engine_door": {"id": "system_settings"}, "file_ignored": "El juego pisa su archivo al arrancar."})
    path = ini.parent / "Engine.ini"
    # AUTO AI deja una prueba suya pendiente; la guía la retira para medir con una configuración fija
    play(history, 45.0, -900)
    assert service.auto_game("steam-9")["explore"]["started"]["cvar"] == "gq.ShadowQualityLevel"
    assert engine_ini.read(path) == {"gq.shadowqualitylevel": "1"}
    started = service.guide_start("steam-9")
    assert started["guide"]["route"] == guide.ENGINE and started["guide"]["withdrawn"] == ["gq.ShadowQualityLevel=1"]
    assert not path.exists() and started["names"] == ["Sombras", "Efectos", "Niebla volumétrica"]

    play(history, 50.0, 5)
    service.on_game_closed("steam-9")
    assert engine_ini.read(path) == {"gq.shadowqualitylevel": "2"}
    play(history, 58.0, 200)
    service.on_game_closed("steam-9")
    assert engine_ini.read(path) == {"gq.effectqualitylevel": "2"}       # sombras devuelta, efectos en prueba
    play(history, 50.2, 400)
    service.on_game_closed("steam-9")
    play(history, 51.0, 600)
    service.on_game_closed("steam-9")
    done = steps(service)
    assert [done[k]["result"]["verdict"] for k in ("gq.shadowqualitylevel", "gq.effectqualitylevel", "r.volumetricfog")] \
        == ["MEJORA", "SIN_EFECTO", "SIN_EFECTO"]
    assert done["gq.shadowqualitylevel"]["accepted"] is None             # el juego no lo deja escrito: no se sabe
    assert not path.exists()

    service.guide_apply("steam-9", ["gq.shadowqualitylevel"])
    assert engine_ini.read(path) == {"gq.shadowqualitylevel": "2"}
    assert service.engine_vars("steam-9")["pending"] == []               # AUTO AI no lo toma por una prueba suya
    assert service.guide_status("steam-9")["previous"] == []             # lo retirado nunca se midió: no se enseña
    service.optimize_restore("steam-9")
    assert not path.exists()


def test_what_auto_ai_already_measured_is_shown_next_to_the_guide():
    changes = {"engine_ini": {"items": {
        "raytracing_off": {"name": "Trazado de rayos", "checked": True, "accepted": True,
                           "fps_before": 67.4, "fps_after": 81.2, "fps_delta": 13.8},
        "try:gq.lightingqualitylevel": {"cvar": "gq.LightingQualityLevel", "value": "1", "test": True}}}}
    learned = {"engine_tests": [{"cvar": "gq.ShadowQualityLevel", "value": "1", "accepted": None,
                                 "fps_before": 81.4, "fps_after": 72.6, "fps_delta": -8.8}]}
    found = guide.previous_results(changes, learned)
    assert [(p["name"], p["fps_delta"]) for p in found] == [("Trazado de rayos", 13.8), ("Sombras", -8.8)]
    assert found[1]["change"] == "gq.ShadowQualityLevel=1"


def test_anticheat_without_permission_means_no_guide_and_the_api_asks_for_confirmation(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path, anticheat="Easy Anti-Cheat")
    status = service.guide_status("steam-9")
    assert not status["available"] and "permiso" in status["reason"]
    with pytest.raises(ConfigError, match="permiso"):
        service.guide_start("steam-9")
    service.allow_file_writes("steam-9", True)
    assert service.guide_status("steam-9")["available"]

    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    base = "/api/v1/game_config/games/steam-9/guide"
    assert client.get(base).json()["available"] is True
    assert client.post(base + "/start", json={}).status_code == 400
    assert client.post(base + "/start", json={"confirm": True}).json()["active"] is True
    stopped = client.post(base + "/stop").json()
    assert stopped["active"] is False and stopped["message"] == "Guía detenida."    # no había nada en prueba
    assert client.post(base + "/apply", json={"ids": ["sg.shadowquality"]}).status_code == 400
    assert client.post(base + "/apply", json={"ids": ["sg.shadowquality"], "confirm": True}).status_code == 409
    for path in ("/start", "/stop", "/apply"):
        assert required_scope("POST", base + path) == "graphics"
    assert required_scope("GET", base) == "monitor"
    allow = "/api/v1/game_config/games/steam-9/allow-engine-ini"
    assert client.post(allow, json={"allow": True}).status_code == 400          # hace falta confirmarlo
    assert client.post(allow, json={"allow": True, "confirm": True}).json()["engine_authorized"] is True
    assert client.post(allow, json={"allow": False}).json()["engine_authorized"] is False
    assert required_scope("POST", allow) == "graphics"


def test_the_engine_route_of_the_guide_needs_the_separate_engine_permission(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path, anticheat="Easy Anti-Cheat")
    fill_exe(exe_of(library))
    service.knowledge.save("steam-9", {"engine_door": {"id": "system_settings"}, "file_ignored": "El juego pisa su archivo al arrancar."})
    service.allow_file_writes("steam-9", True)
    status = service.guide_status("steam-9")
    assert not status["available"] and "permiso aparte para Engine.ini" in status["reason"]
    service.allow_engine_writes("steam-9", True)
    assert service.guide_start("steam-9")["guide"]["route"] == guide.ENGINE
    path = ini.parent / "Engine.ini"
    play(history, 50.0, 5)
    service.on_game_closed("steam-9")                                # referencia medida: primera prueba escrita
    assert engine_ini.read(path)
    service.allow_engine_writes("steam-9", False)                     # retirar el permiso detiene la guía
    assert not path.exists() and not service.guide_status("steam-9")["active"]


def test_plan_b_uses_the_games_own_definition_of_each_level(tmp_path):
    from test_ue_pak import make_pak
    service, ini, library, history, _, _ = setup(tmp_path)
    ini.write_text(INI2)
    scalability = ("[ShadowQuality@2]\nr.Shadow.MaxResolution=1024\nr.ShadowQuality=4\n\n"
                   "[GlobalIlluminationQuality@2]\nr.Lumen.ScreenProbeGather.DownsampleFactor=32\n")
    make_pak(library.game.install_dir / "MyGame" / "Content" / "Paks" / "pakchunk0-Windows.pak",
             {"MyGame/Config/DefaultScalability.ini": (scalability, False)})
    engine = ini.parent / "Engine.ini"
    service.guide_start("steam-9")
    play(history, 60.0, 5)
    service.on_game_closed("steam-9")
    ini.write_text(INI2)                                                # el juego devuelve su archivo
    play(history, 75.0, 200)
    service.on_game_closed("steam-9")
    shadows = steps(service)["sg.shadowquality"]
    # el nivel «Alto» de sombras se pone con las variables que el propio juego usa para ese nivel
    assert shadows["definition"] == {"count": 2, "own": True}
    assert engine_ini.read(engine) == {"sg.shadowquality": "2", "r.shadow.maxresolution": "1024", "r.shadowquality": "4"}
    play(history, 70.0, 400)
    service.on_game_closed("steam-9")
    assert engine_ini.read(engine) == {"sg.globalilluminationquality": "2",
                                       "r.lumen.screenprobegather.downsamplefactor": "32"}
    play(history, 60.3, 600)
    service.on_game_closed("steam-9")
    assert not engine.exists()                                          # al terminar no queda nada de la guía
    applied = service.guide_apply("steam-9", ["sg.shadowquality"])
    assert engine_ini.read(engine)["r.shadowquality"] == "4" and applied["applied"] == ["Sombras: Épico → Alto"]
    service.optimize_restore("steam-9")
    assert not engine.exists()


def test_forgetting_what_was_learned_lets_the_guide_start_from_scratch(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path)
    ini.write_text(INI2)
    service.knowledge.save("steam-9", {"guide_file_ignored": "Comprobado: el juego devolvió su archivo."})
    first = service.guide_status("steam-9")
    assert first["route"] == guide.ENGINE and first["learned"]
    service.guide_start("steam-9")
    with pytest.raises(ConfigError, match="Detén la guía"):
        service.guide_forget("steam-9")
    service.guide_stop("steam-9")
    again = service.guide_forget("steam-9")
    assert again["route"] == guide.FILE and not again["learned"] and service.knowledge.learned("steam-9") == {}
    assert len(list((service.knowledge.root / "olvidado").glob("*.json"))) == 1     # no se borra: queda apartado


def test_knowledge_of_mortal_shell_ii_comes_with_nexus(tmp_path):
    from nexus_agent.modules.game_config.knowledge import KnowledgeBase
    notes = KnowledgeBase(tmp_path).for_game("x", {"project": "MortalShell2"})["notes"]
    assert len(notes) == 3 and "Ray Reconstruction" in notes[0] and "solo lectura" in notes[1]
