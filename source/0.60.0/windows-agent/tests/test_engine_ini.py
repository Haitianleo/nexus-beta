"""Variables del motor en el Engine.ini de usuario: escribir conservando lo demás, restaurar y comprobar."""

from datetime import datetime, timedelta, timezone

from nexus_agent.modules.game_config import engine_ini, optimizer

from test_game_config_phase2 import INI, samples, world

CVARS = {"r.RayTracing.ForceAllRayTracingEffects": "0", "r.Lumen.HardwareRayTracing": "0"}


def override(accept_value="2"):
    return {"id": "rt_off", "name": "Trazado de rayos", "category": "Ray tracing", "off_text": "Lo decide el juego",
            "on_text": "Apagado desde Engine.ini", "modes": ["auto", "max_fps"], "cvars": CVARS, "reason": "probado",
            "accept_when": {"file": "GameUserSettings.ini", "key": "sg.TextureQuality", "value": accept_value}}


def teach(service, accept_value="2"):
    service.knowledge.save("steam-9", {"engine_overrides": [override(accept_value)]})


def engine_row(plan):
    return next(r for r in plan["rows"] if r["method"] == optimizer.ENGINE)


def test_writing_keeps_everything_else_and_restoring_is_exact(tmp_path):
    path = tmp_path / "Engine.ini"
    saved = engine_ini.snapshot(path)
    engine_ini.write(path, CVARS)                                  # no existía: se crea
    assert engine_ini.has(path, CVARS) and "[SystemSettings]" in path.read_text()
    engine_ini.restore(saved)
    assert not path.exists()                                       # restaurar = que vuelva a no existir

    original = b"[Core.System]\r\nPaths=../x\r\n\r\n[SystemSettings]\r\nr.Fog=1\r\nr.lumen.hardwareraytracing=1\r\n\r\n[Otro]\r\nA=1\r\n"
    path.write_bytes(original)
    saved = engine_ini.snapshot(path)
    engine_ini.write(path, CVARS)
    values = engine_ini.read(path)
    assert values["r.fog"] == "1" and values["r.lumen.hardwareraytracing"] == "0" and engine_ini.has(path, CVARS)
    text = path.read_text()
    assert text.count("[SystemSettings]") == 1 and "Paths=../x" in text and "[Otro]" in text
    assert text.lower().count("r.lumen.hardwareraytracing") == 1   # se sustituye, no se duplica
    engine_ini.restore(saved)
    assert path.read_bytes() == original


def test_games_without_proven_overrides_get_no_engine_row(tmp_path):
    service, ini, *_ = world(tmp_path)
    plan = service.optimize_plan("steam-9", "max_fps")
    assert not [r for r in plan["rows"] if r["method"] == optimizer.ENGINE]
    assert not (ini.parent / "Engine.ini").exists()


