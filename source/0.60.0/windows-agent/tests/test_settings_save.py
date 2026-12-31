"""Ajustes guardados en .sav: cualquier juego de Unreal, no solo Townfall.

La optimización escribe los grupos de calidad también en el guardado de ajustes del juego
(con copia, con el juego cerrado y comprobado al terminar la partida). Lo que no se entiende
queda «No reconocido» y nunca se toca.
"""

import os
import struct
from datetime import datetime, timedelta, timezone

import pytest

from nexus_agent.modules.game_config import ConfigError, optimizer, ue_save, ue_settings_save

from test_game_config_phase2 import INI, samples
from test_game_optimize import by_name, setup
from test_game_research import fstr, gvas, new_map

# Como el DisplaySettings.sav de SILENT HILL: Townfall: grupos de calidad como texto, con la escala del .ini.
DISPLAY = gvas(
    new_map("SavedBoolMap", "BoolProperty", [("r.raytracing.enable", b"\x01")]),
    new_map("SavedStringMap", "StrProperty", [("Upscaler", fstr("DLSS")), ("sg.ShadowQuality", fstr("3")),
                                              ("sg.TextureQuality", fstr("2")), ("sg.FogQuality", fstr("2"))]),
)


def put_save(tmp_path, content=DISPLAY, name="DisplaySettings.sav"):
    folder = tmp_path / "home" / "AppData" / "Local" / "MyGame" / "Saved" / "SaveGames"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(content)
    return path


def test_any_unreal_settings_save_is_recognized_by_its_quality_names():
    assert ue_settings_save.group_of("sg.ShadowQuality") == "sg.ShadowQuality"
    assert ue_settings_save.group_of("sg.FogQuality") == "sg.FogQuality"              # grupo propio del juego
    for name, group in (("ShadowsQuality", "sg.ShadowQuality"), ("Shadows", "sg.ShadowQuality"),
                        ("TextureQuality", "sg.TextureQuality"), ("Reflections", "sg.ReflectionQuality"),
                        ("GlobalIlluminationQuality", "sg.GlobalIlluminationQuality"), ("Lighting", "sg.GlobalIlluminationQuality"),
                        ("PostProcessingLevel", "sg.PostProcessQuality"), ("ViewDistance", "sg.ViewDistanceQuality"),
                        ("Foliage_Quality", "sg.FoliageQuality"), ("EffectsQuality", "sg.EffectsQuality")):
        assert ue_settings_save.group_of(name) == group, name
    for not_quality in ("Upscaler", "MasterVolume", "MouseSensitivity", "FrameRateLimit"):
        assert ue_settings_save.group_of(not_quality) is None
    # Otro juego con otros nombres: también es un guardado de ajustes
    other = gvas(new_map("Options", "IntProperty", [("Shadows", struct.pack("<i", 3)),
                                                   ("Textures", struct.pack("<i", 2))]))
    found = ue_settings_save.classify("GameOptions.sav", other)
    assert found["status"] == "settings" and set(found["groups"]) == {"sg.ShadowQuality", "sg.TextureQuality"}
    assert ue_settings_save.classify("DisplaySettings.sav", DISPLAY)["status"] == "settings"


def test_saved_games_and_odd_saves_are_never_taken_for_settings():
    assert ue_settings_save.classify("SaveGameSlot1.sav", DISPLAY)["status"] == "other"         # la partida
    assert ue_settings_save.classify("ProfileData.sav", DISPLAY)["status"] == "other"
    big = DISPLAY + b"\x00" * (200 * 1024)
    assert ue_settings_save.classify("Settings.sav", big)["status"] == "other"
    audio = gvas(new_map("SavedFloatMap", "FloatProperty", [("MasterVolume", struct.pack("<f", 1.0))]))
    assert ue_settings_save.classify("AudioSettings.sav", audio)["status"] == "other"
    # Como los .sav de Halloween: marca propia y contenido cifrado → «No reconocido», con el motivo
    encrypted = b"\x11\xf1\x20\xc1" + os.urandom(4000)
    found = ue_settings_save.classify("UserSettings-1.sav", encrypted)
    assert found["status"] == "unrecognized" and "cifrado o comprimido" in found["reason"]
    plain = b"MYSV" + b"Shadows=3;Textures=2;" * 20
    assert "formato propio" in ue_settings_save.classify("Options.sav", plain)["reason"]


