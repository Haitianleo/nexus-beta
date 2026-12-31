"""0.41: inteligencia de hardware y «Optimización recomendada para este PC».

TODOS los equipos de estas pruebas son SIMULADOS (lecturas inventadas para la prueba con `simulated_pc`): no son
pruebas en ordenadores reales. Comprueban que las recomendaciones cambian con el hardware y que lo desconocido
nunca se presenta como real."""

from datetime import datetime, timedelta, timezone

import pytest

from conftest import simulated_pc
from nexus_agent.modules.game_config import pcfit
from nexus_agent.modules.pc_control import hardware

GIB = 1024 ** 3


@pytest.fixture
def pc(monkeypatch):
    def make(**kw):
        static, live = simulated_pc(**kw)
        monkeypatch.setattr(hardware, "READERS", {"static": lambda: static, "live": lambda: live})
        return hardware.inventory(force=True)
    return make


def row(category, current, proposed, name=None, state="MODIFICABLE", risk="SAFE", method="Archivo del juego"):
    return {"name": name or category, "category": category, "current": current, "recommended": proposed,
            "changes": True, "state": state, "method": method, "risk": {"level": risk, "level_name": risk},
            "verified": False, "proof": None}


def plan(rows, diagnosis=None, fps_target=None):
    return {"rows": rows, "diagnosis": diagnosis or {"available": False, "reason": "sin muestras"},
            "fps_target": fps_target, "fps_target_enabled": bool(fps_target), "mode_name": "AUTO AI"}


def fit(inv, rows, diagnosis=None, drive="C:\\Juegos\\X", history=(), since=None, previous=None, fps_target=None):
    s = hardware.summary(inv)
    tech = {t["name"]: t["status"] for t in inv["technologies"]}
    return pcfit.build(s, plan(rows, diagnosis, fps_target), game_drive=hardware.drive_kind(s, drive), tech=tech,
                       game_tech={}, history=list(history), since=since, build_id="1", pc=hardware.fingerprint(s),
                       previous_pc=previous)


def status(result, name):
    return next(r for r in result["recommendations"] if r["setting"] == name)["status"]


GPU_BOUND = {"available": True, "limited_by": "tarjeta gráfica", "gpu_percent": 98, "samples": 40}
CPU_BOUND = {"available": True, "limited_by": "procesador (un núcleo)", "gpu_percent": 60,
             "cpu_max_core_percent": 97, "samples": 40}
CAPPED = {"available": True, "limited_by": "límite de FPS o sincronización vertical", "gpu_percent": 50, "samples": 40}


# ---------------------------------------------------------------- inventario

def test_every_value_says_where_it_comes_from_and_unknowns_stay_unknown(pc, monkeypatch):
    inv = pc()
    for group in (inv["cpu"], inv["ram"], inv["system"], *inv["gpus"], *inv["storage"]):
        for label, f in group["facts"].items():
            assert {"value", "source", "kind", "confidence", "at"} <= set(f), label
            assert (f["value"] is None) == (f["kind"] == hardware.UNKNOWN), label
    # Windows no responde a la consulta CIM: nada de rellenar con valores que parezcan reales
    static, live = simulated_pc()
    monkeypatch.setattr(hardware, "READERS", {"static": lambda: {}, "live": lambda: live})
    bare = hardware.inventory(force=True)
    assert bare["ram"]["facts"]["Tipo"]["kind"] == hardware.UNKNOWN and bare["ram"]["facts"]["Tipo"]["value"] is None
    assert bare["storage"][0]["facts"]["Tipo"]["value"] is None
    assert any("CIM" in p for p in bare["detection"]["problems"])


