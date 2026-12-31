"""Variables del motor leídas del ejecutable (solo lectura) y probadas una a una por Engine.ini."""

import hashlib
from datetime import datetime, timedelta, timezone

import pytest

from nexus_agent.modules.game_config import ConfigError, engine_ini, ue_exe
from nexus_agent.modules.security_core.policy import required_scope

from test_game_config_phase2 import INI, samples, world

NAMES = ["r.ScreenPercentage", "r.VolumetricFog", "r.Shadow.MaxResolution", "p.Chaos.Solver", "sg.ShadowQuality",
         "gq.ShadowQualityLevel", "gq.EffectQualityLevel", "gq.Ind.RayTracingQualityLevel", "zz.Suelto"]


def wide(text: str) -> bytes:
    return text.encode("utf-16-le") + b"\x00\x00"


def fill_exe(path, names=NAMES):
    junk = b"r.Ascii.NoCuenta\x00" + b"\x90" * 4096 + b"MZ" + "texto normal.con punto".encode("utf-16-le") + b"\x00\x00\x07\x07"
    path.write_bytes(junk + b"\x01\x02".join(wide(n) for n in names) + b"\xff" * (5_000_000 - 4096))
    return path


def exe_of(library):
    return library.game.install_dir / "MyGame" / "Binaries" / "Win64" / "MyGame-Win64-Shipping.exe"


def test_names_are_read_from_the_executable_without_touching_it(tmp_path):
    exe = fill_exe(tmp_path / "juego.exe")
    before = hashlib.sha256(exe.read_bytes()).hexdigest()
    names = ue_exe.scan(exe)
    assert set(NAMES) <= set(names) and "r.Ascii.NoCuenta" not in names
    assert hashlib.sha256(exe.read_bytes()).hexdigest() == before
    summary = ue_exe.summarize(names)
    # propias del juego: un prefijo que no es de Unreal y agrupa varias variables; «zz.Suelto» es ruido
    assert summary["custom"] == ["gq.EffectQualityLevel", "gq.Ind.RayTracingQualityLevel", "gq.ShadowQualityLevel"]
    assert "gq.ShadowQualityLevel" in summary["quality"]
    assert {t["cvar"] for t in summary["tunable"]} == {"r.ScreenPercentage", "r.VolumetricFog", "r.Shadow.MaxResolution"}


