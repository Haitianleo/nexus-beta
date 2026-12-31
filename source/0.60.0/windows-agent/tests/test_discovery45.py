import pytest

from nexus_agent.modules.game_config import catalog, formats, guide, writers, scales
from test_non_unreal_settings import world, setting

GAME = "steam-7"


@pytest.mark.parametrize("fmt,raw", [
    ("json", b'{"Graphics":{"Shadows":{"Quality":"High"},"Reflections":{"Quality":"Low"}}}'),
    ("toml", b'[Graphics.Shadows]\nQuality="High"\n[Graphics.Reflections]\nQuality="Low"\n'),
    ("xml", b'<Graphics><Shadows Quality="High"/><Reflections Quality="Low"/></Graphics>'),
])
def test_scoped_names(fmt, raw):
    entries = formats.READERS[fmt](raw.decode())
    assert [e["key"] for e in entries] == ["Graphics.Shadows.Quality", "Graphics.Reflections.Quality"]
    new, before = writers.set_value(raw, fmt, "Graphics.Shadows", entries[0]["key"], "Medium")
    assert before == "High" and new == raw.replace(b"High", b"Medium")


def test_auto_uses_labels_not_index_direction(tmp_path):
    raw = (b'{"menu":[{"Key":"ShadowQuality","CurrentValue":1,"choices":['
           b'{"label":"Low","value":9},{"label":"High","value":1},{"label":"Medium","value":6}]}]}')
    service, path, _, _ = world(tmp_path, "settings.json", raw)
    s = setting(service, "ShadowQuality")
    assert s["scale"] == {"source": scales.DECLARED, "values": ["9","6","1"]}
    service.auto_game(GAME)
    assert path.read_bytes() == raw.replace(b'CurrentValue":1', b'CurrentValue":6')
    assert service._changes(GAME)["experiment"]["auto"]
    service.cancel_experiment(GAME)
    assert path.read_bytes() == raw


def test_passive_sessions_learn_sparse_levels_without_auto_or_screen(tmp_path):
    raw = b'{"ShadowQuality":8,"authToken":"1234","Volume":2}'
    service, path, library, _ = world(tmp_path, "settings.json", raw)
    closed = {}
    library.open = True
    opened = service.follow_step(set(), closed, 0)
    changed = raw.replace(b'8', b'3').replace(b'1234', b'ABCD').replace(b':2', b':1')
    path.write_bytes(changed)
    library.open = False
    service.follow_step(opened, closed, 100, delay=0)
    assert service.knowledge.learned(GAME)["observed"] == {"ShadowQuality":["8","3"]}
    assert path.read_bytes() == changed
    path.write_bytes(raw)
    s = setting(service, "ShadowQuality")
    assert s["scale"]["values"] == ["3", "8"]
    service.auto_game(GAME)
    assert path.read_bytes() == raw.replace(b'8', b'3')


def test_unknown_order_not_guessed(tmp_path):
    raw = b'{"Shadows":{"value":"High","options":["High","Cinema","Photo"]}}'
    service, path, _, _ = world(tmp_path, "settings.json", raw)
    s = setting(service, "Shadows.value")
    assert s["scale"] is None
    assert not guide.scale_steps([s])[0]
    assert path.read_bytes() == raw


def test_observations_are_not_transferred_between_sections(tmp_path):
    raw = b'{"graphics":{"Gfx.Custom":2},"other":{"Gfx.Custom":8}}'
    service, path, _, _ = world(tmp_path, "settings.json", raw)
    path.write_bytes(raw.replace(b'2', b'4'))
    rows = service.analyze(GAME)["settings"]
    assert [(s["section"], s["scale"]["values"]) for s in rows if s["key"] == "Custom"] == [("graphics.Gfx", ["2","4"])]


def test_real_preset_transitions_and_conflicts(tmp_path):
    def frame(level, index):
        return ('{"Graphics":{"Preset":"%s","ShadowQuality":%d,"X_Render_77":%d}}' %
                (level, index, index)).encode()
    raw = frame("High", 1)
    service, path, _, _ = world(tmp_path, "settings.json", raw)
    for label, code in [("Low", 9), ("Medium", 6)]:
        path.write_bytes(frame(label, code))
        assert setting(service, "ShadowQuality")["scale"] is None
    path.write_bytes(raw)
    for key in ("ShadowQuality", "X_Render_77"):
        s = setting(service, key)
        assert s["scale"] == {"values": ["9","6","1"], "source": scales.PRESET}
    plan = service.optimize_plan(GAME)
    assert any(s["events"] == 3 for s in plan["discovery"]["items"])
    service.auto_game(GAME)
    assert path.read_bytes() == raw.replace(b'ShadowQuality":1', b'ShadowQuality":6')
    service.cancel_experiment(GAME)
    path.write_bytes(frame("Low", 7))
    assert setting(service, "ShadowQuality")["scale"] is None