def test_disks_integrated_graphics_and_laptops_are_told_apart(pc):
    assert pc(disk=("NVMe", "SSD"))["storage"][0]["kind"] == "NVMe"
    assert pc(disk=("SATA", "SSD"))["storage"][0]["kind"] == "SSD SATA"
    assert pc(disk=("SATA", "HDD"))["storage"][0]["kind"] == "HDD"
    assert pc(disk=("USB", "SSD"))["storage"][0]["kind"] == "USB (externo)"
    igpu = pc(gpu="Intel(R) UHD Graphics 770", vendor="Intel", vram_gb=0, dedicated=False)
    assert igpu["gpus"][0]["integrated"] is True and hardware.summary(igpu)["gpu_integrated_only"]
    laptop = pc(chassis=10, battery={"percent": 40, "plugged": False})
    s = hardware.summary(laptop)
    assert s["portable"] and s["on_battery"]
    desktop = pc()
    assert desktop["system"]["facts"]["Batería"]["value"] == "sin batería"


@pytest.mark.parametrize("gpu,vendor,dlss,fg,fsr4", [
    ("NVIDIA GeForce RTX 3060", "NVIDIA", "supported", "unsupported", "unsupported"),
    ("NVIDIA GeForce RTX 4070", "NVIDIA", "supported", "supported", "unsupported"),
    ("NVIDIA GeForce GTX 1660 SUPER", "NVIDIA", "unsupported", "unsupported", "unsupported"),
    ("AMD Radeon RX 7800 XT", "AMD", "unsupported", "unsupported", "unsupported"),
    ("AMD Radeon RX 9070 XT", "AMD", "unsupported", "unsupported", "supported"),
    ("Intel(R) Arc(TM) A770 Graphics", "Intel", "unsupported", "unsupported", "unsupported"),
])
def test_technologies_come_from_the_real_card_not_from_files(pc, gpu, vendor, dlss, fg, fsr4):
    tech = {t["name"]: t for t in pc(gpu=gpu, vendor=vendor)["technologies"]}
    assert tech["DLSS (superresolución)"]["status"] == dlss
    assert tech["Generación de fotogramas DLSS"]["status"] == fg
    assert tech["FSR 4"]["status"] == fsr4
    assert tech["FSR (superresolución)"]["status"] == "supported"
    assert all(t["kind"] == hardware.ESTIMATED for t in tech.values())         # sale del nombre del modelo


# ---------------------------------------------------------------- recomendaciones según el hardware

@pytest.mark.parametrize("vram,expected", [(4, "recommended"), (8, "not_recommended"), (12, "not_recommended"),
                                           (16, "not_recommended")])
def test_textures_depend_on_the_video_memory(pc, vram, expected):
    result = fit(pc(vram_gb=vram, screen=(2560, 1440, 144)), [row("Texturas", "3 · Épico", "1 · Medio")])
    assert status(result, "Texturas") == expected
    if vram == 4:
        assert result["pressures"]["vram"]["basis"] == "estimated"           # sin medir: se dice que es estimado


@pytest.mark.parametrize("ram,tight", [(8, True), (16, False), (32, False), (64, False)])
def test_little_ram_is_noticed(pc, ram, tight):
    result = fit(pc(ram_gb=ram), [row("Sombras", "3", "1")])
    assert ("ram" in result["pressures"]) is tight


@pytest.mark.parametrize("disk,slow", [(("SATA", "HDD"), True), (("SATA", "SSD"), False), (("NVMe", "SSD"), False)])
def test_a_hard_disk_is_flagged_and_an_ssd_is_not(pc, disk, slow):
    result = fit(pc(disk=disk), [row("Sombras", "3", "1")])
    assert ("storage" in result["pressures"]) is slow
    assert any("HDD" in f["text"] for f in result["findings"]) is slow


def test_what_is_measured_decides_gpu_or_cpu_settings(pc):
    rows = [row("Sombras", "3", "1"), row("Distancia de dibujado", "3", "1")]
    few_cores, many_cores = pc(cores=4, threads=4), pc(cores=16, threads=32)
    gpu = fit(many_cores, rows, GPU_BOUND)
    assert status(gpu, "Sombras") == "recommended" and status(gpu, "Distancia de dibujado") == "recommended"
    cpu = fit(few_cores, rows, CPU_BOUND)
    assert status(cpu, "Distancia de dibujado") == "recommended"            # alivia el procesador
    assert status(cpu, "Sombras") == "not_recommended"                       # le quita poco al procesador
    capped = fit(many_cores, rows, CAPPED)
    assert {r["status"] for r in capped["recommendations"]} == {"not_recommended"}
    assert gpu["bottleneck"]["basis"] == "measured"
    assert fit(many_cores, rows)["bottleneck"]["value"] is None             # sin medir no hay cuello de botella


