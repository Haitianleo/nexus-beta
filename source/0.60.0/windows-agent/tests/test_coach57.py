"""Regresiones de NEXUS Dev. Estas pruebas usan juegos y controladores simulados."""
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from nexus_agent.modules.game_config import GameConfigModule, ConfigError, verifier
from nexus_agent.modules.game_config.coach import compare, timing, repeated
from test_game_optimize import setup
from test_game_config_phase2 import samples
from test_gpu_session import amd_world

GAME = "steam-9"


def rows(avg, low, count=24, seconds=0):
    at = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    hist = {str(1000/low): 2, str((200000/avg-2000/low)/198): 198} if low else None
    return [dict(r, fps_1pct_low=low, _frames=hist) for r in samples(count, avg, at)]


def stats(avg, low):
    return verifier.fps_stats(rows(avg, low))


@pytest.mark.parametrize("initial,previous,current,choice", [
    (60, 58, 56, "review"), (60, 58, 57, "keep"), (60, 72, 68.4, "keep"),
    (60, 72, 68, "review"), (40, 40, 37.99, "review"), (40, 40, 38, "keep"),
])
def test_ceiling(initial, previous, current, choice):
    data = {"initial": stats(initial, 25), "accepted": stats(previous, 26)}
    assert compare(data, stats(previous, 26), stats(current, 37))["state"] == choice


def test_confidence():
    assert verifier.evaluate_change(stats(60, 42), stats(75, 28))["state"] == "restore"
    assert verifier.evaluate_change(stats(60, 42), stats(75, 0))["state"] == "pending"
    assert verifier.evaluate_change(stats(60, 42), stats(60, 42))["state"] == "flat"
    assert not repeated(rows(60, 50))
    assert repeated(rows(60, 25))
    sample = [dict(r, foreground=True, session_seconds=51, gpu_usage_percent=None, _frames={"20": 200})
              for r in rows(60, 25)]
    real = verifier.fps_stats(sample)
    assert real["low_method"] == "1pct" and real["fps_1pct_low_avg"] == 50
    assert verifier.evaluate_change(verifier.fps_stats([dict(r,_frames=None) for r in rows(60,25)]), real)["state"] == "pending"
    short = verifier.fps_stats([*rows(11, 5, 1), *[dict(r, foreground=False) for r in rows(11, 5, 5)]])
    assert short["samples"] == 1 and sum(short["excluded"].values()) == 5 and not short["enough"]


def rig(folder):
    s, path, lib, h, *_ = setup(folder)
    s._pc = lambda: ("test-pc", {})
    return s, path, lib, h


def test_modes_permission_and_reference(tmp_path):
    s, path, lib, h = rig(tmp_path)
    orig = path.read_bytes()
    app = FastAPI()
    app.include_router(GameConfigModule(s).router())
    with TestClient(app) as client:
        url = "/games/steam-9/automation"
        assert client.post(url, json={"action": "live"}).status_code == 400
        assert client.post(url, json={"action": "inject", "confirm": True}).status_code == 422
        s.set_library_auto(True)
        for mode in ["close", "live", "suggest", "measure"]:
            assert client.post(url, json={"action": mode, "confirm": True}).status_code == 200
        assert not s.optimize_plan(GAME)["library_auto"]
    h.extend(rows(60, 35))
    s.on_game_closed(GAME)
    plan = s.optimize_plan(GAME)
    assert plan["coach"]["mode"] == "suggest"
    assert plan["coach"]["baseline"]["fps_avg"] == 60
    assert path.read_bytes() == orig
    assert plan["coach"]["live"] == []
    assert "close" in {r["timing"] for r in plan["rows"]}
    assert timing({"locked": True, "changes": True}) == "blocked"


def start_auto(folder):
    s, path, lib, h = rig(folder)
    orig = path.read_bytes()
    s.coach.command(GAME, "close", "max_fps")
    h.extend(rows(60, 30, seconds=-200))
    s.on_game_closed(GAME)
    assert path.read_bytes() != orig
    assert s._changes(GAME)["coach"]["trial"]["automatic"]
    return s, path, lib, h, orig


