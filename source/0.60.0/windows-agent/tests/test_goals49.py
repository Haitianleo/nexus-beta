import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nexus_agent.modules.game_config import GameConfigModule, priority
from test_library48 import GAME, session
from test_non_unreal_settings import world, FROSTBITE_FULL, value


def setup(tmp_path, monkeypatch, goal, cap=False):
    svc, path, lib, history = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    monkeypatch.setattr(svc, "_auto_fit", lambda *args: {
        "hardware":{"summary":{"vram_gb":12, "screen":{"height":1440}}},
        "pressures":{"cap":{"basis":priority.MEASURED}} if cap else {}})
    svc.set_library_auto(True, goal)
    return svc, path, lib, history


def test_upgrade_and_save(tmp_path):
    svc, path, lib, history = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    svc.root.mkdir(parents=True, exist_ok=True)
    cfg = svc.root / "library-auto.json"
    cfg.write_text("true")
    assert svc.optimize_plan(GAME)["library_goal"] == "auto"
    app = FastAPI()
    app.include_router(GameConfigModule(svc).router())
    with TestClient(app) as c:
        route = "/library-auto"
        assert c.post(route, json={"enabled":True,"goal":"max_fps"}).status_code == 400
        assert c.post(route, json={"enabled":True,"goal":"invalid","confirm":True}).status_code == 409
        for goal in ("auto","ultra","balanced","max_fps"):
            assert c.post(route, json={"enabled":True,"goal":goal,"confirm":True}).json()["goal"] == goal
        c.post(route, json={"enabled":False,"confirm":True})
        assert c.get(route).json() == {"enabled":False, "goal":"max_fps"}
    cfg.write_text('{"enabled":true,"goal":"unknown"}')
    assert not svc.library_auto()["enabled"]


@pytest.mark.parametrize("goal,fps,direction",[
    ("max_fps",100,-1),("balanced",100,0),("balanced",39,-1),
    ("auto",65,0),("ultra",65,1),("ultra",39,0)])
def test_mode(tmp_path,monkeypatch,goal,fps,direction):
    svc,path,lib,h = setup(tmp_path,monkeypatch,goal)
    session(svc,lib,h,fps)
    trial = svc._changes(GAME).get("experiment")
    if direction:
        assert trial and trial["library_goal"] == goal
        assert int(trial["target"])-int(trial["before"]) == direction
    else:
        assert not trial and path.read_bytes() == FROSTBITE_FULL


def test_max_fps_steps_and_rollback(tmp_path,monkeypatch):
    svc,path,lib,h = setup(tmp_path,monkeypatch,"max_fps")
    session(svc,lib,h,82)
    first = svc._changes(GAME)["experiment"]
    session(svc,lib,h,98)
    second = svc._changes(GAME)["experiment"]
    assert second["key"] == first["key"] and second["before"] == first["target"]
    svc.set_library_auto(False)
    session(svc,lib,h,97)
    assert value(path, first["key"]) == first["target"]
    svc.restore_all()
    assert path.read_bytes() == FROSTBITE_FULL


def test_max_cap_and_dips(tmp_path, monkeypatch):
    svc,path,lib,h = setup(tmp_path,monkeypatch,"max_fps",cap=True)
    session(svc,lib,h,60)
    assert path.read_bytes() == FROSTBITE_FULL
    last = {"library_goal":"max_fps","effect":"sube los FPS","baseline":{"fps_1pct_low_avg":70},
            "after":{"fps_1pct_low_avg":45}}
    assert not svc._performance_ok(last)
    last["after"]["fps_1pct_low_avg"] = 68
    assert not svc._performance_ok(last)  # Sin tiempos de fotograma no se acredita una mejora.



def test_fixed_precision_quality(tmp_path):
    from nexus_agent.modules.game_config import scales, verifier
    siblings = [{"key":"GstRender."+key+"Quality", "value":str(i)}
                for i,key in enumerate(("Effects","Lighting","Shadow"))]
    setting = {"key":"GstRender.ShaderQuality","value":"2.000000"}
    assert not scales.for_setting(setting, siblings[:2])
    assert not scales.for_setting(dict(setting,section="other"), siblings)
    assert not scales.for_setting(dict(setting,value="2.500000"), siblings)
    assert not scales.for_setting(dict(setting,key="GstRender.ResolutionScale"), siblings)
    step = scales.step_down(scales.for_setting(setting,siblings),setting["value"])
    assert step == "1.000000"
    raw = FROSTBITE_FULL + b"GstRender.ShaderQuality 2.000000\r\n"
    path = tmp_path/"PROFSAVE_profile"
    path.write_bytes(raw)
    backup = tmp_path/"copy"/path.name
    verifier.write_one(path,"",setting["key"],step,backup)
    assert backup.read_bytes() == raw
    assert path.read_bytes() == raw.replace(b"ShaderQuality 2.000000",b"ShaderQuality 1.000000")


def test_restore_then_remeasure(tmp_path, monkeypatch):
    svc,path,lib,h = setup(tmp_path,monkeypatch,"max_fps")
    session(svc,lib,h,82)
    session(svc,lib,h,40)
    assert path.read_bytes() == FROSTBITE_FULL
    assert not svc._changes(GAME)["experiment"]
    session(svc,lib,h,85,count=45)
    trial = svc._changes(GAME)["experiment"]
    assert trial and trial["baseline"]["fps_avg"] == 85
