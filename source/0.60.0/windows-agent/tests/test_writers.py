"""Escribir un solo valor en INI, CFG, JSON, TOML y XML: el resto del archivo, byte a byte igual.

Las muestras están RECONSTRUIDAS con la forma de los archivos de varios motores (Frostbite, Source 2,
RAGE, FromSoftware, Larian, REDengine, Unity/otros): no son copias de archivos reales. La prueba con
un archivo real de este PC está al final y se salta si el juego no está instalado.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from nexus_agent.modules.game_config import formats, writers

FROSTBITE = (b"GstAudio.Volume 0.800000\r\n"
             b"GstRender.AmbientOcclusion 2\r\n"
             b"GstRender.ShadowQuality 3\r\n"
             b"GstRender.TextureQuality 4\r\n"
             b"GstRender.VSyncMode 0\r\n")

SOURCE2 = (b'"video.cfg"\n{\n'
           b'\t"setting.msaa_samples"\t\t"4"\n'
           b'\t"setting.shaderquality"\t\t"1"\n'
           b'\t"setting.mat_vsync"\t\t"0"\t// sin sincronizacion\n'
           b'}\n')

RAGE = ('<?xml version="1.0" encoding="UTF-8"?>\r\n<rage__fwuiSystemSettingsCollection>\r\n'
        '  <!-- no tocar a mano -->\r\n'
        '  <graphics>\r\n'
        '    <shadowQuality>kSettingLevel_High</shadowQuality>\r\n'
        '    <msaa value="0" />\r\n'
        '    <tessellation>kSettingLevel_Ultra</tessellation>\r\n'
        '  </graphics>\r\n'
        '  <video>\r\n    <vSync value="1" />\r\n  </video>\r\n'
        '</rage__fwuiSystemSettingsCollection>\r\n').encode("utf-8")

FROMSOFT = ('<?xml version="1.0" encoding="utf-16"?>\r\n<config>\r\n'
            '  <TextureQuality>HIGH</TextureQuality>\r\n'
            '  <ShadowQuality>MAX</ShadowQuality>\r\n'
            '  <SSAO>ENABLE</SSAO>\r\n'
            '</config>\r\n').encode("utf-16")                      # con marca de inicio, como el del juego

LARIAN = ('<?xml version="1.0" encoding="utf-8"?>\n<save>\n <region id="Graphics">\n'
          '  <node id="Graphics">\n'
          '   <attribute id="ShadowQuality" type="int32" value="3"/>\n'
          '   <attribute id="FogQuality" type="int32" value="2"/>\n'
          '  </node>\n </region>\n</save>\n').encode("utf-8")

JSON_FILE = ('﻿{\n    "graphics": {\n        "ShadowQuality": "Ultra",   \n        "VSync": true,\n'
             '        "FpsLimit": 144,\n        "Scale": 0.75,\n        "Modes": [1, 2, 3]\n    },\n'
             '    "name": "perfil \\"uno\\""\n}\n').encode("utf-8")

TOML_FILE = (b"# ajustes\n[graphics]\nshadow_quality = \"high\"   # sombras\nvsync = false\nfps_limit = 60\n\n"
             b"[audio]\nvolume = 0.5\n[[bindings]]\nshadow_quality = \"x\"\n")

INI_FILE = (b"; ajustes del juego\r\n[Display]\r\nShadows = High\r\nTextures=\"Ultra\"\r\n\r\n[Audio]\r\nShadows = 1\r\n")


def changed(raw, fmt, section, key, target):
    new, before = writers.set_value(raw, fmt, section, key, target)
    return new, before


def only_difference(old: bytes, new: bytes, was: bytes, now: bytes) -> bool:
    return old.count(was) >= 1 and new == old.replace(was, now, 1) or old.replace(was, now) == new


def test_cfg_frostbite_changes_one_number_and_nothing_else():
    new, before = changed(FROSTBITE, "cfg", "", "GstRender.ShadowQuality", "2")
    assert before == "3"
    assert new == FROSTBITE.replace(b"GstRender.ShadowQuality 3", b"GstRender.ShadowQuality 2")
    assert new.count(b"\r\n") == FROSTBITE.count(b"\r\n")


def test_cfg_source_keyvalues_keeps_quotes_tabs_and_comment():
    assert writers.get_value(SOURCE2, "cfg", "", "setting.msaa_samples") == "4"
    new, before = changed(SOURCE2, "cfg", "", "setting.msaa_samples", "2")
    assert before == "4" and new == SOURCE2.replace(b'"4"', b'"2"')


def test_xml_leaf_text_attribute_and_named_value():
    new, before = changed(RAGE, "xml", "rage__fwuiSystemSettingsCollection.graphics", "shadowQuality",
                          "kSettingLevel_Medium")
    assert before == "kSettingLevel_High"
    assert new == RAGE.replace(b"<shadowQuality>kSettingLevel_High<", b"<shadowQuality>kSettingLevel_Medium<")
    new, before = changed(RAGE, "xml", "rage__fwuiSystemSettingsCollection.graphics.msaa", "value", "2")
    assert before == "0" and new == RAGE.replace(b'<msaa value="0" />', b'<msaa value="2" />')
    new, before = changed(LARIAN, "xml", "save.region.node.attribute", "ShadowQuality", "2")
    assert before == "3"
    assert new == LARIAN.replace(b'id="ShadowQuality" type="int32" value="3"', b'id="ShadowQuality" type="int32" value="2"')


def test_xml_utf16_with_bom_is_read_and_written_in_the_same_encoding():
    entries = {e["key"]: e["value"] for e in formats.READERS["xml"](formats.decode(FROMSOFT))}
    assert entries["ShadowQuality"] == "MAX"
    new, before = changed(FROMSOFT, "xml", "config", "ShadowQuality", "HIGH")
    assert before == "MAX" and new[:2] == FROMSOFT[:2]
    assert new == FROMSOFT.replace("<ShadowQuality>MAX<".encode("utf-16-le"), "<ShadowQuality>HIGH<".encode("utf-16-le"))


def test_json_keeps_layout_bom_and_types():
    new, before = changed(JSON_FILE, "json", "graphics", "ShadowQuality", "High")
    assert before == "Ultra" and new == JSON_FILE.replace(b'"Ultra"', b'"High"')
    new, before = changed(JSON_FILE, "json", "graphics", "VSync", "false")
    assert before == "true" and new == JSON_FILE.replace(b"true", b"false")
    new, _ = changed(JSON_FILE, "json", "graphics", "FpsLimit", "60")
    assert new == JSON_FILE.replace(b"144", b"60")
    for target in ("alto", "1.5"):
        with pytest.raises(writers.WriteError):
            changed(JSON_FILE, "json", "graphics", "FpsLimit", target)          # ahí va un número entero
    with pytest.raises(writers.WriteError):
        changed(JSON_FILE, "json", "graphics", "VSync", "0")                   # ahí va true o false
    with pytest.raises(writers.WriteError):
        changed(JSON_FILE, "json", "graphics", "Modes", "[1]")                 # las listas no se escriben


def test_toml_keeps_comments_and_skips_repeated_tables():
    new, before = changed(TOML_FILE, "toml", "graphics", "shadow_quality", "medium")
    assert before == "high" and new == TOML_FILE.replace(b'"high"   # sombras', b'"medium"   # sombras')
    new, _ = changed(TOML_FILE, "toml", "graphics", "vsync", "true")
    assert new == TOML_FILE.replace(b"vsync = false", b"vsync = true")
    new, _ = changed(TOML_FILE, "toml", "graphics", "fps_limit", "30")
    assert new == TOML_FILE.replace(b"fps_limit = 60", b"fps_limit = 30")


def test_ini_respects_sections_and_quotes():
    new, before = changed(INI_FILE, "ini", "Display", "Shadows", "Medium")
    assert before == "High" and new == INI_FILE.replace(b"Shadows = High", b"Shadows = Medium")
    new, before = changed(INI_FILE, "ini", "Display", "Textures", '"High"')
    assert before == '"Ultra"' and new == INI_FILE.replace(b'"Ultra"', b'"High"')


def test_never_creates_keys_or_sections():
    for raw, fmt, section, key in ((FROSTBITE, "cfg", "", "GstRender.NoExiste"), (INI_FILE, "ini", "Video", "Shadows"),
                                   (JSON_FILE, "json", "graphics", "Nueva"), (TOML_FILE, "toml", "video", "vsync"),
                                   (RAGE, "xml", "rage__fwuiSystemSettingsCollection.graphics", "nueva")):
        with pytest.raises(writers.WriteError, match="ya no está"):
            writers.set_value(raw, fmt, section, key, "1")


def test_repeated_key_is_not_written():
    twice = FROSTBITE + b"GstRender.ShadowQuality 1\r\n"
    with pytest.raises(writers.WriteError, match="repetido"):
        writers.set_value(twice, "cfg", "", "GstRender.ShadowQuality", "2")


def test_values_that_would_break_the_file_are_refused():
    with pytest.raises(writers.WriteError):
        writers.set_value(FROSTBITE, "cfg", "", "GstRender.ShadowQuality", "2\r\nGstRender.Nueva 1")
    with pytest.raises(writers.WriteError):
        writers.set_value(RAGE, "xml", "rage__fwuiSystemSettingsCollection.graphics", "shadowQuality", "a<b")
    with pytest.raises(writers.WriteError):
        writers.set_value(b"\x00\x01\x02binario", "cfg", "", "x", "1")
    with pytest.raises(writers.WriteError):
        writers.set_value(FROSTBITE, "gvas", "", "GstRender.ShadowQuality", "2")


def test_write_and_write_back_is_byte_identical():
    for raw, fmt, section, key, target in (
            (FROSTBITE, "cfg", "", "GstRender.TextureQuality", "2"), (SOURCE2, "cfg", "", "setting.shaderquality", "0"),
            (FROMSOFT, "xml", "config", "SSAO", "DISABLE"), (LARIAN, "xml", "save.region.node.attribute", "FogQuality", "0"),
            (JSON_FILE, "json", "graphics", "Scale", "0.5"), (TOML_FILE, "toml", "audio", "volume", "0.25"),
            (INI_FILE, "ini", "Audio", "Shadows", "0")):
        new, before = writers.set_value(raw, fmt, section, key, target)
        assert new != raw
        back, was = writers.set_value(new, fmt, section, key, before)
        assert back == raw and was == target


def test_real_battlefield_profile_of_this_pc_roundtrips(tmp_path):
    """Con el archivo real de este PC (copia en una carpeta temporal; el original no se toca)."""
    if os.environ.get("NEXUS_TEST_LOCAL_CONFIG")!="1":
        pytest.skip("Local game profile tests require explicit opt-in")
    folders = [Path(os.path.expanduser("~")) / sub / "Battlefield 6" / "settings" / "steam"
               for sub in ("Documents", "OneDrive/Documents")]
    real = next((f / "PROFSAVEbf6mp_profile" for f in folders if (f / "PROFSAVEbf6mp_profile").is_file()), None)
    if real is None:
        pytest.skip("Battlefield 6 no está instalado en este PC")
    raw = real.read_bytes()
    entries = formats.READERS["cfg"](formats.decode(raw))
    numeric = [e for e in entries if e["key"].startswith("GstRender.") and e["value"].isdigit()
               and sum(1 for x in entries if x["key"] == e["key"]) == 1][:25]
    assert numeric
    for entry in numeric:
        target = str(int(entry["value"]) + 1)
        new, before = writers.set_value(raw, "cfg", "", entry["key"], target)
        assert before == entry["value"] and len(new) == len(raw) + len(target) - len(before)
        assert writers.set_value(new, "cfg", "", entry["key"], before)[0] == raw


# Lista de opciones «nombre / valor», como guarda Cyberpunk 2077 su UserSettings.json. RECONSTRUIDA con esa
# forma: no es una copia del archivo real (el juego no está instalado en este PC).
REDENGINE = ('{\n    "version": 66,\n    "data": [\n        {\n            "group_name": "/graphics/basic",\n'
             '            "options": [\n'
             '                {"name": "TextureQuality", "type": "name", "value": "High", "default_value": "High"},\n'
             '                {"name": "FieldOfView", "type": "float", "value": 80.0, "default_value": 80.0},\n'
             '                {"name": "VSync", "type": "bool", "value": false, "default_value": true}\n'
             '            ]\n        },\n        {\n            "group_name": "/graphics/shadows",\n'
             '            "options": [\n'
             '                {"name": "CascadedShadowsResolution", "type": "name", "value": "Medium", "default_value": "High"},\n'
             '                {"name": "ContactShadows", "type": "bool", "value": true, "default_value": true},\n'
             '                {"name": "MaxDynamicShadows", "type": "int", "value": 3, "default_value": 4}\n'
             '            ]\n        }\n    ]\n}\n').encode("utf-8")


def test_json_name_value_lists_are_read_as_one_setting_per_option():
    entries = {(e["section"], e["key"]): e["value"] for e in formats.READERS["json"](formats.decode(REDENGINE))}
    assert entries[("data[0].options", "TextureQuality")] == "High"
    assert entries[("data[1].options", "CascadedShadowsResolution")] == "Medium"
    assert entries[("data[1].options", "MaxDynamicShadows")] == "3" and entries[("data[0].options", "VSync")] == "false"
    assert not any(key in ("value", "default_value", "type", "name") for _, key in entries)   # descripción, no ajustes
    assert entries[("data[0]", "group_name")] == "/graphics/basic"


def test_json_name_value_lists_are_written_changing_only_that_value():
    new, before = writers.set_value(REDENGINE, "json", "data[1].options", "CascadedShadowsResolution", "Low")
    assert before == "Medium"
    assert new == REDENGINE.replace(b'"CascadedShadowsResolution", "type": "name", "value": "Medium"',
                                    b'"CascadedShadowsResolution", "type": "name", "value": "Low"')
    assert b'"default_value": "High"}' in new                                # el valor por defecto no se toca
    new, before = writers.set_value(REDENGINE, "json", "data[1].options", "MaxDynamicShadows", "2")
    assert before == "3" and new == REDENGINE.replace(b'"value": 3,', b'"value": 2,')
    new, _ = writers.set_value(REDENGINE, "json", "data[0].options", "VSync", "true")
    assert new == REDENGINE.replace(b'"value": false', b'"value": true')
    back, was = writers.set_value(new, "json", "data[0].options", "VSync", "false")
    assert back == REDENGINE and was == "true"
    assert writers.get_value(REDENGINE, "json", "data[0].options", "FieldOfView") == "80.0"
    with pytest.raises(writers.WriteError, match="ya no está"):
        writers.set_value(REDENGINE, "json", "data[1].options", "NoExiste", "1")
    with pytest.raises(writers.WriteError):
        writers.set_value(REDENGINE, "json", "data[1].options", "MaxDynamicShadows", "alto")   # ahí va un entero


def test_a_list_is_only_name_value_when_every_item_is_and_no_name_repeats():
    assert formats.named_options([{"name": "a", "value": 1}, {"name": "b", "value": "x"}]) == ["a", "b"]
    for odd in ([{"name": "a", "value": 1}, {"name": "a", "value": 2}], [{"name": "a", "value": [1]}],
                [{"name": "a"}], [{"name": 3, "value": 1}], [1, 2], [], {"name": "a", "value": 1}):
        assert formats.named_options(odd) is None