def test_without_measurements_nothing_is_promised(pc):
    result = fit(pc(), [row("Sombras", "3", "1")])
    r = result["recommendations"][0]
    assert r["status"] == "untested" and "no promete FPS" in r["benefit"]
    assert {"current", "proposed", "reason", "benefit", "visual_loss", "impact", "compatibility", "confidence",
            "restorable", "status"} <= set(r)


def test_integrated_graphics_get_gpu_relief_recommended(pc):
    igpu = pc(gpu="AMD Radeon(TM) Graphics", vendor="AMD", vram_gb=0, dedicated=False)
    assert status(fit(igpu, [row("Sombras", "3", "1")]), "Sombras") == "recommended"
    assert status(fit(pc(), [row("Sombras", "3", "1")]), "Sombras") == "untested"


def test_a_hot_laptop_is_not_asked_for_more_load(pc):
    hot = pc(chassis=10, battery={"percent": 30, "plugged": False}, slowdown=True)
    result = fit(hot, [row("Sombras", "1", "3", name="Sombras más altas"), row("Efectos", "3", "1")], GPU_BOUND)
    assert status(result, "Sombras más altas") == "not_recommended"
    assert status(result, "Efectos") == "recommended"
    assert "refrigeración" in next(r for r in result["recommendations"] if r["setting"] == "Efectos")["reason"]
    texts = " ".join(f["text"] for f in result["findings"])
    assert "batería" in texts and "voltajes" in texts


def test_dlss_on_a_card_without_it_is_not_compatible(pc):
    result = fit(pc(gpu="AMD Radeon RX 7800 XT", vendor="AMD"), [row("DLSS", "0", "2")], GPU_BOUND)
    assert status(result, "DLSS") == "incompatible"
    assert status(fit(pc(), [row("DLSS", "0", "2")], GPU_BOUND), "DLSS") == "recommended"


def test_the_same_game_gets_different_advice_on_two_pcs(pc):
    rows = [row("Texturas", "3 · Épico", "1 · Medio")]
    small, big = pc(vram_gb=4, ram_gb=8), pc(vram_gb=16, ram_gb=32)
    a, b = fit(small, rows), fit(big, rows)
    assert a["profile"]["pc"] != b["profile"]["pc"]
    assert status(a, "Texturas") != status(b, "Texturas")
    assert fit(big, rows, previous=a["profile"]["pc"])["pc_changed"]


def _rows(fps, start, n=20):
    return [{"_frames":{str(1250/fps):2, str((200000/fps-2500/fps)/198):198},"ts": (start + timedelta(seconds=6 * i)).isoformat(), "fps": fps, "fps_1pct_low": fps * 0.8,
             "gpu_usage_percent": 95, "cpu_usage_percent": 40, "vram_used_bytes": 6 * GIB, "gpu_temperature_c": 70}
            for i in range(n)]


def test_an_improvement_is_only_credited_when_it_is_clear(pc):
    t0 = datetime(2026, 11, 26, 10, tzinfo=timezone.utc)
    since = (t0 + timedelta(minutes=10)).isoformat()
    better = _rows(50, t0) + _rows(65, t0 + timedelta(minutes=11))
    same = _rows(50, t0) + _rows(50.5, t0 + timedelta(minutes=11))
    up = fit(pc(), [row("Sombras", "3", "1")], history=better, since=since)["benchmark"]
    flat = fit(pc(), [row("Sombras", "3", "1")], history=same, since=since)["benchmark"]
    assert up["credited"] and up["verdict"] == "sube" and up["before"]["fps_avg"] == 50 and up["after"]["frametime_ms"] == 15.38
    assert not flat["credited"] and ("no se atribuye" in flat["text"] or "suficientes" in flat["text"])
    assert fit(pc(), [row("Sombras", "3", "1")])["benchmark"]["available"] is False