def test_two_short_sessions_restore_only_one_key(tmp_path):
    s, path, lib, h, orig = start_auto(tmp_path)
    h.extend(rows(62, 45, 3))
    s.on_game_closed(GAME)
    assert s.optimize_plan(GAME)["coach"]["sessions"] == 1
    s.settle(GAME)
    assert s.optimize_plan(GAME)["coach"]["sessions"] == 1
    s2, _, _, h2 = rig(tmp_path / "copy")
    s2.root, s2._locations, s2.library = s.root, s._locations, s.library
    h2.extend(h + rows(62, 45, 3, 60))
    s2.on_game_closed(GAME)
    data = s2._changes(GAME)["coach"]
    assert data["select"] and data["trial"]["sessions"] == 2
    assert not data.get("outcomes")
    s.coach.command(GAME, "undo", "max_fps")
    assert path.read_bytes() == orig


def test_manual_change_and_revocation_win(tmp_path):
    s, path, lib, h, orig = start_auto(tmp_path)
    path.write_bytes(orig.replace(b"ShadowQuality=3", b"ShadowQuality=0"))
    manual = path.read_bytes()
    h.extend(rows(75, 51))
    s.on_game_closed(GAME)
    assert s._changes(GAME)["coach"]["status"] == "cancelled"
    assert path.read_bytes() == manual
    s, path, lib, h, _ = start_auto(tmp_path / "second")
    latest = path.read_bytes()
    s.coach.command(GAME, "suggest", "auto")
    h.extend(rows(55, 25))
    s.on_game_closed(GAME)
    assert path.read_bytes() == latest
    assert not s._changes(GAME)["coach"].get("trial")


def test_immediate_has_no_false_gain(tmp_path):
    s, path, lib, h = rig(tmp_path)
    plan = s.coach.once(GAME, "max_fps")
    assert plan["coach"]["trial"]
    lib.open = True
    with pytest.raises(ConfigError):
        s.coach.once(GAME, "auto")
    lib.open = False
    h.extend(rows(70, 50))
    s.on_game_closed(GAME)
    c = s._changes(GAME)["coach"]
    assert c["result"]["state"] == "baseline" and c["initial"]["fps_avg"] == 70
    assert not c.get("outcomes")


def test_live_requires_adapter_verification_and_exclusive_session(tmp_path):
    s, lib, fake, history, _ = amd_world(tmp_path)
    s._pc = lambda: ("test", {})
    s.coach.command(GAME, "live", "max_fps")
    lib.open = True
    history.extend(rows(60, 28))
    s.coach.watching({GAME})
    assert not fake.sets
    driver = s._gpu_drivers["AMD"]
    driver.verified_live = lambda gid, key, value: gid == GAME and key == "anti_lag" and value == 1
    history.extend(rows(60, 28, seconds=200))
    s.coach.watching({GAME, "second"})
    assert not fake.sets
    s.coach.conflicts.clear()
    s.coach.watching({GAME})
    assert fake.state["anti_lag"] == 1
    assert s._changes(GAME)["coach"]["trial"]["transient"]
    s.coach.command(GAME, "suggest", "auto")
    assert fake.state["anti_lag"] == 0 and not s._session()


def test_acceptance_preserves_initial_and_rejects_cumulative_drop(tmp_path):
    s, path, lib, h, original = start_auto(tmp_path)
    h.extend(rows(58, 45))
    s.on_game_closed(GAME)
    c = s._changes(GAME)
    info = c["coach"]
    assert info["status"] == "keep"
    assert info["initial"]["fps_avg"] == 60 and info["accepted"]["fps_avg"] == 58
    assert info["outcomes"][-1]["state"] == "keep"
    s.coach.begin(lib.game, c, stats(58, 45), [], "Perfil", since=h[-1]["ts"])
    h.extend(rows(56, 53, seconds=250))
    s.on_game_closed(GAME)
    c = s._changes(GAME)
    assert c["coach"]["result"]["state"] == "review"
    assert c["coach"]["accepted"]["fps_avg"] == 58
    s.erase_learning(GAME)
    assert not s._changes(GAME)["coach"].get("accepted")


def test_no_shadow_reduction_on_cpu_limit(tmp_path):
    s, path, lib, h = rig(tmp_path)
    original = path.read_bytes()
    s.coach.command(GAME, "live", "max_fps")
    h.extend([dict(r, gpu_usage_percent=55, cpu_max_core_percent=99) for r in rows(55, 22)])
    s.on_game_closed(GAME)
    assert path.read_bytes() == original
    assert not s._changes(GAME)["coach"].get("trial")