def test_a_save_value_is_only_written_on_the_same_scale_and_size():
    text = {"type": "StrProperty", "value": "3"}
    assert ue_settings_save.writable_value(text, "1")
    assert not ue_settings_save.writable_value(text, "10")                           # cambiaría el tamaño
    assert not ue_settings_save.writable_value({"type": "StrProperty", "value": "High"}, "1")   # palabras: no se adivina
    assert not ue_settings_save.writable_value({"type": "FloatProperty", "value": "0.5"}, "1")  # otra escala
    assert ue_settings_save.writable_value({"type": "IntProperty", "value": "2"}, "0")


def test_optimize_writes_the_quality_groups_into_the_save_too_with_backup_and_restore(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path)
    save = put_save(tmp_path)
    put_save(tmp_path, DISPLAY, "SaveGameSlot1.sav")                 # la partida: nunca se toca
    slot = save.with_name("SaveGameSlot1.sav")
    plan = service.optimize_plan("steam-9", "max_fps")
    in_save = [r for r in plan["rows"] if (r.get("file") or {}).get("format") == "gvas"]
    assert {r["file"]["key"] for r in in_save} >= {"sg.ShadowQuality"}
    assert all(r["file"]["path"] == str(save) for r in in_save)
    assert "DisplaySettings.sav" in next(r for r in in_save if r["file"]["key"] == "sg.ShadowQuality")["note"]
    assert save.read_bytes() == DISPLAY                               # ver el plan no cambia nada

    library.open = True
    with_game_open = service.optimize_apply("steam-9", "max_fps")
    assert save.read_bytes() == DISPLAY and any("abierto" in p for p in with_game_open["problems"])
    library.open = False

    result = service.optimize_apply("steam-9", "max_fps")
    assert result["problems"] == []
    assert any("DisplaySettings.sav" in line for line in result["applied"])
    assert "sg.ShadowQuality=1" in ini.read_text()                                    # el .ini, como antes
    assert ue_save.get_value(save.read_bytes(), "SavedStringMap", "sg.ShadowQuality") == "1"   # y el .sav
    assert len(save.read_bytes()) == len(DISPLAY) and slot.read_bytes() == DISPLAY
    backup = tmp_path / "data" / "graphics" / "backups" / "steam-9" / "DisplaySettings.sav"
    assert backup.read_bytes() == DISPLAY                                             # copia del original

    restored = service.optimize_restore("steam-9")
    assert save.read_bytes() == DISPLAY and ini.read_text() == INI
    assert any("DisplaySettings.sav" in line for line in restored["restored"])


