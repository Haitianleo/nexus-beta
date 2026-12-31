import pytest

from nexus_agent.modules.game_config import GameConfigService, rapid, verifier


def rows(fps, swing=0, low=40, dips=0):
    return [dict(ts=str(i+10), fps=fps + (-1)**i * swing, fps_1pct_low=low + (-1)**i * dips,
                 _frames={str(1000/(low+(-1)**i*dips)): 2,
                          str((200000/(fps+(-1)**i*swing)-2000/(low+(-1)**i*dips))/198):198} if low else None,
                 gpu_usage_percent=99) for i in range(30)]


@pytest.mark.parametrize("fps,swing,result", [(65, 18, "ACEPTADO"), (55, 18, "ACEPTADO"),
                                              (65, 1, "VERIFICADO"), (55, 1, "VERIFICADO")])
def test_measurement(monkeypatch, fps, swing, result):
    monkeypatch.setattr(verifier, "read_value", lambda *_: "1")
    experiment = dict(file="test.ini", section="Video", key="Shadows", target="1", written_at="0",
                      baseline=verifier.fps_stats(rows(60)))
    last = verifier.evaluate(experiment, rows(fps, swing), False)
    assert last["result"] == result
    assert (last["effect"] == "resultado incierto") == (swing == 18)


@pytest.mark.parametrize("goal", ["max_fps", "auto", "balanced"])
def test_low_protection(goal):
    svc = object.__new__(GameConfigService)
    sample = rows(70, low=32)
    trial = dict(baseline=verifier.fps_stats(rows(60)), effect="sube los FPS", library_goal=goal)
    for data in (sample, rows(70)[:1] + rows(70, low=0)[1:]):
        after = verifier.fps_stats(data)
        assert not svc._performance_ok(dict(trial, after=after))
        assert not rapid.improved(trial, after, True)
    assert not svc._performance_ok(dict(trial, after=verifier.fps_stats(rows(70))))
    assert svc._performance_ok(dict(trial, after=verifier.fps_stats(rows(70,low=45))))


def test_clearer_lows():
    last = dict(baseline=verifier.fps_stats(rows(60)), fps_delta=0)
    for dips in [0, 14]:
        last["after"] = verifier.fps_stats(rows(60, low=45, dips=dips))
        assert GameConfigService._steadier(last) == (dips == 0)
