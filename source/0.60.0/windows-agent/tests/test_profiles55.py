import json
import pytest
from nexus_agent.modules.game_config import quality_tables, presets, scales, formats
from test_non_unreal_settings import world, setting

GAME = "steam-7"
LEVELS = [("High", 1), ("Medium", 6), ("Low", 9)]


def profiles(levels=LEVELS):
    return [{"name": name, "settings": {"ShadowQuality": value}} for name, value in levels]


def test_array_without_install_or_user_input(tmp_path):
    raw = json.dumps({"Graphics": {"ShadowQuality": 1, "Presets": profiles()}}).encode()
    svc, path, _, _ = world(tmp_path, "settings.json", raw)
    rows = svc.analyze(GAME)["settings"]
    assert len([r for r in rows if r["key"] == "ShadowQuality"]) == 1
    assert setting(svc, "ShadowQuality")["scale"]["values"] == ["9", "6", "1"]
    svc.auto_game(GAME)
    assert path.read_bytes() == raw.replace(b'Quality": 1', b'Quality": 6', 1)
    svc.cancel_experiment(GAME)
    assert path.read_bytes() == raw


@pytest.mark.parametrize("ext,data", [
    ("json", json.dumps(profiles())),
    ("jsonc", "// presets\n" + json.dumps({"Presets": profiles()})),
    ("xml", "<Presets>" + "".join(f'<Preset name="{n}"><Setting name="ShadowQuality" value="{v}"/></Preset>'
                                    for n, v in LEVELS) + "</Presets>"),
    ("yaml", "GraphicsPresets:\n" + "".join(f"  {n}:\n    ShadowQuality: {v}\n" for n,v in LEVELS)),
    ("vdf", '"GraphicsPresets" { ' + " ".join(f'"{n}" {{ "ShadowQuality" "{v}" }}' for n,v in LEVELS) + " }")
])
def test_shipped(tmp_path, ext, data):
    raw = b'[Graphics]\nShadowQuality=1\n'
    svc, path, lib, _ = world(tmp_path, "settings.ini", raw)
    table = lib.game.install_dir / ("GraphicsPresets." + ext)
    table.write_bytes(data.encode())
    assert setting(svc, "ShadowQuality")["scale"] == dict(values=["9","6","1"], source=scales.DECLARED)
    svc.auto_game(GAME)
    assert path.read_bytes() == raw.replace(b"=1", b"=6")
    assert table.read_bytes() == data.encode()
    svc.cancel_experiment(GAME)
    assert path.read_bytes() == raw


@pytest.mark.parametrize("values,expected", [
    ([1, 1, 9], ["9", "1"]), ([1, 9, 1], []), ([1, 1, 1], []), ([1, 6, 9], ["9", "6", "1"])
])
def test_repeated_levels(values, expected):
    raw = json.dumps({"Presets": profiles(zip(["High","Medium","Low"],values))})
    table = dict(quality_tables._read(formats.read_json(raw),False))
    assert [v for v, _ in table["shadowquality"]] == expected


def test_learn_from_coded_selector(tmp_path):
    def frame(name, value):
        return json.dumps({"Graphics":[
            {"key":"Preset","value":dict(LEVELS)[name],"choices":dict(LEVELS)},
            {"key":"ShadowQuality","value":value}]}).encode()
    raw = frame("High", 2)
    svc, path, _, _ = world(tmp_path, "settings.json", raw)
    for name, value in [("Low", 8), ("Medium", 5), ("High", 2)]:
        path.write_bytes(frame(name,value))
        row = setting(svc, "ShadowQuality")
    assert row["scale"] == dict(values=["8","5","2"], source=scales.PRESET)
    svc.auto_game(GAME)
    assert path.read_bytes() == frame("High",5)
    svc.cancel_experiment(GAME)
    assert path.read_bytes() == raw


def test_duplicate_labels():
    assert not presets.selector_labels("Graphics","Preset",[("1","High"),("9","Alto"),("4","Low")])
    assert not presets.selector_labels("Graphics","Preset",[("1","High"),("1","Low"),("4","Medium")])


@pytest.mark.parametrize("ext", ["json", "xml"])
def test_nested_coded_selector(tmp_path, ext):
    def frame(name, value):
        code = dict(LEVELS)[name]
        if ext == "xml":
            return (f'<Graphics ShadowQuality="{value}"><Preset value="{code}">' +
                    "".join(f'<Choice label="{n}" value="{v}"/>' for n,v in LEVELS) + "</Preset></Graphics>").encode()
        return json.dumps({"Graphics":{"Preset":{"value":code,"choices":dict(LEVELS)},
                                      "ShadowQuality":value}}).encode()
    svc, path, _, _ = world(tmp_path, "settings."+ext, frame("High",2))
    for name, value in [("Low", 8), ("Medium", 5), ("High", 2)]:
        path.write_bytes(frame(name,value))
        row = setting(svc, "ShadowQuality")
    assert row["scale"] == dict(values=["8","5","2"], source=scales.PRESET)
    svc.auto_game(GAME)
    assert path.read_bytes() == frame("High",5)
    svc.cancel_experiment(GAME)
    assert path.read_bytes() == frame("High",2)


@pytest.mark.parametrize("ext,raw",[
    ("xml", b'<Settings><Setting name="ShadowQuality" value="1"/></Settings>'),
    ("json", b'{"Graphics":{"ShadowQuality":{"value":1}}}'),
])
def test_nested_active_binding(tmp_path,ext,raw):
    svc, path, lib, _ = world(tmp_path, "settings."+ext,raw)
    table = lib.game.install_dir / "VideoProfiles.json"
    table.write_text(json.dumps(profiles()))
    svc.auto_game(GAME)
    assert path.read_bytes() == raw.replace(b"1",b"6")
    svc.cancel_experiment(GAME)
    assert path.read_bytes() == raw
