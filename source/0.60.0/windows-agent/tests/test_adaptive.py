"""0.42: optimización adaptativa. Perfiles por PC y juego, aprendizaje local, causas del cuello de botella y la regla
única para conservar o restaurar un cambio probado.

TODO lo de estas pruebas es SIMULADO (equipos, muestras de juego y ajustes): no son pruebas en ordenadores ni partidas
reales. Comprueban que NEXUS no declara una mejora sin mediciones claras y que no mezcla equipos."""

from datetime import datetime, timedelta, timezone

import pytest

from conftest import simulated_pc
from nexus_agent.modules.game_config import adaptive, diagnosis, engine_ini, pcfit, verifier
from nexus_agent.modules.pc_control import hardware

from test_game_config_phase2 import samples, world
from test_hardware import fit, row
from test_ue_exe import backdate, exe_of, fill_exe

GIB = 1024 ** 3


def impact(fps_before, fps_after, low_before, low_after, verdict=None):
    v = verdict or (verifier.IMPACT_GAIN if fps_after - fps_before >= 3 else
                    verifier.IMPACT_LOSS if fps_before - fps_after >= 3 else verifier.IMPACT_NONE)
    return {"verdict": v, "fps_before": fps_before, "fps_after": fps_after, "fps_delta": round(fps_after - fps_before, 1),
            "low_before": low_before, "low_after": low_after}


# ---------------------------------------------------------------- la regla de conservar o restaurar

def test_a_change_that_raises_fps_but_worsens_the_1pct_low_is_not_kept():
    j = adaptive.judge(impact(50, 60, 40, 25), {}, {}, 1, "max_fps")
    assert j["decision"] == adaptive.REVERT and j["needs_authorization"]
    assert any("bajones" in w for w in j["warnings"])
    ok = adaptive.judge(impact(50, 60, 40, 41), {}, {}, 1, "max_fps")
    assert ok["decision"] == adaptive.KEEP and not ok["warnings"]


def test_a_change_that_raises_fps_but_costs_too_much_quality_needs_authorization():
    big_drop = impact(50, 62, 40, 45)
    assert adaptive.judge(big_drop, {}, {}, 3, "balanced")["decision"] == adaptive.REVERT     # el objetivo permite 1
    assert adaptive.judge(big_drop, {}, {}, 3, "max_fps")["decision"] == adaptive.KEEP        # MAX FPS permite 3
    assert adaptive.judge(big_drop, {}, {}, 1, "ultra")["decision"] == adaptive.REVERT        # ULTRA no baja nada


def test_stutter_spikes_and_unclear_results_are_never_kept():
    spikes = adaptive.judge(impact(50, 60, 40, 40), {"worst_frame_ms": 30}, {"worst_frame_ms": 60}, 1, "auto")
    assert spikes["decision"] == adaptive.REVERT and any("tirones" in w for w in spikes["warnings"])
    unclear = adaptive.judge(impact(50, 52, 40, 40, verifier.IMPACT_UNCLEAR), {}, {}, 1, "auto")
    assert unclear["decision"] == adaptive.UNCLEAR
    none = adaptive.judge(impact(50, 50.5, 40, 40), {}, {}, 1, "auto")
    assert none["decision"] == adaptive.REVERT and "Sin una diferencia" in none["reasons"][0]
    steadier = adaptive.judge(impact(50, 50.5, 30, 40), {}, {}, 1, "auto")
    assert steadier["decision"] == adaptive.KEEP                               # menos bajones sin perder media


def test_resources_before_and_after_are_reported_as_measured():
    before = {"gpu_percent": 98, "cpu_percent": 40, "vram_used_gb": 9.5, "ram_percent": 60, "frametime_ms": 20}
    after = {"gpu_percent": 90, "cpu_percent": 42, "vram_used_gb": 8.0, "ram_percent": 60, "frametime_ms": 16}
    j = adaptive.judge(impact(50, 62, 40, 44), before, after, 1, "auto")
    assert j["resources"]["VRAM"]["delta"] == -1.5 and j["resources"]["Frametime"]["after"] == 16
    assert j["basis"] == adaptive.MEASURED