def test_a_variable_is_tested_alone_measured_and_remembered(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    found = service.research_scan("steam-9")["engine_vars"]
    assert found["available"] and found["total"] >= 8 and "gq.ShadowQualityLevel" in found["quality"]
    path = ini.parent / "Engine.ini"

    for cvar, value in (("r.NoExiste", "1"), ("r.VolumetricFog", "0; rm"), ("r.VolumetricFog", "abc")):
        with pytest.raises(ConfigError):
            service.engine_try("steam-9", cvar, value)
    library.open = True
    with pytest.raises(ConfigError, match="Cierra"):
        service.engine_try("steam-9", "r.VolumetricFog", "0")
    library.open = False
    assert not path.exists()

    history.extend(samples(15, 50.0, datetime.now(timezone.utc) - timedelta(minutes=10)))
    state = service.engine_try("steam-9", "r.volumetricfog", "0")             # se acepta sin distinguir mayúsculas
    assert engine_ini.read(path) == {"r.volumetricfog": "0"} and state["pending"] == [{"cvar": "r.VolumetricFog", "value": "0"}]
    assert ini.read_text() == INI
    with pytest.raises(ConfigError, match="Ya hay una variable"):             # una cada vez
        service.engine_try("steam-9", "r.ScreenPercentage", "75")

    history.extend(samples(15, 70.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    plan = service.optimize_plan("steam-9", "auto")                           # al volver, se mide
    assert "no se puede confirmar" in plan["engine_check"][0] and "70.0" in plan["engine_check"][0]
    test = service.engine_vars("steam-9")["tests"][0]
    assert (test["cvar"], test["accepted"], test["fps_delta"]) == ("r.VolumetricFog", None, 20.0)
    assert service.engine_vars("steam-9")["pending"] == []
    # sin confirmación del juego no cuenta como aceptado ni verificado, aunque suban los FPS
    assert plan["ladder"]["state"] == "APLICADO"

    service.optimize_restore("steam-9")
    assert not path.exists()


def test_a_variable_the_game_writes_back_can_be_confirmed(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library), NAMES + ["sg.TextureQuality"])
    service.research_scan("steam-9")
    history.extend(samples(15, 50.0, datetime.now(timezone.utc) - timedelta(minutes=10)))
    service.engine_try("steam-9", "sg.TextureQuality", "2")                  # el INI del juego ya dice 2
    history.extend(samples(15, 70.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    service.optimize_plan("steam-9", "auto")
    assert service.engine_vars("steam-9")["tests"][0]["accepted"] is True
    service.optimize_restore("steam-9")
    service.engine_try("steam-9", "sg.ShadowQuality", "1")                   # el INI del juego dice 3
    history.extend(samples(15, 70.0, datetime.now(timezone.utc) + timedelta(seconds=30)))
    service.optimize_plan("steam-9", "auto")
    assert service.engine_vars("steam-9")["tests"][-1]["accepted"] is False


def test_anticheat_games_need_a_separate_permission_for_engine_ini(tmp_path):
    service, ini, library, _, _, _ = world(tmp_path, anticheat="Easy Anti-Cheat")
    fill_exe(exe_of(library))
    service.research_scan("steam-9")
    path = ini.parent / "Engine.ini"
    with pytest.raises(ConfigError, match="permiso aparte para Engine.ini"):
        service.engine_try("steam-9", "r.VolumetricFog", "0")
    service.allow_file_writes("steam-9", True)                    # el permiso del archivo de ajustes no basta
    with pytest.raises(ConfigError, match="permiso aparte para Engine.ini"):
        service.engine_try("steam-9", "r.VolumetricFog", "0")
    found = service.engine_vars("steam-9")
    assert not found["can_write"] and "Engine.ini" in found["blocked"] and not path.exists()

    granted = service.allow_engine_writes("steam-9", True)         # el jugador acepta el riesgo
    assert granted["engine_authorized"] and service.engine_vars("steam-9")["can_write"]
    service.engine_try("steam-9", "r.VolumetricFog", "0")
    assert engine_ini.read(path) == {"r.volumetricfog": "0"}
    library.open = True                                            # con el juego abierto no se retira a medias
    with pytest.raises(ConfigError, match="Cierra"):
        service.allow_engine_writes("steam-9", False)
    library.open = False
    withdrawn = service.allow_engine_writes("steam-9", False)      # retirarlo devuelve el Engine.ini a como estaba
    assert withdrawn["restored"] and not path.exists() and service.engine_vars("steam-9")["blocked"]
    assert required_scope("POST", "/api/v1/game_config/games/steam-9/engine-var") == "graphics"
    assert required_scope("POST", "/api/v1/game_config/games/steam-9/allow-engine-ini") == "graphics"


def backdate(service, seconds):
    """La prueba se escribió «hace un rato»: así las muestras posteriores caben antes de ahora."""
    changes = service._changes("steam-9")
    changes["engine_ini"]["written_at"] = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
    service._save_changes("steam-9", changes)


def test_auto_ai_explores_alone_one_variable_per_session_and_keeps_only_what_helps(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    path = ini.parent / "Engine.ini"
    now = datetime.now(timezone.utc)

    first = service.auto_game("steam-9")                       # sin FPS medidos no se prueba nada a ciegas
    assert first["explore"]["started"] is None and "no hay FPS medidos" in first["explore"]["message"] and not path.exists()

    history.extend(samples(15, 45.0, now - timedelta(seconds=900)))
    one = service.auto_game("steam-9")                         # por debajo del objetivo: deja UNA en prueba
    assert one["explore"]["started"]["cvar"] == "gq.ShadowQualityLevel" and engine_ini.read(path) == {"gq.shadowqualitylevel": "1"}
    again = service.auto_game("steam-9")                       # sin jugar no se amontonan pruebas
    assert again["explore"]["started"] is None and "Pendiente de medir" in again["explore"]["message"]

    backdate(service, 300)
    history.extend(samples(15, 70.0, now - timedelta(seconds=200)))
    two = service.auto_game("steam-9")                         # subió los FPS: se queda, y prueba la siguiente
    assert any("Sombras (gq.ShadowQualityLevel=1) se queda" in d for d in two["explore"]["decisions"])
    assert two["explore"]["started"]["cvar"] == "gq.EffectQualityLevel"
    assert engine_ini.read(path) == {"gq.shadowqualitylevel": "1", "gq.effectqualitylevel": "1"}

    backdate(service, 100)
    history.extend(samples(15, 58.0, now - timedelta(seconds=95)))
    three = service.auto_game("steam-9")                       # no mejoró: se quita sola; el trazado de rayos no se toca
    assert any("Efectos (gq.EffectQualityLevel=1) se quita" in d for d in three["explore"]["decisions"])
    assert engine_ini.read(path) == {"gq.shadowqualitylevel": "1"}
    assert three["explore"]["started"] is None and "No quedan opciones" in three["explore"]["message"]
    assert [t["cvar"] for t in service.engine_vars("steam-9")["tests"]] == ["gq.ShadowQualityLevel", "gq.EffectQualityLevel"]

    history.extend(samples(60, 75.0, now - timedelta(seconds=4)))
    done = service.auto_game("steam-9")                        # objetivo alcanzado: no baja más calidad
    assert "Ya alcanzas el objetivo" in done["explore"]["message"] and done["explore"]["started"] is None

    service.optimize_restore("steam-9")
    assert not path.exists() and ini.read_text() == INI


def test_auto_ai_for_one_game_needs_confirmation(tmp_path):
    from fastapi.testclient import TestClient
    from nexus_agent.api.app import create_app
    from nexus_agent.core.module import ModuleRegistry
    from nexus_agent.modules.game_config import GameConfigModule

    service, *_ = world(tmp_path)
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    assert client.post("/api/v1/game_config/games/steam-9/auto", json={}).status_code == 400
    body = client.post("/api/v1/game_config/games/steam-9/auto", json={"confirm": True}).json()
    assert body["state"] and "explore" in body and body["research"]["complete"] is True
    assert required_scope("POST", "/api/v1/game_config/games/steam-9/auto") == "graphics"


def low_samples(count, fps, low, start):
    rows = samples(count, fps, start)
    for row in rows:
        row["fps_1pct_low"] = low
        row["_frames"] = {str(1000/low):2,str((200000/fps-2000/low)/198):198} if low else None
    return rows


def test_after_auto_ai_nexus_follows_alone_when_the_game_closes(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    path = ini.parent / "Engine.ini"
    now = datetime.now(timezone.utc)
    history.extend(samples(15, 45.0, now - timedelta(seconds=900)))
    assert service.on_game_closed("steam-9") is None and not path.exists()      # nadie pulsó AUTO AI: no se toca
    first = service.auto_game("steam-9")
    assert first["automatic"] is False and service.optimize_plan("steam-9")["auto_follow"] is True
    backdate(service, 300)
    history.extend(samples(15, 70.0, now - timedelta(seconds=200)))

    # el vigilante: se abre, se cierra, espera el margen y entonces actúa
    closed_at, clock = {}, 1000.0
    library.open = True
    was = service.follow_step(set(), closed_at, clock)
    library.open = False
    was = service.follow_step(was, closed_at, clock + 15)
    assert closed_at and service.optimize_plan("steam-9")["last_auto"]["automatic"] is False     # todavía no
    service.follow_step(was, closed_at, clock + 70)
    last = service.optimize_plan("steam-9")["last_auto"]
    assert last["automatic"] is True and not closed_at
    assert any("Sombras (gq.ShadowQualityLevel=1) se queda" in d for d in last["explore"]["decisions"])
    assert last["explore"]["started"]["cvar"] == "gq.EffectQualityLevel"        # y deja la siguiente sola

    service.optimize_restore("steam-9")                                          # restaurar detiene el seguimiento
    assert service.on_game_closed("steam-9") is None and not path.exists()
    assert service.optimize_plan("steam-9")["auto_follow"] is False


def test_stutter_counts_and_a_variable_that_removes_it_is_kept(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    now = datetime.now(timezone.utc)
    history.extend(low_samples(15, 75.0, 25.0, now - timedelta(seconds=900)))    # media de sobra, pero con tirones
    one = service.auto_game("steam-9")
    assert one["explore"]["started"]["cvar"] == "gq.ShadowQualityLevel" and "bajones" in one["explore"]["message"]
    backdate(service, 300)
    history.extend(low_samples(100, 75.0, 60.0, now - timedelta(seconds=250)))   # misma media, sin tirones
    two = service.auto_game("steam-9")
    assert any("menos bajones" in d for d in two["explore"]["decisions"])
    assert "estables" in two["explore"]["message"] and two["explore"]["started"] is None


def test_the_slider_sets_how_far_auto_ai_goes(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    path = ini.parent / "Engine.ini"
    history.extend(samples(15, 90.0, datetime.now(timezone.utc) - timedelta(seconds=900)))   # ya por encima del objetivo
    assert "Ya alcanzas" in service.auto_game("steam-9")["explore"]["message"] and not path.exists()
    quality = service.auto_game("steam-9", "ultra")
    assert "ULTRA QUALITY" in quality["explore"]["message"] and not path.exists()
    fast = service.auto_game("steam-9", "max_fps")                               # quiere más: sigue probando
    assert fast["explore"]["started"]["cvar"] == "gq.ShadowQualityLevel" and fast["goal_name"] == "MAX FPS"
    assert service.optimize_plan("steam-9")["auto_goal"] == "max_fps"
    with pytest.raises(ConfigError):
        service.auto_game("steam-9", "turbo")


def test_a_notice_is_written_only_when_nexus_changed_something_after_a_session(tmp_path):
    from nexus_desktop.notices import new_events

    from nexus_agent.modules.game_config import windows_prefs

    service, ini, library, history, _, registry = world(tmp_path)
    # Windows de mentira que sí refleja lo escrito (si no, «aplicaría» lo mismo cada vez)
    service._windows = lambda exes: windows_prefs.read(exes, reader=lambda: dict(registry), global_reader=lambda: [])
    fill_exe(exe_of(library))
    now = datetime.now(timezone.utc)
    history.extend(samples(15, 45.0, now - timedelta(seconds=900)))
    service.auto_game("steam-9")                                   # lo que pulsa la persona no genera aviso
    assert service.events() == []
    assert service.on_game_closed("steam-9")["explore"]["started"] is None and service.events() == []   # nada cambió
    backdate(service, 300)
    history.extend(samples(15, 70.0, now - timedelta(seconds=200)))
    service.on_game_closed("steam-9")
    (event,) = service.events()
    assert event["title"] == "NEXUS · My Game" and "se queda" in event["text"] and "En prueba" in event["text"]
    assert event["fps_gain"] == 25.0          # la subida medida: el aviso «AUTO AI optimizó…» solo sale con ella

    # la app de escritorio: al abrirse no repite avisos viejos; después avisa solo de lo nuevo
    fresh, seen = new_events(service.events(), None)
    assert fresh == [] and seen == event["id"]
    later = {**event, "id": "9999-01-01T00:00:00+00:00"}
    fresh, seen = new_events([event, later, {"id": 5}], seen)
    assert fresh == [later] and seen == later["id"]
    assert new_events([event], seen) == ([], seen)


def test_measured_results_are_announced_even_if_someone_looked_first(tmp_path):
    from nexus_agent.modules.game_config import windows_prefs

    service, ini, library, history, _, registry = world(tmp_path)
    service._windows = lambda exes: windows_prefs.read(exes, reader=lambda: dict(registry), global_reader=lambda: [])
    fill_exe(exe_of(library))
    now = datetime.now(timezone.utc)
    history.extend(samples(15, 45.0, now - timedelta(seconds=900)))
    service.auto_game("steam-9")                                   # deja gq.ShadowQualityLevel=1 en prueba
    backdate(service, 300)
    history.extend(samples(15, 70.0, now - timedelta(seconds=200)))
    service.optimize_plan("steam-9", "auto")                       # la pantalla abierta mide antes que el vigilante
    assert service.events() == []
    service.on_game_closed("steam-9")
    (event,) = service.events()
    assert "FPS: 45.0 antes, 70.0 después" in event["text"] and "se queda" in " ".join(event["lines"])
    service.on_game_closed("steam-9")                              # y no se repite el mismo resultado
    assert len(service.events()) == 1


def noisy(count, low, high, start):
    """FPS que suben y bajan mucho, como en una partida real con zonas distintas."""
    rows = samples(count, low, start)
    for i, row in enumerate(rows):
        row["fps"] = high if i % 2 else low
        row["_frames"] = samples(1,row["fps"],start)[0]["_frames"]
    return rows


def test_nexus_decides_when_the_data_is_clear_not_after_a_fixed_time():
    from nexus_agent.modules.game_config import verifier

    start = datetime.now(timezone.utc)
    steady = verifier.fps_stats(samples(30, 50.0, start))
    # medio minuto basta si la diferencia es enorme y estable
    assert verifier.compare(steady, verifier.fps_stats(samples(6, 80.0, start), minimum=6)) == verifier.RISES
    assert verifier.compare(steady, verifier.fps_stats(samples(6, 50.5, start), minimum=6)) == verifier.FLAT
    # con FPS muy variables, pocos datos no permiten decidir…
    wild = verifier.fps_stats(noisy(30, 30.0, 70.0, start))
    assert verifier.compare(wild, verifier.fps_stats(noisy(8, 36.0, 78.0, start), minimum=6)) == verifier.UNCLEAR
    # …y con muchos datos de lo mismo, sí
    assert verifier.compare(verifier.fps_stats(noisy(400, 30.0, 70.0, start)),
                            verifier.fps_stats(noisy(200, 36.0, 78.0, start), minimum=6)) == verifier.RISES
    assert verifier.compare(steady, verifier.fps_stats(samples(3, 90.0, start), minimum=6)) == verifier.UNCLEAR


def test_an_unclear_session_keeps_the_test_running_instead_of_guessing(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    path = ini.parent / "Engine.ini"
    now = datetime.now(timezone.utc)
    history.extend(noisy(120, 30.0, 60.0, now - timedelta(seconds=2000)))      # media 45, muy variable
    service.auto_game("steam-9")
    backdate(service, 600)
    history.extend(noisy(8, 40.0, 72.0, now - timedelta(seconds=500)))         # partida corta y ruidosa
    unclear = service.auto_game("steam-9")
    assert unclear["explore"]["decisions"] == [] and "todavía no es clara" in unclear["explore"]["message"]
    assert engine_ini.read(path) == {"gq.shadowqualitylevel": "1"}             # sigue en prueba, ni se quita ni se queda
    assert service.engine_vars("steam-9")["tests"] == []
    history.extend(dict(r, ts=(now - timedelta(seconds=440) + timedelta(seconds=2 * i)).isoformat())
                   for i, r in enumerate(noisy(200, 40.0, 72.0, now)))         # más juego: ya hay datos de sobra
    clear = service.auto_game("steam-9")
    assert any("Sombras (gq.ShadowQualityLevel=1) se queda" in d for d in clear["explore"]["decisions"])


def test_without_real_gameplay_auto_ai_asks_to_play_instead_of_talking_about_zero_samples(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    path = ini.parent / "Engine.ini"
    now = datetime.now(timezone.utc)
    history.extend(noisy(120, 30.0, 60.0, now - timedelta(seconds=2000)))
    service.auto_game("steam-9")
    backdate(service, 600)
    history.extend(dict(r, foreground=False) for r in noisy(20, 40.0, 72.0, now - timedelta(seconds=500)))  # solo Alt+Tab
    idle = service.auto_game("steam-9")["explore"]["message"]
    assert "juega una partida para que NEXUS pueda medir este cambio" in idle and "0 muestras" not in idle
    history.extend(noisy(3, 40.0, 72.0, now - timedelta(seconds=300)))                              # 15 s de juego
    short = service.auto_game("steam-9")["explore"]["message"]
    assert "la partida fue muy corta" in short and engine_ini.read(path) == {"gq.shadowqualitylevel": "1"}


def test_the_person_can_set_an_fps_target_instead_of_the_screen_refresh_rate(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    path = ini.parent / "Engine.ini"
    history.extend(samples(15, 90.0, datetime.now(timezone.utc) - timedelta(seconds=900)))
    plan = service.optimize_plan("steam-9")
    assert plan["fps_target"] is None and plan["fps_target_screen"] == 60
    # con 90 FPS y una pantalla de 60 Hz no hay nada que buscar…
    assert "Ya alcanzas el objetivo" in service.auto_game("steam-9")["explore"]["message"] and not path.exists()
    # …y pedir 120 en esa pantalla tampoco hace buscar (0.40.1): con V-Sync el juego no pasa de 60
    assert service.set_fps_target("steam-9", 120)["fps_target"] == 120
    capped = service.auto_game("steam-9")["explore"]
    assert capped["started"] is None and "no pasa de los 60 Hz" in capped["message"] and not path.exists()
    # …pero en una pantalla de 144 Hz, pedir 120 sí
    service._fps_target = lambda: 144.0
    wants_more = service.auto_game("steam-9")
    assert wants_more["explore"]["started"]["cvar"] == "gq.ShadowQualityLevel" and "objetivo 120" in wants_more["explore"]["message"]
    service.optimize_restore("steam-9")
    # y si pide menos de lo que ya tiene, se dice con su número
    service.set_fps_target("steam-9", 75)
    done = service.auto_game("steam-9")["explore"]
    assert done["started"] is None and "tu objetivo de 75 FPS" in done["message"]
    assert service.set_fps_target("steam-9", None)["fps_target"] is None            # quitarlo vuelve a la pantalla
    for wrong in (10, 9999):
        with pytest.raises(ConfigError, match="entre 30 y 500"):
            service.set_fps_target("steam-9", wrong)
    assert required_scope("POST", "/api/v1/game_config/games/steam-9/fps-target") == "graphics"


# ---- 0.43: más candidatos por Engine.ini cuando el juego ignora su archivo (p. ej. Phantom Blade Zero)

PBZ_LIKE = NAMES + ["r.Shadow.Virtual.ResolutionLodBiasDirectional", "r.Shadow.DistanceScale", "r.ContactShadows",
                    "r.VolumetricFog.GridPixelSize", "r.LightShaftQuality", "r.ViewDistanceScale",
                    "r.StaticMeshLODDistanceScale", "grass.densityScale", "foliage.LODDistanceScale",
                    "r.MotionBlurQuality", "r.BloomQuality", "r.SSR.Quality", "r.Lumen.Reflections.Allow",
                    "r.RayTracing.Shadows", "r.Lumen.HardwareRayTracing"]
GROUPS = {"Sombras", "Escala de resolución", "Niebla y volumétricos", "Distancia de dibujado", "Vegetación",
          "Posprocesado", "Reflejos"}


def test_the_wider_list_only_offers_what_the_executable_has_and_never_ray_tracing():
    assert {row[3] for row in ue_exe.EXPLORE} == GROUPS                       # los siete grupos pedidos
    assert all(ue_exe.VALUE.match(row[1]) for row in ue_exe.EXPLORE)
    assert not [row[0] for row in ue_exe.EXPLORE if "raytrac" in row[0].lower() or "hardware" in row[0].lower()]
    found = ue_exe.explore(PBZ_LIKE)
    assert {e["group"] for e in found} == GROUPS
    assert {e["cvar"] for e in found} <= set(PBZ_LIKE) and "foliage.DensityScale" not in {e["cvar"] for e in found}
    assert ue_exe.explore(["GRASS.DENSITYSCALE"])[0]["cvar"] == "GRASS.DENSITYSCALE"    # tal como lo escribe el juego
    assert ue_exe.explore(["r.NoExiste"]) == []
    # nombres que entiende cualquiera y un tipo de ajuste para «No tocar», también donde el nombre no lo dice
    from nexus_agent.modules.game_config import locks
    assert ue_exe.label("grass.densityScale") == "Densidad de la hierba"
    assert locks.category_of("grass.densityScale") == "Distancia de dibujado"
    assert locks.category_of("r.VolumetricFog.GridPixelSize") == "Efectos"
    assert locks.category_of("r.Shadow.DistanceScale") == "Sombras"
    # una escala al 80 % no son «dos niveles menos»: cuenta como una bajada moderada; apagar algo, como dos
    assert ue_exe.explore_drop("r.ViewDistanceScale", "0.8") == 1 and ue_exe.explore_drop("r.VolumetricFog", "0") == 2
    assert ue_exe.explore_drop("r.ViewDistanceScale", "0.1") is None           # otro valor: no es esta prueba


def ignored_world(tmp_path):
    service, ini, library, history, *_ = world(tmp_path)
    fill_exe(exe_of(library), PBZ_LIKE)
    service.knowledge.save("steam-9", {"engine_door": {"id": "system_settings"}, "file_ignored": "El juego pisa su archivo al arrancar."})
    return service, ini, library, history


def test_a_game_that_ignores_its_file_gets_candidates_from_the_seven_groups(tmp_path):
    service, ini, library, history = ignored_world(tmp_path)
    game = service._game("steam-9")
    got = service._candidates(game, service.report("steam-9"))
    names = [c[0] for c in got]
    assert names[:2] == ["gq.ShadowQualityLevel", "gq.EffectQualityLevel"]      # los niveles propios, primero
    assert set(names[2:]) == {e["cvar"] for e in ue_exe.explore(PBZ_LIKE)} and len(names) == len(set(names))
    assert ("r.ScreenPercentage", "85") in [(c[0], c[1]) for c in got]          # la escala, solo al 85 %
    assert not [n for n in names if "RayTracing" in n or "HardwareRayTracing" in n]
    service.set_locks("steam-9", ["Sombras", "Efectos"])                        # «No tocar» vale también aquí
    left = [c[0] for c in service._candidates(game, service.report("steam-9"))]
    assert left and not [n for n in left if "shadow" in n.lower() or "fog" in n.lower() or "bloom" in n.lower()]
    assert "grass.densityScale" in left and "r.SSR.Quality" in left
    # un juego que SÍ obedece su archivo no recibe esta lista (sus ajustes van por el archivo normal)
    other, _, lib2, *_ = world(tmp_path / "otro")
    fill_exe(exe_of(lib2), PBZ_LIKE)
    plain = [c[0] for c in other._candidates(other._game("steam-9"), other.report("steam-9"))]
    assert plain == ["gq.ShadowQualityLevel", "gq.EffectQualityLevel"]


def test_auto_ai_tries_them_one_per_session_keeps_what_helps_and_restores_exactly(tmp_path):
    service, ini, library, history = ignored_world(tmp_path)
    path = ini.parent / "Engine.ini"
    now = datetime.now(timezone.utc)
    # los dos niveles propios ya se midieron: ahora tocan las variables nuevas
    service.knowledge.save("steam-9", {"engine_door": {"id": "system_settings"}, "file_ignored": "El juego pisa su archivo al arrancar.", "engine_tests": [
        {"cvar": "gq.ShadowQualityLevel", "value": "1"}, {"cvar": "gq.EffectQualityLevel", "value": "1"}]})
    history.extend(samples(15, 45.0, now - timedelta(seconds=900)))
    one = service.auto_game("steam-9")
    started = one["explore"]["started"]
    assert started and started["cvar"] in {e["cvar"] for e in ue_exe.explore(PBZ_LIKE)}
    assert engine_ini.read(path) == {started["cvar"].lower(): started["value"]}             # UNA sola
    assert len(one["explore"]["order"]) >= 10                                               # y el resto, en cola

    library.open = True                                         # con el juego abierto no se escribe
    with pytest.raises(ConfigError, match="Cierra"):
        service.engine_try("steam-9", "r.BloomQuality", "2")
    library.open = False

    backdate(service, 300)
    history.extend(samples(15, 70.0, now - timedelta(seconds=200)))
    two = service.auto_game("steam-9")                          # subió los FPS: se queda y pasa a la siguiente
    assert any("se queda" in d for d in two["explore"]["decisions"])
    second = two["explore"]["started"]
    assert second and second["cvar"] != started["cvar"]
    assert engine_ini.read(path) == {started["cvar"].lower(): started["value"], second["cvar"].lower(): second["value"]}

    backdate(service, 100)
    history.extend(samples(15, 58.0, now - timedelta(seconds=95)))
    three = service.auto_game("steam-9")                        # no ayudó: se quita sola
    assert any("se quita" in d for d in three["explore"]["decisions"])
    assert second["cvar"].lower() not in engine_ini.read(path) and started["cvar"].lower() in engine_ini.read(path)
    tested = [t["cvar"] for t in service.engine_vars("steam-9")["tests"]]
    assert started["cvar"] in tested and second["cvar"] in tested                           # no se repiten

    service.optimize_restore("steam-9")
    assert not path.exists() and ini.read_text() == INI