# ---------------------------------------------------------------- en el servicio y en AUTO AI

def test_the_game_page_recommendation_reads_hardware_and_writes_nothing(tmp_path):
    from test_game_config_phase2 import world
    service, ini, *_ = world(tmp_path)
    before = ini.read_text()
    d = service.pc_fit("steam-9", "max_fps")
    assert d["profile"]["gpu"] == "NVIDIA GeForce RTX 3060" and d["hardware"]["summary"]["vram_gb"] == 12.0
    assert ini.read_text() == before and not (ini.parent / "Engine.ini").exists()
    with pytest.raises(Exception):
        service.pc_fit("steam-9", "inventado")


def test_auto_ai_explains_the_pc_and_still_respects_permissions(tmp_path):
    from test_engine_ini import teach
    from test_game_config_phase2 import samples, world
    service, ini, library, history, *_ = world(tmp_path)
    teach(service)
    history.extend(samples(20, 40.0, datetime.now(timezone.utc) - timedelta(seconds=900)))
    done = service.auto_game("steam-9", "max_fps")
    entry = done["games"][0] if "games" in done else done
    assert entry["pc"]["available"] and entry["pc"]["bottleneck"]["basis"] == "measured"
    assert "pc_held" in entry


def test_auto_ai_keeps_working_if_the_hardware_cannot_be_read(tmp_path):
    from test_game_config_phase2 import world
    service, *_ = world(tmp_path)
    service._hardware = lambda: (_ for _ in ()).throw(OSError("sin acceso"))
    done = service.auto_game("steam-9", "max_fps")
    entry = done["games"][0] if "games" in done else done
    assert entry["pc"]["available"] is False and "sin acceso" in entry["pc"]["reason"]


def test_hardware_api_is_read_only_scope():
    from nexus_agent.modules.security_core.policy import required_scope
    assert required_scope("GET", "/api/v1/pc_control/hardware") == "monitor"
    assert required_scope("GET", "/api/v1/game_config/games/x/pcfit") == "monitor"


def test_texture_filtering_is_not_treated_as_video_memory(pc):
    """Visto en la ventana con Halloween: el filtrado de texturas del controlador salía «no recomendado» por VRAM."""
    filtering = row("Texturas", "Calidad", "Alto rendimiento", name="Filtrado de texturas: calidad",
                    method="Controlador NVIDIA")
    result = fit(pc(vram_gb=10), [filtering, row("Texturas", "3 · Épico", "1 · Medio")])
    rec = next(r for r in result["recommendations"] if r["setting"] == "Filtrado de texturas: calidad")
    assert rec["category"] == "Filtrado de texturas" and "memoria de vídeo" not in rec["reason"]
    assert rec["impact"]["vram"] == "igual" and rec["status"] == "untested"
    assert status(fit(pc(vram_gb=10), [filtering], GPU_BOUND), "Filtrado de texturas: calidad") == "recommended"


def test_a_processor_running_at_its_design_temperature_is_not_a_heat_problem(pc):
    """Visto con un Ryzen 7 7700X real a 90 °C: los procesadores actuales trabajan así por diseño."""
    warm = fit(pc(cpu_temp=90), [row("Sombras", "3", "1")])
    assert "heat" not in warm["pressures"] and warm["profile"]["thermal"] == "sin límite térmico detectado"
    hot = fit(pc(cpu_temp=99), [row("Sombras", "3", "1")])
    assert "heat" in hot["pressures"] and hot["profile"]["thermal"] == "temperatura alta"
    throttling = fit(pc(slowdown=True), [row("Sombras", "3", "1")])
    assert throttling["profile"]["thermal"] == "frenando por calor"