def test_after_playing_a_group_counts_as_kept_if_the_save_kept_it_even_if_the_ini_was_rewritten(tmp_path):
    service, ini, library, history, _, _ = setup(tmp_path)
    save = put_save(tmp_path)
    service.optimize_apply("steam-9", "max_fps")
    library.open = True
    history.extend(samples(15, 70.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    # El juego lee el .sav y vuelve a escribir su .ini al salir: aquí, con lo que dice el .sav (ya cambiado).
    library.open = False
    check = service.optimize_plan("steam-9", "max_fps")["batch_check"]
    assert check["state"] == "CONCLUIDO" and "sg.ShadowQuality" in check["kept"] and check["kept"].count("sg.ShadowQuality") == 1

    # Ahora el juego devuelve los dos sitios a su valor: eso sí es «solo desde el menú»
    service.optimize_restore("steam-9")
    history.clear()                                                   # otra partida, otra medición
    service.optimize_apply("steam-9", "max_fps")
    library.open = True
    history.extend(samples(15, 70.0, datetime.now(timezone.utc) + timedelta(seconds=10)))
    ini.write_text(ini.read_text().replace("sg.ShadowQuality=1", "sg.ShadowQuality=3"))
    reverted, _ = ue_save.set_value(save.read_bytes(), "SavedStringMap", "sg.ShadowQuality", "3")
    save.write_bytes(reverted)
    library.open = False
    check = service.optimize_plan("steam-9", "max_fps")["batch_check"]
    assert "sg.ShadowQuality" in check["lost"] and "sg.ShadowQuality" not in check["kept"]


def test_a_game_that_reverts_its_ini_still_gets_its_save_written(tmp_path):
    """Como Townfall: el juego devolvió las sombras del .ini (las lee de su .sav). El .sav se escribe igual."""
    service, ini, _, _, _, _ = setup(tmp_path)
    save = put_save(tmp_path)
    learned = service.knowledge.learned("steam-9")
    learned["menu_only"] = {"sg.ShadowQuality": "Probado: el juego devolvió su .ini a 3."}
    service.knowledge.save("steam-9", learned)
    plan = service.optimize_plan("steam-9", "max_fps")
    shadow = [r for r in plan["rows"] if (r.get("file") or {}).get("format") == "gvas"
              and r["file"]["key"] == "sg.ShadowQuality"]
    assert shadow and shadow[0]["status"] == optimizer.PENDING
    assert not [r for r in plan["rows"] if r["name"] == "Sombras" and r["status"] == optimizer.MANUAL]   # sin «hazlo en el juego»
    service.optimize_apply("steam-9", "max_fps")
    assert ue_save.get_value(save.read_bytes(), "SavedStringMap", "sg.ShadowQuality") == "1"
    # Si el juego también devuelve el .sav, eso se apunta aparte y entonces sí deja de escribirse.
    learned = service.knowledge.learned("steam-9")
    learned["menu_only_save"] = {"sg.ShadowQuality": "Probado: el juego devolvió su .sav a 3."}
    service.knowledge.save("steam-9", learned)
    service.optimize_restore("steam-9")
    again = service.optimize_plan("steam-9", "max_fps")
    assert not [r for r in again["rows"] if (r.get("file") or {}).get("key") == "sg.ShadowQuality"
                and r["changes"]]


def test_anticheat_game_save_is_a_settings_file_only_with_the_extended_permission(tmp_path):
    service, ini, library, _, _, _ = setup(tmp_path, anticheat="Easy Anti-Cheat")
    save = put_save(tmp_path)
    plan = service.optimize_plan("steam-9", "max_fps")
    assert not [r for r in plan["rows"] if (r.get("file") or {}).get("format") == "gvas"]
    service.optimize_apply("steam-9", "max_fps")
    assert save.read_bytes() == DISPLAY                               # sin permiso, no se toca
    service.allow_file_writes("steam-9", True)
    service.optimize_apply("steam-9", "max_fps")
    assert ue_save.get_value(save.read_bytes(), "SavedStringMap", "sg.ShadowQuality") == "1"
    done = service.allow_file_writes("steam-9", False)                # al retirarlo, vuelve a como estaba
    assert save.read_bytes() == DISPLAY and ini.read_text() == INI
    assert any("DisplaySettings.sav" in name for name in done["restored"])


def test_unrecognized_saves_are_shown_as_such_and_never_written(tmp_path):
    service, ini, _, _, _, _ = setup(tmp_path)
    encrypted = b"\x11\xf1\x20\xc1" + os.urandom(3000)
    odd = put_save(tmp_path, encrypted, "UserSettings-76561190000000000.sav")
    report = service.analyze("steam-9", rescan=True)
    shown = [f for f in report["config_files"] if f["path"] == str(odd)]
    assert shown and shown[0]["error"].startswith("No reconocido") and "cifrado" in shown[0]["error"]
    service.optimize_apply("steam-9", "max_fps")
    assert odd.read_bytes() == encrypted


def test_a_save_that_changed_into_something_else_is_left_alone(tmp_path):
    service, _, _, _, _, _ = setup(tmp_path)
    save = put_save(tmp_path)
    game = service._game("steam-9")
    rows = [{"file": {"path": str(save), "section": "SavedStringMap", "key": "sg.ShadowQuality", "before": "3",
                      "target": "1", "format": "gvas"}}]
    save.write_bytes(b"\x11\xf1\x20\xc1" + os.urandom(500))
    with pytest.raises(ConfigError, match="no parece un guardado de ajustes"):
        service._write_save_rows(game, rows)
