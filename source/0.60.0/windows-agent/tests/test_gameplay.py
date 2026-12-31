"""FPS solo de juego real: sin cargas, arranque ni Alt+Tab (lo visto en Phantom Blade Zero)."""

from nexus_agent.modules.game_center.gameplay import gameplay_rows, why_not_gameplay
from nexus_agent.modules.game_center.recorder import PerformanceRecorder


def test_each_kind_of_sample_that_is_not_gameplay_is_named():
    assert why_not_gameplay({"fps": None}) == "sin FPS"
    assert why_not_gameplay({"fps": 60, "foreground": False}) == "juego en segundo plano"
    assert why_not_gameplay({"fps": 60, "session_seconds": 12}) == "primeros segundos de la partida"
    assert why_not_gameplay({"fps": 4.5, "fps_1pct_low": 0.4, "max_frame_ms": 2400}) == "pantalla de carga"
    # Historial antiguo, sin fotograma más largo: un 1 % bajo de menos del 10 % de la media es una carga
    assert why_not_gameplay({"fps": 4.5, "fps_1pct_low": 0.4}) == "pantalla de carga"
    assert why_not_gameplay({"fps": 59.6, "fps_1pct_low": 52.0, "foreground": True, "session_seconds": 300,
                             "max_frame_ms": 31.0}) is None
    # Un tirón real de juego (menos de 1 s) sí cuenta
    assert why_not_gameplay({"fps": 31.9, "fps_1pct_low": 3.7, "max_frame_ms": 270.0}) is None


