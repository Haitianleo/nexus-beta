"""Investigación profunda: guardados de Unreal, inventario completo y aprender opciones comparando."""

import struct
from datetime import datetime, timedelta, timezone

import pytest

from nexus_agent.modules.game_config import ConfigError, research, ue_save
from nexus_agent.modules.security_core.policy import required_scope

from test_game_config_phase2 import INI, samples, world


def fstr(text: str) -> bytes:
    return struct.pack("<i", len(text) + 1) + text.encode() + b"\x00"


def new_map(name: str, value_type: str, items: list[tuple[str, bytes]]) -> bytes:
    """MapProperty con la etiqueta de UE 5.4+ (la que usa Townfall)."""
    data = struct.pack("<ii", 0, len(items)) + b"".join(fstr(k) + v for k, v in items)
    tag = fstr(name) + fstr("MapProperty") + struct.pack("<i", 2) + fstr("NameProperty") + struct.pack("<i", 0) \
        + fstr(value_type) + struct.pack("<i", 0)
    return tag + struct.pack("<i", len(data)) + b"\x00" + data


def old_map(name: str, value_type: str, items: list[tuple[str, bytes]]) -> bytes:
    """MapProperty con la etiqueta anterior a UE 5.4."""
    data = struct.pack("<ii", 0, len(items)) + b"".join(fstr(k) + v for k, v in items)
    return fstr(name) + fstr("MapProperty") + struct.pack("<ii", len(data), 0) + fstr("NameProperty") \
        + fstr(value_type) + b"\x00" + data


def gvas(*properties: bytes) -> bytes:
    header = b"GVAS" + struct.pack("<ii", 3, 522) + b"\x05\x00\x06\x00\x01\x00\x00\x00" + fstr("UE5") \
        + fstr("/Script/Juego.SaveData")
    return header + b"".join(properties) + fstr("None") + b"\x00" * 4


SAVE = gvas(
    new_map("SavedBoolMap", "BoolProperty", [("r.raytracing.enable", b"\x01"), ("r.MotionBlur.Amount", b"\x00")]),
    new_map("SavedFloatMap", "FloatProperty", [("FrameRateLimit", struct.pack("<f", 60.0))]),
    new_map("SavedStringMap", "StrProperty", [("Upscaler", fstr("DLSS")), ("sg.ShadowQuality", fstr("2"))]),
)


def test_unreal_save_is_read_with_both_tag_layouts_and_exact_positions():
    values = {e["key"]: e for e in ue_save.read(SAVE)["entries"]}
    assert values["r.raytracing.enable"]["value"] == "True" and values["FrameRateLimit"]["value"] == "60"
    assert values["Upscaler"]["value"] == "DLSS" and values["sg.ShadowQuality"]["section"] == "SavedStringMap"
    shadow = values["sg.ShadowQuality"]
    assert SAVE[shadow["offset"]:shadow["offset"] + shadow["length"]] == fstr("2")      # posición exacta en el archivo
    legacy = gvas(old_map("Opciones", "StrProperty", [("Calidad", fstr("Alta"))]))
    assert [(e["key"], e["value"]) for e in ue_save.read(legacy)["entries"]] == [("Calidad", "Alta")]


def test_damaged_or_unknown_saves_are_skipped_never_guessed():
    broken = SAVE.replace(struct.pack("<ii", 0, 2), struct.pack("<ii", 0, 9), 1)       # recuento falso en un mapa
    keys = [e["key"] for e in ue_save.read(broken)["entries"]]
    assert "r.raytracing.enable" not in keys and "FrameRateLimit" in keys               # ese mapa se descarta entero
    with pytest.raises(ValueError):
        ue_save.read(b"PBZS\x01\x01\x00\x00" + bytes(64))                                # otro formato: no es GVAS
    assert ue_save.read(b"GVAS" + bytes(200))["entries"] == []


