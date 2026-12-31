"""0.43 parte B: NEXUS escribe ajustes en juegos que no son de Unreal, por el mismo camino seguro.

Los archivos son muestras reconstruidas con la forma de los de varios motores (no copias reales).
"""

from datetime import datetime, timedelta, timezone

import pytest

from nexus_agent.core import readonly
from nexus_agent.core.audit import AuditLog
from nexus_agent.modules.game_config import ConfigError, GameConfigService, discovery, guide, scales

from test_game_config import FakeGame
from test_game_config_phase2 import FakeNvidia, Library, samples
from test_writers import FROMSOFT, FROSTBITE, RAGE

FROSTBITE_FULL = (FROSTBITE + b"GstRender.MeshQuality 2\r\nGstRender.EffectsQuality 1\r\nGstRender.LightingQuality 3\r\n"
                  b"GstRender.ResolutionScale 1.000000\r\nGstInput.MouseSensitivity 0.5\r\n")


def world(tmp_path, name, raw, anticheat=None):
    install = tmp_path / "install"
    install.mkdir(parents=True)
    (install / "juego.exe").write_bytes(b"MZ")
    home = tmp_path / "home"
    folder = home / "Documents" / "Mi Juego" / "settings"
    folder.mkdir(parents=True)
    path = folder / name
    path.write_bytes(raw)
    locations = discovery.Locations(home=home, env={"LOCALAPPDATA": str(home / "AppData" / "Local"),
                                                    "APPDATA": str(home / "AppData" / "Roaming")})
    library = Library(FakeGame("steam-7", "Mi Juego", install, anticheat))
    history = []
    service = GameConfigService(
        library, tmp_path / "data", history=lambda game_id: list(history), locations=locations, nvidia=FakeNvidia(),
        windows=lambda exes: {"available": True, "has_entry": False, "entry": None, "user_defaults": [],
                              "system": [], "note": ""},
        audit=AuditLog(tmp_path / "audit.jsonl"))
    service.set_config_file("steam-7", str(path))
    return service, path, library, history


def setting(service, key):
    return next(s for s in service.analyze("steam-7")["settings"] if s["key"] == key)


def test_frostbite_profile_numbers_get_a_scale_from_the_file_itself(tmp_path):
    service, path, _, _ = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    shadows = setting(service, "GstRender.ShadowQuality")
    assert shadows["format"] == "cfg" and shadows["state"] == "MODIFICABLE"
    assert shadows["scale"] == {"values": ["1", "2", "3", "4"], "source": scales.FILE}
    assert "reconocido en el propio archivo" in shadows["evidence"]
    scale = setting(service, "GstRender.ResolutionScale")
    assert scale["scale"] is None and scale["state"] == "DETECTADO"       # 1.000000 no dice qué más admite
    assert path.read_bytes() == FROSTBITE_FULL                              # mirar no cambia nada


def test_experiment_on_a_cfg_file_writes_one_value_with_backup_and_cancel_restores(tmp_path):
    service, path, library, _ = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    service.start_experiment("steam-7", "GstRender.ShadowQuality", "2")
    assert path.read_bytes() == FROSTBITE_FULL.replace(b"ShadowQuality 3", b"ShadowQuality 2")
    backup = tmp_path / "data" / "graphics" / "backups" / "steam-7" / "PROFSAVE_profile"
    assert backup.read_bytes() == FROSTBITE_FULL
    library.open = True
    with pytest.raises(ConfigError, match="está abierto"):
        service.cancel_experiment("steam-7")                               # con el juego abierto no se escribe
    library.open = False
    service.cancel_experiment("steam-7")
    assert path.read_bytes() == FROSTBITE_FULL