def test_quality_drop_is_measured_when_known_and_estimated_when_not():
    assert adaptive.visual_drop("3", "1") == (2, "medido: valor de antes y después")
    drop, how = adaptive.visual_drop(None, "1")
    assert drop == 2 and how.startswith("estimado")
    assert adaptive.visual_drop(None, "0")[0] == 2                              # apagar algo visible
    assert adaptive.visual_drop(None, "1024")[0] is None                       # no es un nivel de calidad
    assert adaptive.visual_drop("1", "3")[0] == 0                              # sube la calidad


# ---------------------------------------------------------------- AUTO AI con la regla nueva

def _rows(fps, low, start, n=15):
    return [{"ts": (start + timedelta(seconds=6 * i)).isoformat(), "fps": fps, "fps_1pct_low": low,
             "gpu_usage_percent": 96, "vram_used_bytes": 1, "vram_total_bytes": 2} for i in range(n)]


def test_auto_ai_removes_a_variable_that_raised_fps_but_made_stutter_worse_and_learns_it(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    path = ini.parent / "Engine.ini"
    now = datetime.now(timezone.utc)
    history.extend(_rows(45.0, 36.0, now - timedelta(seconds=900)))
    one = service.auto_game("steam-9")
    assert one["explore"]["started"]["cvar"] == "gq.ShadowQualityLevel"
    backdate(service, 300)
    history.extend(_rows(60.0, 20.0, now - timedelta(seconds=200)))        # más FPS, pero bajones mucho peores
    two = service.auto_game("steam-9")
    decision = next(d for d in two["explore"]["decisions"] if "gq.ShadowQualityLevel=1" in d)
    assert "se quita" in decision and "bajones" in decision
    assert "gq.shadowqualitylevel" not in engine_ini.read(path)
    pc = hardware.fingerprint(hardware.summary(hardware.inventory()))
    learned = service.profiles.results(pc, "steam-9")
    shadow = next(e for e in learned if "gq.ShadowQualityLevel" in e["keys"])
    assert shadow["kept"] is False and shadow["decision"] == adaptive.REVERT and shadow["basis"] == "measured"
    profile = service.profiles.load(pc, "steam-9")
    assert profile["initial"]["settings"] and profile["hardware"]["gpu_name"] == "NVIDIA GeForce RTX 3060"


def test_auto_ai_does_not_test_what_would_cut_quality_beyond_the_goal(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    history.extend(samples(15, 30.0, datetime.now(timezone.utc) - timedelta(seconds=900)))
    balanced = service.auto_game("steam-9", "balanced")                     # permite 1 nivel; probar «1» son 2
    assert balanced["explore"]["started"] is None
    assert not (ini.parent / "Engine.ini").exists()


# ---------------------------------------------------------------- perfiles por PC y aprendizaje local

def test_results_from_another_pc_are_never_used_as_this_pcs(tmp_path, monkeypatch):
    store = adaptive.ProfileStore(tmp_path)
    hw = {"gpu_name": "A"}
    store.ensure("pc-a", "g1", hardware=hw, settings=[{"key": "k", "value": "1"}], measure={}, build="1")
    store.add("pc-a", "g1", {"setting": "Sombras", "keys": ["sg.ShadowQuality"], "category": "Sombras",
                             "decision": "keep", "kept": True, "fps_delta": 8.0})
    assert len(store.results("pc-a", "g1")) == 1 and store.results("pc-b", "g1") == []
    # un perfil copiado a mano a la carpeta de otro PC no cuenta: la huella va dentro
    other = store.path("pc-b", "g1")
    other.parent.mkdir(parents=True)
    other.write_text(store.path("pc-a", "g1").read_text(encoding="utf-8"), encoding="utf-8")
    assert store.results("pc-b", "g1") == []


def test_learning_can_be_turned_off_and_erased(tmp_path):
    store = adaptive.ProfileStore(tmp_path)
    store.ensure("pc", "g", hardware={}, settings=[], measure={}, build=None)
    store.add("pc", "g", {"setting": "x", "keys": ["x"], "decision": "keep"})
    store.set_enabled(False)
    assert store.results("pc", "g") == [] and not store.add("pc", "g", {"setting": "y"})
    assert store.ensure("pc", "g2", hardware={}, settings=[], measure={}, build=None) is None
    store.set_enabled(True)
    assert len(store.results("pc", "g")) == 1                                # apagado no borra
    assert store.erase("g") == 1 and store.results("pc", "g") == []
    store.ensure("pc", "h", hardware={}, settings=[], measure={}, build=None)
    assert store.erase() == 1 and store.summary()["profiles"] == 0


def test_learning_api_needs_confirmation_to_erase(tmp_path):
    from fastapi.testclient import TestClient
    from nexus_agent.api.app import create_app
    from nexus_agent.core.module import ModuleRegistry
    from nexus_agent.modules.game_config import GameConfigModule
    service, *_ = world(tmp_path)
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    assert client.get("/api/v1/game_config/learning").json()["enabled"] is True
    assert client.post("/api/v1/game_config/learning", json={"enabled": False}).json()["enabled"] is False
    assert client.post("/api/v1/game_config/learning/erase", json={}).status_code == 400
    assert client.post("/api/v1/game_config/learning/erase", json={"confirm": True}).status_code == 200
    assert client.post("/api/v1/game_config/learning/erase", json={"game_id": "no-existe", "confirm": True}).status_code == 404


def test_what_this_pc_measured_changes_the_recommendation(pc_fixture):
    inv = pc_fixture()
    kept = [{"pc": "x", "basis": "measured", "keys": ["sg.ShadowQuality"], "category": "Sombras", "decision": "keep",
             "kept": True, "fps_delta": 7.5, "low_delta": 1.0, "at": "2026-11-26T10:00:00"}]
    worse = [{**kept[0], "decision": "revert", "kept": False, "warnings": ["Empeora los bajones: …"]}]
    shadows = {**row("Sombras", "3", "1"), "file": {"key": "sg.ShadowQuality"}}
    estimated = fit(inv, [shadows])["recommendations"][0]
    assert estimated["basis"] == "estimated" and estimated["measured"] is None and estimated["status"] == "untested"
    good = pcfit.build(hardware.summary(inv), {"rows": [shadows], "diagnosis": {"available": False}},
                       game_drive=None, tech={}, game_tech={}, history=[], since=None, build_id=None, pc="x",
                       previous_pc=None, learned=kept)["recommendations"][0]
    assert good["status"] == "recommended" and good["confidence"] == "alta" and "+7.5 FPS" in good["measured"]
    assert good["benefit"] == good["measured"]                                # nada de «sin medir» si hay medición
    bad = pcfit.build(hardware.summary(inv), {"rows": [shadows], "diagnosis": {"available": False}},
                      game_drive=None, tech={}, game_tech={}, history=[], since=None, build_id=None, pc="x",
                      previous_pc=None, learned=worse)["recommendations"][0]
    assert bad["status"] == "not_recommended" and "bajones" in bad["reason"]
    assert good["relieves"] == ["gráfica", "procesador", "memoria de vídeo"]


@pytest.fixture
def pc_fixture(monkeypatch):
    def make(**kw):
        static, live = simulated_pc(**kw)
        monkeypatch.setattr(hardware, "READERS", {"static": lambda: static, "live": lambda: live})
        return hardware.inventory(force=True)
    return make


# ---------------------------------------------------------------- causas del cuello de botella

def _play(n, **values):
    t0 = datetime(2026, 11, 26, 10, tzinfo=timezone.utc)
    base = {"fps": 60, "fps_1pct_low": 50, "gpu_usage_percent": 70, "cpu_max_core_percent": 50,
            "ram_usage_percent": 50, "vram_used_bytes": 4 * GIB, "vram_total_bytes": 8 * GIB}
    return [{**base, **values, "ts": (t0 + timedelta(seconds=6 * i)).isoformat()} for i in range(n)]


def status_of(rows, cause):
    return next(c["status"] for c in diagnosis.diagnose(rows)["causes"] if c["cause"] == cause)


def test_too_few_samples_say_so_instead_of_guessing():
    d = diagnosis.diagnose(_play(5))
    assert not d["available"] and d["causes"][0]["status"] == "no_data"


def test_gpu_and_cpu_limits_need_to_be_consistent():
    assert status_of(_play(30, gpu_usage_percent=98), "gpu") == "confirmed"
    assert status_of(_play(30, gpu_usage_percent=70, cpu_max_core_percent=97), "cpu") == "confirmed"
    assert status_of(_play(30, gpu_usage_percent=98), "cpu") == "ruled_out"


def test_high_vram_or_ram_use_alone_is_not_a_confirmed_bottleneck():
    full_smooth = _play(30, vram_used_bytes=int(7.8 * GIB), fps=60, fps_1pct_low=50)
    assert status_of(full_smooth, "vram") == "probable"
    full_stutter = _play(30, vram_used_bytes=int(7.8 * GIB), fps=60, fps_1pct_low=20)
    assert status_of(full_stutter, "vram") == "confirmed"
    assert status_of(_play(30, ram_usage_percent=95, fps_1pct_low=20), "ram") == "confirmed"
    assert status_of(_play(30, ram_usage_percent=95), "ram") == "probable"
    # y pcfit no trata «probable» de memoria como algo que justifique bajar texturas con confianza
    press = pcfit.pressures({}, diagnosis.diagnose(full_smooth), None, None, None)
    assert "vram" not in press


def test_real_thermal_limit_needs_the_throttle_signal():
    assert status_of(_play(30, gpu_temperature_c=86, gpu_thermal_slowdown=True), "thermal") == "confirmed"
    assert status_of(_play(30, gpu_temperature_c=86, gpu_thermal_slowdown=False), "thermal") == "ruled_out"
    assert status_of(_play(30, gpu_temperature_c=86), "thermal") == "probable"   # sin la señal, solo probable


def test_an_fps_cap_is_told_apart_from_a_weak_pc():
    assert status_of(_play(30, fps=60, gpu_usage_percent=55), "fps_cap") == "confirmed"


def test_storage_is_only_probable_with_a_hard_disk_and_measured_stutter():
    assert pcfit.storage_cause("NVMe", {})["status"] == "ruled_out"
    assert pcfit.storage_cause("HDD", {"frametime_ms": 16, "worst_frame_ms": 120})["status"] == "probable"
    assert pcfit.storage_cause("HDD", {"frametime_ms": 16, "worst_frame_ms": 20})["status"] == "ruled_out"
    assert pcfit.storage_cause("HDD", {})["status"] == "no_data"


# ---------------------------------------------------------------- equipos y resoluciones distintas (simulados)

@pytest.mark.parametrize("screen,expected", [((1920, 1080, 60), "not_recommended"), ((3840, 2160, 60), "recommended")])
def test_the_same_vram_gets_different_advice_at_different_resolutions(pc_fixture, screen, expected):
    inv = pc_fixture(vram_gb=8, screen=screen)
    result = fit(inv, [row("Texturas", "3 · Épico", "1 · Medio")])
    assert result["recommendations"][0]["status"] == expected


def test_a_laptop_on_battery_and_little_ram_are_reported(pc_fixture):
    inv = pc_fixture(chassis=10, battery={"percent": 50, "plugged": False}, ram_gb=8)
    result = fit(inv, [row("Sombras", "3", "1")])
    texts = " ".join(f["text"] for f in result["findings"])
    assert "batería" in texts and "RAM" in texts


def test_the_guide_result_warns_when_a_gain_makes_stutter_worse():
    from nexus_agent.modules.game_config import guide
    step = {"name": "Sombras", "status": guide.MEASURED, "before_text": "Épico", "target_text": "Alto",
            "result": {"fps_delta": 9.0, "verdict": "MEJORA"},
            "judgement": adaptive.judge(impact(50, 59, 40, 25), {}, {}, 1, "auto")}
    line = guide.result_line(step)
    assert "+9.0 FPS" in line and "Empeora los bajones" in line


def test_learning_off_never_stops_auto_ai_and_stores_nothing_new(tmp_path):
    """Auditoría de la Beta: apagar el aprendizaje solo deja de guardar; AUTO AI sigue optimizando igual."""
    from test_ue_exe import exe_of, fill_exe
    service, ini, library, history, _, _ = world(tmp_path)
    fill_exe(exe_of(library))
    service.set_learning(False)
    history.extend(_rows(45.0, 36.0, datetime.now(timezone.utc) - timedelta(seconds=900)))
    done = service.auto_game("steam-9")
    assert done["explore"]["started"]["cvar"] == "gq.ShadowQualityLevel"          # optimiza igual
    assert done["pc"]["available"]                                               # y usa el hardware
    service.pc_fit("steam-9")
    root = service.root
    assert not (root / "profiles").exists() and not (root / "pcfit").exists()   # sin datos nuevos de aprendizaje