def test_writing_a_save_value_changes_only_its_own_bytes():
    changed, before = ue_save.set_value(SAVE, "SavedStringMap", "sg.ShadowQuality", "1")
    assert before == "2" and len(changed) == len(SAVE)
    assert sum(a != b for a, b in zip(SAVE, changed)) == 1
    assert ue_save.get_value(changed, "SavedStringMap", "sg.ShadowQuality") == "1"
    off, _ = ue_save.set_value(SAVE, "SavedBoolMap", "r.raytracing.enable", "False")
    assert ue_save.get_value(off, "SavedBoolMap", "r.raytracing.enable") == "False"
    for key, section, value in (("Upscaler", "SavedStringMap", "FSR"),            # otro tamaño: cambiaría la estructura
                                ("sg.ShadowQuality", "SavedStringMap", "10"),
                                ("r.raytracing.enable", "SavedBoolMap", "quizá"),
                                ("NoExiste", "SavedStringMap", "1")):
        with pytest.raises(ue_save.WriteError):
            ue_save.set_value(SAVE, section, key, value)
    assert ue_save.can_write("StrProperty", "2", "3") and not ue_save.can_write("StrProperty", "2", "x")


def add_save(tmp_path, content=SAVE, name="DisplaySettings.sav"):
    folder = tmp_path / "home" / "AppData" / "Local" / "MyGame" / "Saved" / "SaveGames"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(content)
    return path