def test_external_game_uses_known_scale_and_restores(tmp_path):
    from test_non_unreal_settings import world, FROSTBITE_FULL
    s, path, lib, h = world(tmp_path, "PROFSAVE_profile", FROSTBITE_FULL)
    s._pc = lambda: ("test", {})
    s.coach.command("steam-7", "close", "balanced")
    h.extend(rows(55, 22, seconds=-180))
    s.on_game_closed("steam-7")
    assert path.read_bytes() != FROSTBITE_FULL
    h.extend(rows(58, 15))
    s.on_game_closed("steam-7")
    assert s._changes("steam-7")["coach"]["result"]["state"] == "restore"
    s.coach.command("steam-7", "undo", "balanced")
    assert path.read_bytes() == FROSTBITE_FULL


def test_one_game_never_borrows_live_validation(tmp_path):
    s, lib, fake, h, _ = amd_world(tmp_path)
    driver = s._gpu_drivers["AMD"]
    driver.info = lambda: {"gpu": "TestGPU", "version": "1", "available": True}
    assert not driver.verified_live(GAME, "anti_lag", 1)
    driver.LIVE_VALIDATIONS = {(GAME, "TestGPU", "1", "anti_lag", 1)}
    assert driver.verified_live(GAME, "anti_lag", 1)
    assert not driver.verified_live("steam-10", "anti_lag", 1)
    assert not driver.verified_live(GAME, "anti_lag", 0)


def test_whole_restore_leaves_manual_edits(tmp_path):
    s, path, lib, h, orig = start_auto(tmp_path)
    path.write_bytes(path.read_bytes().replace(b"TextureQuality=2", b"TextureQuality=0"))
    assert not s.optimize_restore(GAME)["problems"]
    assert path.read_bytes() == orig.replace(b"TextureQuality=2", b"TextureQuality=0")
    s, path, lib, h, orig = start_auto(tmp_path / "own")
    path.write_bytes(orig.replace(b"ShadowQuality=3", b"ShadowQuality=0"))
    assert not s.optimize_restore(GAME)["problems"]
    assert path.read_bytes() == orig.replace(b"ShadowQuality=3", b"ShadowQuality=0")


def test_no_telemetry_counts_only_real_closures(tmp_path):
    s, path, lib, h, orig = start_auto(tmp_path)
    for number in (1, 2):
        s._session_floor[GAME] = (datetime.now(timezone.utc) + timedelta(minutes=number)).isoformat()
        s.on_game_closed(GAME)
        s.on_game_closed(GAME)
        c = s._changes(GAME)["coach"]
        assert c["trial"]["sessions"] == number
    assert c["select"] and c["status"] == "review"
    s.coach.command(GAME, "undo", "auto")
    assert path.read_bytes() == orig


def test_immediate_multiple_options_keeps_later_manual_value(tmp_path):
    s, path, lib, h = rig(tmp_path)
    s.coach.once(GAME, "max_fps")
    manual = path.read_bytes().replace(b"ShadowQuality=1", b"ShadowQuality=0")
    path.write_bytes(manual)
    s.optimize_restore(GAME)
    assert b"ShadowQuality=0" in path.read_bytes()


def test_pause_checks_current_trial_without_starting_new_ones(tmp_path):
    s, path, lib, h, orig = start_auto(tmp_path)
    s.pause_follow(GAME)
    c = s.optimize_plan(GAME)["coach"]
    assert c["paused"] and c["trial"] and c["mode"] == "suggest"
    h.extend(rows(59, 43))
    s.on_game_closed(GAME)
    assert s._changes(GAME)["coach"]["status"] == "keep"
    h.extend(rows(55, 24, seconds=190))
    s.on_game_closed(GAME)
    assert not s._changes(GAME)["coach"].get("trial")
    s.coach.command(GAME, "close", "auto")
    assert not s.optimize_plan(GAME)["coach"]["paused"]


def test_first_run_only_recommends(tmp_path):
    s, path, lib, h = rig(tmp_path)
    original = path.read_bytes()
    s._session_floor[GAME] = datetime.now(timezone.utc).isoformat()
    h.extend(rows(55, 24, seconds=3))
    s.on_game_closed(GAME)
    assert "Bajones" in s.optimize_plan(GAME)["coach"]["message"]
    assert path.read_bytes() == original

