from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nexus_agent.modules.game_config import GameConfigModule
from test_game_config_phase2 import samples
from test_non_unreal_settings import world, FROSTBITE_FULL, value

GAME = "steam-7"


def session(svc, lib, history, fps, count=130):
    lib.open = True
    closed = {}
    opened = svc.follow_step(set(), closed, 0)
    start = datetime.now(timezone.utc) - timedelta(hours=10) + timedelta(seconds=len(history)*6 + 1)
    svc._session_floor[GAME] = (start - timedelta(seconds=1)).isoformat()
    changes = svc._changes(GAME)
    if changes.get("experiment"):
        changes["experiment"]["written_at"] = svc._session_floor[GAME]
        svc._save_changes(GAME, changes)
    history.extend(samples(count, fps, start))
    lib.open = False
    svc.follow_step(opened, closed, 15)
    svc.follow_step(set(), closed, 61)


def test_library_lifecycle(tmp_path):
    svc, path, lib, history = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    app = FastAPI()
    app.include_router(GameConfigModule(svc).router())
    with TestClient(app) as c:
        assert c.get("/library-auto").json() == {"enabled": False}
        assert c.post("/library-auto", json={"enabled": True}).status_code == 400
        assert c.post("/library-auto", json={"enabled": True, "confirm": True}).json()["enabled"]
    assert svc.optimize_plan(GAME)["library_auto"]
    session(svc, lib, history, 35)
    first = svc._changes(GAME)["experiment"]
    assert first and first["library_auto"] and path.read_bytes() != FROSTBITE_FULL
    session(svc, lib, history, 62)
    assert svc._changes(GAME)["file_tests"]["done"][first["key"]] == "kept"
    assert value(path, first["key"]) == first["target"]
    assert not svc._changes(GAME)["experiment"]
    svc.restore_all()
    assert path.read_bytes() == FROSTBITE_FULL
    assert not svc.optimize_plan(GAME)["library_auto"]
    session(svc, lib, history, 30)
    assert path.read_bytes() == FROSTBITE_FULL


def test_pause_finishes_without_new_trial(tmp_path):
    svc, path, lib, history = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    svc.set_library_auto(True)
    session(svc, lib, history, 32)
    assert path.read_bytes() != FROSTBITE_FULL
    svc.set_library_auto(False)
    session(svc, lib, history, 30)
    assert path.read_bytes() == FROSTBITE_FULL
    assert not svc._changes(GAME)["experiment"]


@pytest.mark.parametrize("fps,count,ac", [(70,130,None),(28,3,None),(29,130,"EAC")])
def test_waits_or_skips(tmp_path,fps,count,ac):
    svc, path, lib, history = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL, ac)
    svc.set_library_auto(True)
    history.extend(samples(130, 24, datetime.now(timezone.utc)-timedelta(days=2)))
    session(svc, lib, history, fps, count)
    assert path.read_bytes() == FROSTBITE_FULL



@pytest.mark.parametrize("vram,after,keep", [(12,63,True),(12,41,False),(2,None,False)])
def test_headroom_by_pc(tmp_path, monkeypatch, vram, after, keep):
    svc, path, lib, history = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    monkeypatch.setattr(svc, "_auto_fit", lambda *args: {"hardware":{"summary":{
        "vram_gb":vram, "screen":{"height":1440}}}})
    svc.set_library_auto(True)
    session(svc, lib, history, 75)
    first = svc._changes(GAME).get("experiment")
    if after is None:
        assert not first and path.read_bytes() == FROSTBITE_FULL
        return
    assert first and first["quality_target"] == 60
    assert int(first["target"]) > int(first["before"])
    svc.set_library_auto(False)
    session(svc, lib, history, after)
    assert value(path,first["key"]) == (first["target"] if keep else first["before"])