def test_optimize_applies_checks_and_restores_the_engine_ini(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    teach(service)
    path = ini.parent / "Engine.ini"
    start = datetime.now(timezone.utc)
    history.extend(samples(15, 45.0, start - timedelta(minutes=10)))          # antes: 45 FPS

    plan = service.optimize_plan("steam-9", "max_fps")
    row = engine_row(plan)
    assert (row["current"], row["recommended"], row["status"]) == ("Lo decide el juego", "Apagado desde Engine.ini", optimizer.PENDING)
    assert row["internal"] and plan["by_method"][optimizer.ENGINE] == 1 and not path.exists()
    assert plan["ladder"]["state"] == "MODIFICABLE"

    library.open = True                                                        # abierto: no se toca
    blocked = service.optimize_apply("steam-9", "max_fps")
    assert not path.exists() and any("Engine.ini" in p for p in blocked["problems"])
    library.open = False

    applied = service.optimize_apply("steam-9", "max_fps")
    assert engine_ini.has(path, CVARS) and any("Engine.ini" in line for line in applied["applied"])
    assert engine_row(applied)["status"] == optimizer.OK and applied["ladder"]["state"] == "APLICADO"
    assert applied["can_restore"] and ini.read_text() == INI

    # se juega y se cierra: el archivo propio del juego dice que obedeció, y los FPS subieron
    history.extend(samples(15, 80.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    checked = service.optimize_plan("steam-9", "max_fps")
    assert engine_row(checked)["proof"] == "VERIFICADO" and "obedeció" in checked["engine_check"][0]
    assert [s["name"] for s in checked["ladder"]["steps"] if s["done"]][-1] in ("VERIFICADO", "OPTIMIZADO")

    # ULTRA no lo quiere: el archivo vuelve a su original (no existía)
    ultra = service.optimize_plan("steam-9", "ultra")
    assert engine_row(ultra)["status"] == optimizer.PENDING
    service.optimize_apply("steam-9", "ultra")
    assert not path.exists()

    service.optimize_apply("steam-9", "max_fps")
    assert path.exists()
    restored = service.optimize_restore("steam-9")
    assert "Engine.ini del juego" in restored["restored"] and not path.exists()


def test_a_game_that_ignores_its_engine_ini_is_not_counted_as_accepted(tmp_path):
    service, ini, _, history, _, _ = world(tmp_path)
    teach(service, accept_value="0")                               # el juego seguirá diciendo 2
    history.extend(samples(15, 45.0, datetime.now(timezone.utc) - timedelta(minutes=10)))
    service.optimize_apply("steam-9", "max_fps")
    history.extend(samples(15, 80.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    plan = service.optimize_plan("steam-9", "max_fps")
    assert engine_row(plan)["proof"] is None and "no obedeció" in plan["engine_check"][0]
    assert plan["ladder"]["state"] == "APLICADO"                   # aplicado, pero ni aceptado ni verificado


def test_an_existing_engine_ini_of_the_player_survives_apply_and_restore(tmp_path):
    service, ini, *_ = world(tmp_path)
    teach(service)
    path = ini.parent / "Engine.ini"
    original = b"[/Script/Engine.Player]\r\nConfiguredInternetSpeed=100000\r\n"
    path.write_bytes(original)
    service.optimize_apply("steam-9", "auto")
    assert engine_ini.has(path, CVARS) and b"ConfiguredInternetSpeed=100000" in path.read_bytes()
    service.optimize_restore("steam-9")
    assert path.read_bytes() == original


def test_anticheat_games_get_no_engine_ini_without_the_separate_permission(tmp_path):
    service, ini, library, _, _, _ = world(tmp_path)
    teach(service)
    path = ini.parent / "Engine.ini"
    service.optimize_apply("steam-9", "max_fps")                   # aplicado cuando no se sabía de antitrampas…
    assert engine_ini.has(path, CVARS)
    library.game._anticheat = "Easy Anti-Cheat"                     # …y el juego pasa a estar marcado (0.40, Fase 4)
    plan = service.optimize_plan("steam-9", "max_fps")              # no se deshace nada solo: se conserva y se avisa
    assert engine_ini.has(path, CVARS)
    assert not [r for r in plan["rows"] if r["method"] == optimizer.ENGINE]      # y nada nuevo por Engine.ini
    assert "Easy Anti-Cheat" in plan["anticheat_kept"] and "su Engine.ini" in plan["anticheat_kept"]
    assert "no se deshace nada solo" in service.events()[-1]["text"]
    notices = len(service.events())
    assert service.optimize_plan("steam-9", "max_fps")["anticheat_kept"] and len(service.events()) == notices   # una vez
    service.optimize_restore("steam-9")                             # «Restaurar todo» sigue funcionando igual
    assert not path.exists()
    assert service.optimize_plan("steam-9", "max_fps")["anticheat_kept"] == ""
    service.allow_file_writes("steam-9", True)                      # el del archivo de ajustes no basta
    assert not [r for r in service.optimize_plan("steam-9", "max_fps")["rows"] if r["method"] == optimizer.ENGINE]
    service.allow_engine_writes("steam-9", True)                    # con el permiso aparte, sí
    plan = service.optimize_plan("steam-9", "max_fps")
    assert plan["engine_authorized"] and engine_row(plan)["status"] == optimizer.PENDING
    service.optimize_apply("steam-9", "max_fps")
    assert engine_ini.has(path, CVARS)


def test_what_the_player_or_the_game_changes_in_engine_ini_survives_restore(tmp_path):
    # Mortal Shell II guarda sus propias opciones en Engine.ini y el jugador puede editarlo a mano:
    # al deshacer, NEXUS solo quita sus líneas (antes devolvía el archivo entero a su copia vieja).
    path = tmp_path / "Engine.ini"
    original = (b";METADATA=(Diff=true, UseCommands=true)\r\n[ConsoleVariables]\r\nr.Streamline.DLSSG.Enable=0\r\n\r\n"
                b"[SystemSettings]\r\nr.Fog=1\r\nr.lumen.hardwareraytracing=1\r\n")
    path.write_bytes(original)
    saved = engine_ini.snapshot(path)
    engine_ini.write(path, CVARS, saved)
    edited = path.read_text().replace("r.Streamline.DLSSG.Enable=0", "r.Streamline.DLSSG.Enable=1") + "r.Mia=5\n"
    path.write_text(edited)                                        # el juego y el jugador cambian cosas suyas
    assert engine_ini.restore(saved) == "conservado"
    after = path.read_text()
    assert "r.Streamline.DLSSG.Enable=1" in after and "r.Mia=5" in after and after.startswith(";METADATA")
    values = engine_ini.read(path)
    assert values["r.lumen.hardwareraytracing"] == "1" and values["r.fog"] == "1"   # lo de NEXUS vuelve a su valor
    assert "r.raytracing.forceallraytracingeffects" not in values                   # lo que añadió NEXUS, fuera
    # lo que quedó es el nuevo original: escribir y deshacer otra vez sin cambios lo deja idéntico
    engine_ini.write(path, CVARS, saved)
    assert engine_ini.restore(saved) == "exacto" and path.read_text() == after


def test_a_section_nexus_created_goes_away_even_if_the_game_rewrote_the_file(tmp_path):
    path = tmp_path / "Engine.ini"
    path.write_bytes(b"[ConsoleVariables]\r\nr.Streamline.DLSSG.Enable=0\r\n")
    saved = engine_ini.snapshot(path)
    engine_ini.write(path, {"sg.ShadowQuality": "1"}, saved)
    assert "Written by NEXUS" in path.read_text()                  # el comentario va en inglés
    # Unreal reescribe el archivo al guardar: pierde el comentario y cambia lo suyo, pero deja la variable
    path.write_text(path.read_text().replace(engine_ini.MARK + "\n", "").replace("Enable=0", "Enable=1"))
    engine_ini.restore(saved)
    assert path.read_text().splitlines() == ["[ConsoleVariables]", "r.Streamline.DLSSG.Enable=1"]


def test_a_copy_saved_by_an_older_version_also_keeps_what_others_added(tmp_path):
    # La 0.36.1 guardaba la copia sin apuntar qué escribía NEXUS: se deduce de lo que cambió en [SystemSettings].
    path = tmp_path / "Engine.ini"
    original = b"[ConsoleVariables]\r\nr.Streamline.DLSSG.Enable=0\r\n"
    path.write_bytes(original)
    legacy = engine_ini.snapshot(path)                              # sin «written_sha» ni «keys»
    engine_ini.write(path, CVARS)
    assert engine_ini.restore(dict(legacy)) == "exacto" and path.read_bytes() == original   # nadie lo tocó
    engine_ini.write(path, CVARS)
    path.write_text(path.read_text().replace("Enable=0", "Enable=1"))                     # el juego guardó lo suyo
    assert engine_ini.restore(dict(legacy)) == "conservado"
    assert path.read_text().splitlines() == ["[ConsoleVariables]", "r.Streamline.DLSSG.Enable=1"]


def test_lines_written_by_older_versions_are_recognised_too(tmp_path):
    path = tmp_path / "Engine.ini"
    path.write_text(engine_ini.OLD_MARKS[0] + "\n[SystemSettings]\nsg.ShadowQuality=1\n")
    saved = {"path": str(path), "existed": False, "original_b64": "", "keys": ["sg.ShadowQuality"],
             "written_sha": "otra versión del archivo"}
    engine_ini.restore(saved)
    assert not path.exists()                                       # solo era de NEXUS: desaparece


def test_turning_an_override_off_keeps_what_was_applied_with_the_guide(tmp_path):
    service, ini, *_ = world(tmp_path)
    teach(service)
    path = ini.parent / "Engine.ini"
    service.optimize_apply("steam-9", "max_fps")                   # trazado de rayos apagado por Engine.ini
    changes = service._changes("steam-9")
    saved = changes["engine_ini"]
    saved["items"]["guide:sg.shadowquality"] = {"name": "Sombras", "cvar": "sg.ShadowQuality", "value": "1",
                                                "cvars": {"sg.ShadowQuality": "1"}, "test": True, "guide": True}
    engine_ini.write(path, {"sg.ShadowQuality": "1"}, saved)
    service._save_changes("steam-9", changes)
    with open(path, "a", encoding="utf-8") as f:
        f.write("[/Script/Engine.Player]\nConfiguredInternetSpeed=100000\n")   # y el jugador añade lo suyo
    service.optimize_apply("steam-9", "ultra")                     # ULTRA no quiere el trazado de rayos apagado
    values = engine_ini.read(path)
    assert values.get("sg.shadowquality") == "1"                   # lo aplicado con la guía sigue
    assert "r.lumen.hardwareraytracing" not in values               # lo de este objetivo, fuera
    assert "ConfiguredInternetSpeed=100000" in path.read_text()     # lo del jugador, intacto