def test_values_outside_the_known_scale_are_never_written(tmp_path):
    service, path, library, _ = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    for bad in ("9", "0", "Low", "2.5"):
        with pytest.raises(ConfigError, match="no lo escribe"):
            service.start_experiment("steam-7", "GstRender.ShadowQuality", bad)
    with pytest.raises(ConfigError):
        service.start_experiment("steam-7", "GstRender.ResolutionScale", "0.5")   # sin escala conocida
    library.open = True
    with pytest.raises(ConfigError, match="está abierto"):
        service.start_experiment("steam-7", "GstRender.ShadowQuality", "2")
    assert path.read_bytes() == FROSTBITE_FULL


def test_game_that_puts_its_value_back_is_marked_menu_only(tmp_path):
    service, path, library, history = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    service.start_experiment("steam-7", "GstRender.ShadowQuality", "2")
    library.open = True
    history.extend(samples(15, 60.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    path.write_bytes(FROSTBITE_FULL)                                       # el juego pisa su archivo al salir
    library.open = False
    result = service.report("steam-7")["experiment"]
    assert result["result"] == "SOLO_MENU" and not result["kept"]
    assert setting(service, "GstRender.ShadowQuality")["state"] == "SOLO_MENU"
    with pytest.raises(ConfigError, match="ignora ese ajuste"):
        service.start_experiment("steam-7", "GstRender.ShadowQuality", "2")


def test_kept_value_with_measured_gain_becomes_verified(tmp_path):
    service, path, library, history = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    history.extend(samples(20, 50.0, datetime.now(timezone.utc) - timedelta(minutes=30)))
    service.start_experiment("steam-7", "GstRender.ShadowQuality", "2")
    library.open = True
    history.extend(samples(20, 62.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    library.open = False
    result = service.report("steam-7")["experiment"]
    assert result["result"] == "VERIFICADO" and result["kept"]
    assert setting(service, "GstRender.ShadowQuality")["state"] == "VERIFICADO"


def test_xml_word_levels_keep_the_games_own_spelling(tmp_path):
    service, path, _, _ = world(tmp_path, "GraphicsConfig.xml", FROMSOFT)
    shadows = setting(service, "ShadowQuality")
    assert shadows["format"] == "xml" and shadows["scale"]["values"] == ["LOW", "MEDIUM", "HIGH", "MAX"]
    service.start_experiment("steam-7", "ShadowQuality", "HIGH")
    assert path.read_bytes() == FROMSOFT.replace("<ShadowQuality>MAX<".encode("utf-16-le"),
                                                 "<ShadowQuality>HIGH<".encode("utf-16-le"))
    service.cancel_experiment("steam-7")
    assert path.read_bytes() == FROMSOFT

    service, path, _, _ = world(tmp_path / "otro", "system.xml", RAGE)  # noqa
    assert setting(service, "shadowQuality")["scale"]["values"] == [
        "kSettingLevel_Low", "kSettingLevel_Medium", "kSettingLevel_High"]   # «Ultra» no sale en otro ajuste de calidad


def test_anticheat_detected_on_the_pc_still_needs_the_existing_permission(tmp_path):
    service, path, _, _ = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL, anticheat="EA Javelin")
    assert setting(service, "GstRender.ShadowQuality")["state"] == "DETECTADO"
    with pytest.raises(ConfigError, match="EA Javelin"):
        service.start_experiment("steam-7", "GstRender.ShadowQuality", "2")
    assert path.read_bytes() == FROSTBITE_FULL
    service.start_experiment("steam-7", "GstRender.ShadowQuality", "2", anticheat_ack=True)
    assert path.read_bytes() != FROSTBITE_FULL


def test_guide_steps_come_from_known_scales_one_level_down(tmp_path):
    service, _, _, _ = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    steps, skipped = guide.file_steps(service.analyze("steam-7")["settings"])
    by_key = {s["key"]: s for s in steps}
    assert by_key["GstRender.ShadowQuality"]["before"] == "3" and by_key["GstRender.ShadowQuality"]["target"] == "2"
    assert by_key["GstRender.LightingQuality"]["target"] == "2" and steps[0]["category"] == "Sombras"
    assert "GstRender.TextureQuality" not in by_key and "GstRender.ResolutionScale" not in by_key
    assert "GstRender.EffectsQuality" not in by_key and skipped              # ya está al mínimo de la escala
    assert all(s["kind"] == guide.FILE and s["scale_source"] == scales.FILE for s in steps)


def test_watching_learns_what_the_player_changed_in_the_menu_and_only_that(tmp_path):
    raw = b"Gfx.FancyThing 2\r\nGfx.Other 7\r\nGame.PlayTime 100\r\n"
    service, path, _, _ = world(tmp_path, "settings.cfg", raw)
    assert service.knowledge.learned("steam-7").get("observed") is None      # la primera vez solo apunta cómo está
    path.write_bytes(raw.replace(b"FancyThing 2", b"FancyThing 0").replace(b"PlayTime 100", b"PlayTime 250"))
    service.analyze("steam-7")
    path.write_bytes(raw.replace(b"FancyThing 2", b"FancyThing 1"))
    report = service.analyze("steam-7")
    assert service.knowledge.learned("steam-7")["observed"] == {"Gfx.FancyThing": ["2", "0", "1"]}   # el contador no
    learned = next(s for s in report["settings"] if s["key"] == "Gfx.FancyThing")
    assert learned["scale"] == {"values": ["0", "1", "2"], "source": scales.LEARNED}
    assert learned["state"] == "MODIFICABLE" and "aprendido" in learned["evidence"]
    service.start_experiment("steam-7", "Gfx.FancyThing", "0")
    assert path.read_bytes() == raw.replace(b"FancyThing 2", b"FancyThing 0")


def test_watching_ignores_what_nexus_wrote_and_never_runs_inside_a_read(tmp_path):
    service, path, _, _ = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    service.start_experiment("steam-7", "GstRender.ShadowQuality", "2")
    service.analyze("steam-7")
    service.cancel_experiment("steam-7")
    service.analyze("steam-7")
    assert "observed" not in service.knowledge.learned("steam-7")            # lo cambió NEXUS, no la persona
    path.write_bytes(FROSTBITE_FULL.replace(b"MeshQuality 2", b"MeshQuality 4"))
    with readonly.reading():
        service.analyze("steam-7")
    assert "observed" not in service.knowledge.learned("steam-7") and readonly.ATTEMPTS == []
    service.analyze("steam-7")
    assert service.knowledge.learned("steam-7")["observed"] == {"GstRender.MeshQuality": ["2", "4"]}


def test_restore_all_puts_a_non_unreal_file_back_exactly(tmp_path):
    service, path, _, _ = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    service.start_experiment("steam-7", "GstRender.ShadowQuality", "2")
    rows = service.restore_all()
    assert rows[0]["problems"] == [] and path.read_bytes() == FROSTBITE_FULL


# ---- AUTO AI lo hace sola: escribe, espera a que el juego se abra y se cierre, relee y decide

def real_battlefield_profile():
    import os
    from pathlib import Path
    for sub in ("Documents", "OneDrive/Documents"):
        path = Path(os.path.expanduser("~")) / sub / "Battlefield 6" / "settings" / "steam" / "PROFSAVEbf6mp_profile"
        if path.is_file():
            return path.read_bytes()
    return None


PROFILES = [("muestra", FROSTBITE_FULL)] + ([("perfil real de este PC (copia)", real_battlefield_profile())]
                                             if real_battlefield_profile() else [])


SESSIONS = {"count": 0}


def play(service, library, history, fps, game_writes=None, path=None):
    """Una partida: el juego se abre, se miden FPS, puede reescribir su archivo, y se cierra. Cada partida
    va una hora después de la anterior, y la prueba pendiente se da por escrita justo antes."""
    SESSIONS["count"] += 1
    start = datetime.now(timezone.utc) - timedelta(days=5) + timedelta(hours=SESSIONS["count"])
    changes = service._changes("steam-7")
    if changes.get("experiment"):
        changes["experiment"]["written_at"] = (start - timedelta(seconds=5)).isoformat()
        service._save_changes("steam-7", changes)
    library.open = True
    history.extend(samples(130, fps, start))       # una partida de 13 minutos: la referencia siguiente es esta
    if game_writes is not None:
        path.write_bytes(game_writes(path.read_bytes()))
    library.open = False
    return service.on_game_closed("steam-7")


def value(path, key):
    from nexus_agent.modules.game_config import verifier
    return verifier.read_value(path, "", key)


@pytest.mark.parametrize("label,raw", PROFILES, ids=[p[0] for p in PROFILES])
def test_auto_ai_tests_one_setting_per_session_keeps_gains_and_undoes_the_rest(tmp_path, label, raw):
    service, path, library, history = world(tmp_path, "PROFSAVEbf6mp_profile", raw)
    history.extend(samples(30, 60.0, datetime.now(timezone.utc) - timedelta(days=9)))          # referencia: 60 FPS
    entry = service.auto_game("steam-7")
    assert entry["problems"] == []
    first = service._changes("steam-7")["experiment"]
    assert first and first["auto"] and path.read_bytes() != raw
    assert int(value(path, first["key"])) == int(first["before"]) - 1                           # un escalón menos
    backup = tmp_path / "data" / "graphics" / "backups" / "steam-7" / path.name
    assert backup.read_bytes() == raw

    play(service, library, history, 72.0)                       # el juego lo conserva y sube los FPS: se queda
    changes = service._changes("steam-7")
    assert changes["file_tests"]["done"][first["key"]] == "kept" and value(path, first["key"]) == first["target"]
    second = changes["experiment"]
    assert second and second["auto"] and second["key"] != first["key"]                           # y ya probó sola el siguiente

    play(service, library, history, 72.0)                       # conservado pero sin subir más: vuelve a como estaba
    changes = service._changes("steam-7")
    assert changes["file_tests"]["done"][second["key"]] == "reverted" and value(path, second["key"]) == second["before"]
    assert value(path, first["key"]) == first["target"]         # lo que sí sirvió sigue puesto

    rows = service.restore_all()
    assert rows[0]["problems"] == [] and path.read_bytes() == raw                                # idéntico, byte a byte
    assert not service._changes("steam-7").get("experiment") and not backup.exists()


@pytest.mark.parametrize("label,raw", PROFILES, ids=[p[0] for p in PROFILES])
def test_auto_ai_learns_alone_that_a_game_ignores_its_file_and_leaves_no_trace(tmp_path, label, raw):
    service, path, library, history = world(tmp_path, "PROFSAVEbf6mp_profile", raw)
    history.extend(samples(30, 60.0, datetime.now(timezone.utc) - timedelta(days=9)))
    service.auto_game("steam-7")
    first = service._changes("steam-7")["experiment"]["key"]
    play(service, library, history, 61.0, game_writes=lambda _: raw, path=path)     # el juego pisa su archivo al salir
    changes = service._changes("steam-7")
    assert changes["file_tests"]["done"][first] == "solo_menu"
    assert setting(service, first)["state"] == "SOLO_MENU"
    second = service._changes("steam-7")["experiment"]["key"]
    play(service, library, history, 61.0, game_writes=lambda _: raw, path=path)
    changes = service._changes("steam-7")
    assert changes["file_tests"]["done"][second] == "solo_menu" and not changes.get("experiment")
    assert "Ignora su archivo" in service.knowledge.learned("steam-7")["file_ignored"]
    assert path.read_bytes() == raw                                               # como lo dejó el juego
    assert not (tmp_path / "data" / "graphics" / "backups" / "steam-7" / path.name).exists()   # sin copia que pise nada
    play(service, library, history, 61.0)
    assert not service._changes("steam-7").get("experiment") and path.read_bytes() == raw      # no vuelve a escribir
    assert service.restore_all() == [] or path.read_bytes() == raw


def test_auto_ai_skips_silently_what_it_cannot_write_safely(tmp_path):
    raw = b"Gfx.ResolutionScale 1.000000\r\nGfx.Gamma 0.5\r\nGfx.Mystery abc\r\n"
    service, path, library, history = world(tmp_path, "settings.cfg", raw)
    entry = service.auto_game("steam-7")
    assert entry["problems"] == [] and path.read_bytes() == raw and not service._changes("steam-7").get("experiment")


def test_auto_ai_never_writes_the_file_of_a_game_with_anticheat_without_permission(tmp_path):
    service, path, library, history = world(tmp_path, "PROFSAVEbf6mp_profile", FROSTBITE_FULL, anticheat="EA Anti-Cheat")
    service.auto_game("steam-7")
    assert path.read_bytes() == FROSTBITE_FULL and not service._changes("steam-7").get("experiment")


def test_name_value_json_like_cyberpunk_is_written_and_restored_exactly(tmp_path):
    """Muestra RECONSTRUIDA con la forma del UserSettings.json de Cyberpunk 2077 (no es el archivo real)."""
    from test_writers import REDENGINE
    service, path, library, history = world(tmp_path, "UserSettings.json", REDENGINE)
    row = setting(service, "CascadedShadowsResolution")
    assert row["state"] == "MODIFICABLE" and row["category"] == "Sombras" and row["section"] == "data[1].options"
    assert row["scale"]["values"] == ["Low", "Medium", "High"]
    service.start_experiment("steam-7", "CascadedShadowsResolution", "Low")
    assert path.read_bytes() == REDENGINE.replace(b'"value": "Medium"', b'"value": "Low"')
    with pytest.raises(ConfigError):
        service.start_experiment("steam-7", "MaxDynamicShadows", "9")
    rows = service.restore_all()
    assert rows[0]["problems"] == [] and path.read_bytes() == REDENGINE


def test_the_beta_is_told_not_to_offer_the_file_permission_here(tmp_path):
    # Battlefield 6: no es de Unreal y lleva antitrampas. Escribir en su archivo solo está probado en simulado.
    service, path, library, history = world(tmp_path, "PROFSAVEbf6mp_profile", FROSTBITE_FULL, anticheat="EA Anti-Cheat")
    plan = service.optimize_plan(library.game.id)
    assert plan["file_permission_possible"] is False and plan["engine_ini_possible"] is False


def test_an_old_permission_does_not_open_the_file_of_a_non_unreal_game_with_anticheat(tmp_path):
    service, path, library, history = world(tmp_path, "PROFSAVEbf6mp_profile", FROSTBITE_FULL, anticheat="EA Anti-Cheat")
    with pytest.raises(ConfigError, match="todavía no está probado"):
        service.allow_file_writes("steam-7", True)                      # lo que puede pedir la Beta
    changes = service._changes("steam-7")
    changes["allow_settings_file"] = True                               # permiso dado en la 0.42
    service._save_changes("steam-7", changes)
    assert service.analyze("steam-7")["anticheat_authorized"] is False
    assert service.allow_file_writes("steam-7", True, untested=True)["anticheat_authorized"] is True    # la Dev
    assert service.allow_file_writes("steam-7", False)["anticheat_authorized"] is False


def test_the_guide_does_not_mention_a_permission_that_is_not_offered(tmp_path, monkeypatch):
    from nexus_agent.modules.game_config import guide
    service, path, library, history = world(tmp_path, "PROFSAVEbf6mp_profile", FROSTBITE_FULL, anticheat="EA Anti-Cheat")
    monkeypatch.setattr(guide, "external_steps", lambda report: [])        # sin nada que probar en el controlador
    reason = service.guide_status("steam-7")["reason"]
    assert "solo cambia el controlador de la gráfica y Windows" in reason and "permiso" not in reason
