import json
import pytest
from nexus_agent.modules.game_config import formats, scales, writers
from test_non_unreal_settings import world, setting


@pytest.mark.parametrize("ext,raw,key,old,new", [
    ("json", b'{"graphics":[{"name":"ShadowQuality","value":80,"min":0,"max":100,"step":10}]}',
     "ShadowQuality", b'80', b'70'),
    ("json", b'{"Graphics":{"ShadowQuality":{"current":0.75,"min_value":0,"maxValue":1,"stepSize":0.25}}}',
     "Graphics.ShadowQuality.current", b"0.75", b"0.5"),
    ("xml", b'<Video><Option name="ShadowQuality" value="0.75" min="0" max="1" step="0.25"/></Video>',
     "ShadowQuality", b"0.75", b"0.50"),
    ("xml", b'<Graphics><Shadows Quality="3" min="1" max="5" step="1"/></Graphics>',
     "Graphics.Shadows.Quality", b"3", b"2"),
    ("ini", b'[Graphics.ShadowQuality]\nValue=18\nMin=0\nMax=20\nStep=2\n',
     "Graphics.ShadowQuality.Value", b"18", b"16"),
    ("yaml", b'Graphics:\n  ShadowQuality:\n    value: 18\n    min: 0\n    max: 20\n    step: 2\n',
     "Graphics.ShadowQuality.value", b"18", b"16"),
    ("vdf", b'"Graphics" { "ShadowQuality" { "value" "18" "min" "0" "max" "20" "step" "2" } }',
     "Graphics.ShadowQuality.value", b"18", b"16"),
    ("toml", b'[Graphics.ShadowQuality]\nvalue = 6\nminimum = 0\nmaximum = 8\nincrement = 2\n',
     "Graphics.ShadowQuality.value", b"6", b"4"),
])
def test_slider_lifecycle(tmp_path, ext, raw, key, old, new):
    svc, path, _, _ = world(tmp_path, "settings." + ext, raw)
    option = setting(svc, key)
    assert option["scale"]["source"] == scales.DECLARED
    assert scales.step_down(option["scale"], option["value"]) == new.decode()
    svc.auto_game("steam-7")
    assert path.read_bytes() == raw.replace(old, new)
    svc.cancel_experiment("steam-7")
    assert path.read_bytes() == raw


def slider(**update):
    row = dict(name="ShadowQuality", min=0, max=100, step=1, value=80)
    row.update(update)
    return formats.read_json(json.dumps([row]))[0]


@pytest.mark.parametrize("update", [
    dict(minimum=0), dict(step=-1), dict(step=0), dict(max=70), dict(value=1, step=2),
    dict(step=3), dict(step=0.5), dict(max=True), dict(step=None), dict(inverted=True),
    dict(name="FrameRateLimit"), dict(name="ReverseShadowQuality"), dict(name="ResolutionScale"),
    dict(name="AudioVolume"), dict(readOnly=True), dict(name="TextureMipBias"), dict(max=1e200),
])
def test_invalid_sliders(update):
    assert slider(**update)["choices"] == []


def test_large_range_bounded_and_edges():
    assert slider(max=999999)["slider"] == ["79", "80", "81"]
    assert slider(value=0)["slider"] == ["0", "1"]
    assert slider(value=100)["slider"] == ["99", "100"]
    assert "slider" not in slider(choices=[80, 40])


def test_bounds_rechecked_before_write():
    raw = b"[ShadowQuality]\nValue=6\nMin=0\nMax=8\nStep=2\n"
    for invalid in ("5", "10", "-2"):
        with pytest.raises(writers.WriteError):
            writers.set_value(raw, "ini", "ShadowQuality", "ShadowQuality.Value", invalid)
    assert formats.read_ini(raw.decode() + "Step=1\n")[0]["choices"] == []
    assert formats.read_ini(raw.decode().replace("Max=", "[Other]\nMax="))[0]["choices"] == []
