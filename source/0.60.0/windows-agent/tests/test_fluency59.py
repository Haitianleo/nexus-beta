"""Dev 0.59.0. No installed game, registry, engine or live GPU required."""
import json
import pytest
from nexus_agent.modules.game_config import verifier, quality, smooth
from test_coach57 import rows, stats, rig, GAME
from test_game_config_phase2 import INI


def test_no_credit_for_mean_and_conflicting_signals():
    assert verifier.evaluate_change(stats(60,48),stats(66,52.8))["positive"]
    before = stats(60,45)
    assert verifier.evaluate_change(before,stats(68,42))["state"] == "restore"
    assert verifier.evaluate_change(before,stats(68,45))["state"] == "flat"
    for low, rate, expected in [(50,10,"keep"),(45,8,"keep"),(50,14,"restore"),
                                (50,None,"pending"),(45,8.01,"flat"),(43,7,"restore")]:
        a, b = dict(before,slow_per_min=10), dict(stats(60,low),slow_per_min=rate)
        assert verifier.evaluate_change(a,b)["state"] == expected
    assert verifier.evaluate_change(before,stats(56.999,55))["state"] == "review"
    assert verifier.evaluate_change(before,stats(57,55))["positive"]


def test_rate_uses_measured_duration_and_strict_threshold():
    a = verifier.fps_stats([dict(x,_frames={"10":99,"50":1,"51":1}) for x in rows(90,20)])
    assert a["slow_count"] == 24 and a["frames"] == 2424
    assert a["slow_per_min"] == pytest.approx(60000/(990+50+51))
    assert verifier.evaluate_change(a,dict(a,slow_ms=49))["state"] == "pending"


@pytest.mark.parametrize("bad",[None,{},{"NaN":1},{"0":2},{"25":-1},{"3000":100},{"10":True}])
def test_bad_interval_cannot_establish_success(bad):
    seq = rows(60,45)
    seq[2]["_frames"] = bad
    assert not verifier.evaluate_change(stats(55,32),verifier.fps_stats(seq))["positive"]


def test_scene_change_never_accepted():
    a = [dict(x,zone=1) for x in rows(60,45)]
    b = [dict(x,zone=2) for x in rows(69,60)]
    for seq in (b,a[:12]+b[12:]):
        assert verifier.evaluate_change(verifier.fps_stats(a),verifier.fps_stats(seq))["state"]=="pending"


def test_ordered_short_windows_keep_all_frames():
    windows = [{"zone":1,"times":[100]*59} for _ in range(12)]
    e = smooth.evidence(windows)
    assert e["low_samples"] == 7 and e["frames"] == 708
    assert e["fps_1pct_low_avg"] == 100 and e["slow_per_min"] == 0


@pytest.mark.parametrize("goal,floor",[("ultra",3),("balanced",2),("auto",1),("max_fps",0)])
def test_quality_restart(goal,floor):
    scale = {"values":list("0123")}
    current = "3"
    for _ in range(5):
        changes = json.loads(json.dumps({"coach_files":{"id":{"before":"3","target":current}}}))
        base = quality.original(changes,"id",current)
        current = quality.next_value(scale,base,current,goal) or current
    assert int(current) == floor
    assert quality.original(changes,"id","9") is None
    assert quality.next_value(scale,None,current,goal) is None


def test_switching_profile_restores_one_level_and_respects_manual_edits(tmp_path):
    s,path,lib,h = rig(tmp_path)
    path.write_text(INI.replace("ShadowQuality=3","ShadowQuality=1"))
    key, section = "sg.ShadowQuality", "ScalabilityGroups"
    ident = s._written_key(key,str(path),section)
    c = s._changes(GAME)
    c["coach_files"] = {ident:{"path":str(path),"section":section,"key":key,"before":"3","target":"1"}}
    s._save_changes(GAME,c)
    for i, (goal, expected) in enumerate([("balanced",2),("ultra",3)]):
        s.coach.command(GAME,"close",goal)
        h.extend(rows(60,50,seconds=-800+200*i))
        s.on_game_closed(GAME)
        assert f"ShadowQuality={expected}" in path.read_text()
        saved = s._changes(GAME)
        assert saved["coach_files"][ident]["before"] == "3"
        assert saved["coach_files"][ident]["target"] == str(expected)
        # Replay the next session on the fixture's clock, after this write.
        saved["coach"]["since"] = h[-1]["ts"]
        s._save_changes(GAME,saved)
    path.write_text(INI.replace("ShadowQuality=3","ShadowQuality=0"))
    h.extend(rows(65,55,seconds=-200))
    s.on_game_closed(GAME)
    assert "ShadowQuality=0" in path.read_text()


def test_recovery_requires_two_stable_windows():
    stable = [dict(x,gpu_usage_percent=60) for x in rows(60,58)]
    assert quality.headroom(stable,60)
    assert not quality.headroom(stable[:23],60)
    stable[4]["gpu_usage_percent"] = 98
    assert not quality.headroom(stable,60)


def test_mixed_never_teaches_an_individual_key(tmp_path,monkeypatch):
    s,path,lib,h = rig(tmp_path)
    learned = []
    monkeypatch.setattr(s,"_learn_test",lambda *a,**kw:learned.append(a))
    trial = [{"path":str(path),"key":"sg.ShadowQuality","section":"ScalabilityGroups",
              "before":"2","target":"3"}]
    s.coach.begin(lib.game,s._changes(GAME),stats(60,30),trial,"Perfil",mixed=True)
    h.extend(rows(65,48,seconds=2))
    s.on_game_closed(GAME)
    data = s._changes(GAME)["coach"]
    assert data["result"]["positive"] and not learned
    assert data["outcomes"][-1]["settings"] == [] and data["outcomes"][-1]["group"]


def test_pressure_keeps_auto_away_from_shadows(tmp_path):
    s,path,lib,h = rig(tmp_path)
    s.coach.command(GAME,"close","max_fps")
    h.extend(dict(x,ram_usage_percent=96) for x in rows(60,30))
    s.on_game_closed(GAME)
    assert path.read_text() == INI