def test_summary_ignores_loading_start_and_background_and_reports_the_typical_1pct_low(tmp_path):
    history = tmp_path / "history"
    history.mkdir()
    rows = ([{"ts": f"2026-11-20T11:49:{i:02d}+00:00", "fps": 60.0, "fps_1pct_low": 55.0,
              "foreground": True, "session_seconds": 60 + i, "max_frame_ms": 25.0} for i in range(20)]
            + [{"ts": "2026-11-20T11:53:01+00:00", "fps": 4.5, "fps_1pct_low": 0.4, "max_frame_ms": 2400.0},
               {"ts": "2026-11-20T11:53:06+00:00", "fps": 140.0, "fps_1pct_low": 120.0, "session_seconds": 5},
               {"ts": "2026-11-20T11:53:11+00:00", "fps": 30.0, "fps_1pct_low": 1.2, "foreground": False},
               {"ts": "2026-11-20T11:53:16+00:00", "fps": 50.0, "fps_1pct_low": 9.0, "foreground": True,
                "session_seconds": 400, "max_frame_ms": 300.0}])
    import json
    (history / "steam-1.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    summary = PerformanceRecorder(None, history).summary("steam-1")
    assert summary["fps"]["min"] == 50.0 and summary["fps"]["max"] == 60.0 and summary["fps"]["samples"] == 21
    assert summary["fps_1pct_low"] == 55.0          # la mediana, no el peor (9.0)
    assert summary["fps_excluded"] == 3
    assert len(gameplay_rows(rows)) == 21


def test_each_sample_records_foreground_and_session_age(tmp_path):
    class Library:
        def running(self):
            return {"steam-1": [{"pid": 7, "create_time": 1000.0}]}

    class Meter:
        def measure(self, pid):
            return {"frames": 300, "fps": 60.0, "fps_1pct_low": 50.0, "max_frame_ms": 30.0}

        def stop_all_except(self, pids):
            pass

    recorder = PerformanceRecorder(Library(), tmp_path / "h", sampler=lambda: {}, fps_meter=Meter(),
                                   foreground_pid=lambda: 7, clock=lambda: 1090.0)
    row = recorder.sample_once()[0]
    assert row["foreground"] is True and row["session_seconds"] == 90 and row["max_frame_ms"] == 30.0
    other = PerformanceRecorder(Library(), tmp_path / "h2", sampler=lambda: {}, fps_meter=Meter(),
                                foreground_pid=lambda: 99, clock=lambda: 1010.0)
    row = other.sample_once()[0]
    assert row["foreground"] is False and row["session_seconds"] == 10


def test_what_engine_ini_proved_counts_everywhere_in_the_game_page(tmp_path):
    """PBZ: el trazado de rayos quitado por Engine.ini (67,4 → 81,2 FPS) salía como 0/0 y «Nada nuevo»."""
    import json

    from test_config_detector import make_service

    service, *_ = make_service(tmp_path)
    changes = tmp_path / "data" / "game_config" / "changes" / "steam-1.json"
    changes.parent.mkdir(parents=True, exist_ok=True)
    changes.write_text(json.dumps({"engine_ini": {"mode": "auto", "items": {
        "raytracing_off": {"accepted": True, "verified": True, "fps_before": 67.4, "fps_after": 81.2},
        "try:gq.lightingqualitylevel": {}}}}), encoding="utf-8")
    report = service.analyze("steam-1")
    assert report["in_force"] == [{"source": "engine_ini", "name": "Trazado de rayos", "verified": True,
                                   "fps_before": 67.4, "fps_after": 81.2}]
    assert report["engine_counts"] == {"accepted": 1, "verified": 1}
    verified = next(s for s in report["ladder"]["steps"] if s["name"] == "VERIFICADO")
    assert verified["done"] and "Trazado de rayos (por Engine.ini)" in verified["detail"]


def test_smart_graphics_names_unity_games_instead_of_a_dash(tmp_path):
    from nexus_agent.modules.game_config import detector

    class Game:
        install_dir = tmp_path / "Muck"

    (Game.install_dir / "Muck_Data").mkdir(parents=True)
    (Game.install_dir / "UnityPlayer.dll").write_bytes(b"")
    (Game.install_dir / "Muck_Data" / "app.info").write_text("Dani\nMuck\n", encoding="utf-8")
    assert detector.Detector.engine(Game()) == "Unity"


def test_standard_1pct_low_uses_every_gameplay_frame_and_only_when_frame_times_were_kept(tmp_path):
    import json

    from nexus_agent.modules.game_center.gameplay import one_percent_low

    # 990 fotogramas a 16,7 ms (60 FPS) y 10 tirones de 50 ms: el 1 % más lento son esos 10 → 20 FPS
    assert one_percent_low([{"16.7": 495}, {"16.7": 495, "50.0": 10}]) == 20.0
    assert one_percent_low([{"16.7": 50}]) is None                     # menos de 100 fotogramas
    history = tmp_path / "h"
    history.mkdir()
    good = {"fps": 60.0, "fps_1pct_low": 40.0, "foreground": True, "session_seconds": 100, "max_frame_ms": 50.0}
    rows = [{**good, "ts": "a"}, {**good, "ts": "b"},
            {"ts": "c", "fps": 4.5, "fps_1pct_low": 0.4, "max_frame_ms": 2400.0}]     # carga: no cuenta
    (history / "g.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    recorder = PerformanceRecorder(None, history)
    assert recorder.summary("g")["fps_low_method"] == "typical"         # sin tiempos guardados: «FPS bajos típicos»
    (history / "g.frames.jsonl").write_text("\n".join(json.dumps(x) for x in (
        {"ts": "a", "hist": {"16.7": 495}}, {"ts": "b", "hist": {"16.7": 495, "50.0": 10}},
        {"ts": "c", "hist": {"2400.0": 1}})), encoding="utf-8")
    summary = recorder.summary("g")
    assert summary["fps_low_method"] == "1pct" and summary["fps_1pct_low"] == 20.0      # la carga no entra


def test_history_and_frame_times_have_a_size_limit_and_old_lines_go_away(tmp_path, monkeypatch):
    from nexus_agent.modules.game_center import recorder as rec

    monkeypatch.setattr(rec, "FRAMES_MAX_BYTES", 2000)
    monkeypatch.setattr(rec, "FRAMES_KEEP", 5)
    monkeypatch.setattr(rec, "HISTORY_MAX_BYTES", 3000)
    monkeypatch.setattr(rec, "HISTORY_KEEP", 7)

    class Library:
        def running(self):
            return {"g": [{"pid": 7, "create_time": 1.0}]}

    class Meter:
        def measure(self, pid):
            return {"frames": 300, "fps": 60.0, "fps_1pct_low": 50.0, "max_frame_ms": 30.0,
                    "hist": {f"{16 + i / 10:.1f}": 10 for i in range(30)}}

        def stop_all_except(self, pids):
            pass

    recorder = rec.PerformanceRecorder(Library(), tmp_path, sampler=lambda: {"pad": "x" * 200}, fps_meter=Meter())
    for _ in range(60):
        recorder.sample_once()
    frames = (tmp_path / "g.frames.jsonl").read_text(encoding="utf-8").splitlines()
    history = (tmp_path / "g.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(frames) <= 5 + 10 and (tmp_path / "g.frames.jsonl").stat().st_size <= 2000 + 1000
    assert len(history) <= 7 + 10 and (tmp_path / "g.jsonl").stat().st_size <= 3000 + 1000