def test_disable_and_forget(tmp_path):
    service, path, _, _ = world(tmp_path, "settings.json", b'{"Gfx.Fancy":2}')
    path.write_bytes(b'{"Gfx.Fancy":4}')
    assert setting(service, "Fancy")["observations"]
    service.set_learning(False)
    path.write_bytes(b'{"Gfx.Fancy":7}')
    assert not service.analyze(GAME)["settings"]
    service.set_learning(True)
    service.analyze(GAME)
    assert "7" not in service.knowledge.learned(GAME)["observed"]["Fancy"]
    service.erase_learning(GAME)
    assert not service.analyze(GAME)["settings"]


def test_nested_metadata_targets_one_value_only(tmp_path):
    raw = b'{"Shadows":{"currentValue":"Ultra","values":["Low","Ultra"],"default":"High"}}'
    service, path, _, _ = world(tmp_path, "settings.json", raw)
    s = setting(service, "Shadows.currentValue")
    assert s["scale"]["values"] == ["Low", "Ultra"]
    service.auto_game(GAME)
    assert path.read_bytes() == raw.replace(b'Ultra', b'Low', 1)


def test_structured_dat_detected_but_saves_and_binary_stay_opaque(tmp_path):
    from nexus_agent.modules.game_config import detector
    raw = b'{"cast_shadow_setting":true,"streamer_software_secret":"private","settings_grass":true}'
    for name in ["settings_steam_123.dat","settings.bin","savegame_settings.dat","settings.sav","settings_bad.dat"]:
        p = tmp_path / name
        p.write_bytes(raw if "bad" not in name else b"\x00\xff\x00\x00")
        item, _, _ = detector.read_and_validate(dict(path=str(p), opaque=True,layer=detector.LAYER_MANUAL))
        assert item["opaque"] == (name not in ["settings_steam_123.dat","settings.bin"])
    service, p, _, _ = world(tmp_path / "world", "settings_steam_123.dat", raw)
    rows = service.optimize_plan(GAME)["discovery"]["items"]
    assert {s["key"] for s in rows} == {"cast_shadow_setting","settings_grass"}
    assert "private" not in str(rows)
    service.auto_game(GAME)
    assert p.read_bytes() == raw.replace(b"true",b"false",1)
    service.cancel_experiment(GAME)
    assert p.read_bytes() == raw


def test_qualified_ini_reversible_and_independent(tmp_path):
    raw = b"[Shadows]\r\nQuality=High\r\n[Reflections]\r\nQuality=High\r\n"
    service, path, _, _ = world(tmp_path, "settings.ini", raw)
    service.auto_game(GAME)
    assert path.read_bytes() == raw.replace(b"High", b"Medium", 1)
    service.cancel_experiment(GAME)
    assert path.read_bytes() == raw


def test_auto_can_experiment_on_unrecognized_preset_linked_graphics_key(tmp_path):
    def frame(level, code):
        return ('{"Graphics":{"Preset":"%s","X_77":%d,"UserName":"player"}}' % (level,code)).encode()
    raw = frame("High", 2)
    service, p, _, _ = world(tmp_path, "settings.json", raw)
    for label,code in [("Low", 11), ("Medium", 7), ("High", 2)]:
        p.write_bytes(frame(label,code))
        service.analyze(GAME)
    s = setting(service,"X_77")
    assert s["scale"] == {"source":"perfil", "values":["11","7","2"]}
    assert not guide.scale_steps([s])[0]
    service.auto_game(GAME)
    assert p.read_bytes() == frame("High",7)
    service.cancel_experiment(GAME)
    assert p.read_bytes() == raw


def test_decimal_values_and_unknown_menu_schema():
    scale = scales.for_setting({"key":"ShadowDistance","value":"0.80"}, [], ["0.80","0.25"])
    assert scale == {"values":["0.25","0.80"], "source":scales.LEARNED}
    entries = formats.read_json('{"graphics":[{"id":"X9","selected":"High","choices":["Low","High"]}]}')
    settings = catalog.build_settings([dict(format="json",entries=entries,role="ajustes del jugador",path="menu.json")],{},{"allowed":True})
    assert settings[0]["key"] == "X9"
    assert settings[0]["scale"]["values"] == ["Low","High"]


@pytest.mark.parametrize("guard",["protected","locked","manual","disabled"])
def test_unknown_correlated_option_respects_guards(tmp_path,guard):
    def frame(preset,n):
        return ('{"Graphics":{"Preset":"%s","X_77":%d,"ShadowQuality":0}}' % (preset,n)).encode()
    raw = frame("High",2)
    service,p,_,_ = world(tmp_path,"settings.json",raw,anticheat="Easy Anti-Cheat" if guard=="protected" else None)
    for level,index in [("Low",11),("Medium",7),("High",2)]:
        p.write_bytes(frame(level,index))
        service.analyze(GAME)
    if guard=="locked":
        service.set_locks(GAME,["Sombras"])
    if guard=="disabled":
        service.set_learning(False)
    service._explore_files(service._game(GAME),goal="balanced" if guard=="manual" else "auto")
    assert p.read_bytes()==raw
    assert not service._changes(GAME).get("experiment")