def test_game_settings_kept_in_a_save_are_found_and_can_be_tested_there(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    save = add_save(tmp_path)
    add_save(tmp_path, SAVE, "SaveGameSlot1.sav")                    # la partida guardada
    report = service.analyze("steam-9")
    in_save = {s["key"]: s for s in report["settings"] if s["format"] == "gvas" and s["file"] == str(save)}
    assert in_save["Upscaler"]["category"] == "Escala de resolución" and in_save["Upscaler"]["state"] == "MODIFICABLE"
    assert in_save["r.raytracing.enable"]["category"] == "Ray tracing"
    # la partida guardada no entra en el catálogo de ajustes: ni se ofrece ni se toca
    assert not [s for s in report["settings"] if s["file"].endswith("SaveGameSlot1.sav")]

    # el mismo ajuste está en el INI y en el guardado: se elige dónde probarlo
    service.start_experiment("steam-9", "sg.ShadowQuality", "1", file=str(save))
    assert ue_save.get_value(save.read_bytes(), "SavedStringMap", "sg.ShadowQuality") == "1"
    assert ini.read_text() == INI and len(save.read_bytes()) == len(SAVE)
    library.open = True
    history.extend(samples(15, 60.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    library.open = False
    assert service.report("steam-9")["experiment"]["result"] == "ACEPTADO"

    with pytest.raises(ConfigError, match="estructura"):
        service.start_experiment("steam-9", "Upscaler", "FSR", file=str(save))
    history.clear()                                                    # (las muestras de prueba llevan hora futura)
    service.start_experiment("steam-9", "r.raytracing.enable", "False", file=str(save))
    assert ue_save.get_value(save.read_bytes(), "SavedBoolMap", "r.raytracing.enable") == "False"
    service.cancel_experiment("steam-9")
    assert ue_save.get_value(save.read_bytes(), "SavedBoolMap", "r.raytracing.enable") == "True"
    service.optimize_restore("steam-9")
    assert save.read_bytes() == SAVE                                   # Restaurar todo devuelve también el guardado


def test_inventory_classifies_every_file_and_is_not_complete_while_something_is_opaque(tmp_path):
    service, _, _, _, _, _ = world(tmp_path)
    add_save(tmp_path)
    saved = tmp_path / "home" / "AppData" / "Local" / "MyGame" / "Saved"
    (saved / "Logs").mkdir()
    (saved / "Logs" / "juego.log").write_text("x")
    (saved / "Propio.sav").write_bytes(b"PBZS\x01\x01\x00\x00" + bytes(range(256)) * 2)
    status = service.research_scan("steam-9")
    files = {f["path"].replace("\\", "/").rsplit("/", 1)[-1]: f for f in status["inventory"]["files"]}
    assert files["GameUserSettings.ini"]["status"] == "ANALIZADO" and files["DisplaySettings.sav"]["entries"] == 5
    assert files["Propio.sav"]["status"] == "OPACO" and files["Logs"]["status"] == "IGNORADO"
    assert status["complete"] is False and any("Propio.sav" in item for item in status["inventory"]["pending"])
    (saved / "Propio.sav").unlink()
    assert service.research_scan("steam-9")["complete"] is True


def test_learning_an_option_by_comparing_before_and_after(tmp_path):
    service, ini, library, _, _, _ = world(tmp_path)
    save = add_save(tmp_path)
    library.open = True
    with pytest.raises(ConfigError, match="Cierra"):
        service.research_learn_start("steam-9", "Sombras")
    library.open = False
    with pytest.raises(ConfigError):
        service.research_learn_start("steam-9", "  ")
    assert service.research_learn_start("steam-9", "Escalador")["learning"]["option"] == "Escalador"
    # la persona cambia la opción en el menú del juego: el juego reescribe su guardado (con otro tamaño incluso)
    save.write_bytes(gvas(
        new_map("SavedBoolMap", "BoolProperty", [("r.raytracing.enable", b"\x01"), ("r.MotionBlur.Amount", b"\x00")]),
        new_map("SavedFloatMap", "FloatProperty", [("FrameRateLimit", struct.pack("<f", 60.0))]),
        new_map("SavedStringMap", "StrProperty", [("Upscaler", fstr("FSR")), ("sg.ShadowQuality", fstr("2"))])))
    result = service.research_learn_finish("steam-9", "FSR")
    finding = result["finding"]
    assert finding["outcome"] == "IDENTIFICADA"
    assert (finding["changes"][0]["key"], finding["changes"][0]["before"], finding["changes"][0]["after"]) == ("Upscaler", "DLSS", "FSR")
    # la etiqueta del menú queda unida al parámetro, con los valores vistos
    upscaler = next(s for s in service.analyze("steam-9")["settings"] if s["key"] == "Upscaler")
    assert upscaler["name"] == "Escalador" and upscaler["learned_values"] == ["DLSS", "FSR"]
    assert ini.read_text() == INI                                     # investigar no escribe en el juego

    service.research_learn_start("steam-9", "Nada")
    assert service.research_learn_finish("steam-9")["finding"]["outcome"] == "SIN_CAMBIOS"


def test_changes_inside_an_opaque_file_are_recorded_as_bytes():
    before = {"files": [{"path": "a.sav", "status": "OPACO", "size": 8, "sha256": "1",
                         "raw_b64": "AAAAAAIAAAA="}]}                       # 00000000 02000000
    after = {"files": [{"path": "a.sav", "status": "OPACO", "size": 8, "sha256": "2",
                        "raw_b64": "AAAAAAEAAAA="}]}                        # 00000000 01000000
    diff = research.compare(before, after)
    change = diff["opaque"][0]["bytes"][0]
    assert (change["offset"], change["length"], change["as_int"]) == (4, 1, [2, 1]) and diff["changes"] == []
    noisy = research.compare(
        {"files": [{"path": "x.ini", "status": "ANALIZADO", "sha256": "1", "size": 1,
                    "entries": [{"section": "", "key": "SaveDateTimeTicks", "value": "1"}, {"section": "", "key": "Sombras", "value": "2"}]}]},
        {"files": [{"path": "x.ini", "status": "ANALIZADO", "sha256": "2", "size": 1,
                    "entries": [{"section": "", "key": "SaveDateTimeTicks", "value": "9"}, {"section": "", "key": "Sombras", "value": "1"}]}]})
    assert [c["key"] for c in noisy["changes"]] == ["Sombras"] and [c["key"] for c in noisy["noise"]] == ["SaveDateTimeTicks"]


def test_research_only_reads_so_it_needs_no_write_permission():
    base = "/api/v1/game_config/games/steam-9/research"
    for path in ("scan", "learn/start", "learn/finish", "learn/cancel"):
        assert required_scope("POST", f"{base}/{path}") == "monitor"
    assert required_scope("POST", "/api/v1/game_config/games/steam-9/experiment") == "graphics"
