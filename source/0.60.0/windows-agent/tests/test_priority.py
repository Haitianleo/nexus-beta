"""0.43 parte C: AUTO AI prueba primero lo que más alivia lo que limita ESTE PC.

TODOS los equipos de estas pruebas son SIMULADOS (lecturas inventadas con `simulated_pc`): gama baja, media y
alta, con gráficas NVIDIA, AMD e Intel. No son pruebas en ordenadores reales. Las partidas y sus FPS también
son simulados. Lo que comprueban: que el orden de las pruebas cambia con el PC, que sin mediciones el punto de
partida sale del hardware y va marcado como estimado, que lo medido manda sobre lo estimado y que la regla de
conservar o deshacer es la de siempre.
"""

from datetime import datetime, timedelta, timezone

import pytest

from conftest import simulated_pc
from nexus_agent.modules.game_config import locks, pcfit, priority, sheets
from nexus_agent.modules.pc_control import hardware

from test_non_unreal_settings import FROSTBITE_FULL, play, value, world

CATEGORIES = ["Sombras", "Iluminación", "Oclusión ambiental", "Reflejos", "Efectos", "Geometría y detalle",
              "Distancia de dibujado", "Antialiasing", "Texturas"]

# (gama esperada, fabricante, lecturas del PC simulado)
SIMULATED_PCS = [
    ("baja", "NVIDIA", dict(gpu="NVIDIA GeForce GTX 1050", vendor="NVIDIA", vram_gb=2, ram_gb=8, cores=4, threads=8)),
    ("baja", "AMD", dict(gpu="AMD Radeon RX 550", vendor="AMD", vram_gb=2, ram_gb=8, cores=4, threads=8)),
    ("baja", "Intel", dict(gpu="Intel(R) UHD Graphics 770", vendor="Intel", vram_gb=1, dedicated=False, ram_gb=8,
                           cores=4, threads=8)),
    ("media", "NVIDIA", dict(gpu="NVIDIA GeForce GTX 1650", vendor="NVIDIA", vram_gb=4)),
    ("media", "AMD", dict(gpu="AMD Radeon RX 6600", vendor="AMD", vram_gb=8, screen=(3840, 2160, 60))),
    ("media", "Intel", dict(gpu="Intel(R) Arc(TM) A380 Graphics", vendor="Intel", vram_gb=6, screen=(2560, 1440, 144))),
    ("alta", "NVIDIA", dict(gpu="NVIDIA GeForce RTX 4070", vendor="NVIDIA", vram_gb=12, ram_gb=32,
                            screen=(2560, 1440, 165))),
    ("alta", "AMD", dict(gpu="AMD Radeon RX 7800 XT", vendor="AMD", vram_gb=16, ram_gb=32, screen=(3840, 2160, 144))),
    ("alta", "Intel", dict(gpu="Intel(R) Arc(TM) A770 Graphics", vendor="Intel", vram_gb=16, ram_gb=32,
                           screen=(2560, 1440, 144))),
]


def use_pc(monkeypatch, **kw):
    """Pone un PC SIMULADO como el hardware que lee NEXUS."""
    static, live = simulated_pc(**kw)
    monkeypatch.setattr(hardware, "READERS", {"static": lambda: static, "live": lambda: live})
    return hardware.summary(hardware.inventory(force=True))


def names(lim, sheet=None):
    items = [{"category": c} for c in CATEGORIES if c != "Texturas" or priority.wants_textures(lim)]
    ordered, skipped = priority.order(items, lim, sheet=sheet)
    return [i["category"] for i in ordered], [i["category"] for i in skipped]


def measured(**causes):
    return {key: {"basis": pcfit.MEASURED, "status": status, "text": "medido en la prueba"} for key, status in causes.items()}


# ---------------------------------------------------------------- punto de partida estimado, por hardware

@pytest.mark.parametrize("tier,vendor,kw", SIMULATED_PCS, ids=[f"SIMULADO gama {t} {v}" for t, v, _ in SIMULATED_PCS])
def test_without_measurements_the_starting_point_comes_from_the_hardware_and_is_marked_estimated(
        monkeypatch, tier, vendor, kw):
    hw = use_pc(monkeypatch, **kw)
    assert hw["gpu_vendor"] == vendor
    lim = priority.limits({}, hw)
    assert lim["basis"] == priority.ESTIMATED and lim["tier"] == tier and not lim["skip_unhelpful"]
    ordered, skipped = names(lim)
    lines = priority.explain(lim, ordered)
    assert not skipped                                       # un estimado solo ordena: no descarta nada
    assert any("estimado" in line.lower() or "estimación" in line.lower() for line in lines)
    assert not any("Medido" in line for line in lines)
    if tier == "alta":
        assert "Texturas" not in ordered and ordered == CATEGORIES[:-1]     # nada apretado: el orden de siempre
    elif tier == "baja":
        assert ordered[0] == "Texturas" or hw["gpu_integrated_only"]        # falta memoria de vídeo: primero texturas
        assert "Texturas" in ordered
    else:
        assert "Texturas" not in ordered and ordered[0] == "Sombras"        # justa: no se gasta una partida en texturas
        assert lim["weights"] == {"vram": 1}


def test_integrated_graphics_start_with_what_unloads_the_gpu(monkeypatch):
    hw = use_pc(monkeypatch, gpu="Intel(R) UHD Graphics 770", vendor="Intel", vram_gb=1, dedicated=False, ram_gb=8)
    lim = priority.limits({}, hw)
    assert lim["weights"] == {"gpu": 2, "vram": 2, "ram": 1}
    ordered, _ = names(lim)
    assert ordered[0] == "Sombras" and "Texturas" in ordered  # descarga gráfica y algo de memoria de vídeo


def test_nothing_known_means_the_usual_order_and_says_so():
    lim = priority.limits(None, None)
    assert lim["basis"] is None and names(lim) == (CATEGORIES[:-1], [])
    assert priority.explain(lim, [])[0].startswith("Sin datos del hardware")


# ---------------------------------------------------------------- lo medido manda

def test_measured_video_memory_puts_textures_first(monkeypatch):
    hw = use_pc(monkeypatch)                                 # RTX 3060 de 12 GB simulada: por hardware iría sobrada
    assert priority.limits({}, hw)["weights"] == {}
    lim = priority.limits(measured(vram="confirmed"), hw)
    ordered, _ = names(lim)
    assert lim["basis"] == priority.MEASURED and ordered[0] == "Texturas"
    assert priority.explain(lim, ordered)[0] == priority.MEASURED_TEXT["vram"]
    both = priority.limits(measured(gpu="confirmed", vram="confirmed"), hw)
    assert names(both)[0][:2] == ["Texturas", "Sombras"]     # aunque la gráfica también vaya al límite


def test_measured_processor_limit_tests_cpu_settings_first_and_skips_gpu_only_ones(monkeypatch):
    lim = priority.limits(measured(cpu="confirmed"), use_pc(monkeypatch))
    ordered, skipped = names(lim)
    assert ordered[:2] == ["Geometría y detalle", "Distancia de dibujado"]
    assert set(skipped) == {"Iluminación", "Oclusión ambiental", "Reflejos", "Antialiasing"}
    assert "Sombras" in ordered and "Efectos" in ordered     # alivian un poco el procesador: se prueban después
    assert priority.explain(lim, ordered)[-1].startswith("Lo que solo descarga la gráfica")


def test_a_probable_processor_limit_only_reorders(monkeypatch):
    lim = priority.limits(measured(cpu="probable"), use_pc(monkeypatch))
    ordered, skipped = names(lim)
    assert not skipped and ordered[0] == "Geometría y detalle" and len(ordered) == len(CATEGORIES) - 1


def test_measured_gpu_limit_keeps_the_cost_order_and_weighs_more_than_an_estimate(monkeypatch):
    hw = use_pc(monkeypatch, gpu="NVIDIA GeForce GTX 1050", vendor="NVIDIA", vram_gb=2)
    lim = priority.limits(measured(gpu="confirmed"), hw)
    ordered, skipped = names(lim)
    assert lim["basis"] == priority.MEASURED and not skipped
    assert ordered[0] == "Sombras" and "Texturas" not in ordered      # medido: limita la gráfica, no la memoria
    both = priority.limits({**measured(gpu="confirmed"),
                            "vram": {"basis": pcfit.ESTIMATED, "text": "estimado en la prueba"}}, hw)
    assert both["weights"] == {"gpu": 3, "vram": 1} and names(both)[0][0] == "Sombras"


def test_a_measured_fps_cap_is_said_and_changes_no_order(monkeypatch):
    lim = priority.limits({"cap": {"basis": pcfit.MEASURED, "status": "confirmed", "text": "tope"}}, use_pc(monkeypatch))
    assert lim["capped"] and names(lim) == (CATEGORIES[:-1], [])
    assert "tope de FPS" in priority.explain(lim, [])[0]


# ---------------------------------------------------------------- la ficha del juego: más coste, menos se nota

def test_the_game_sheet_breaks_ties_with_cost_and_how_much_it_shows(monkeypatch):
    lim = priority.limits(measured(gpu="confirmed"), use_pc(monkeypatch))
    sheet = {"Reflejos": {"cost": 3, "visual": 1}, "Sombras": {"cost": 3, "visual": 3}, "Efectos": {"cost": 1, "visual": 1}}
    ordered, _ = names(lim, sheet)
    assert ordered[0] == "Reflejos"                          # cuesta mucho y se nota poco
    assert ordered.index("Sombras") < ordered.index("Distancia de dibujado")
    lim = priority.limits(measured(vram="confirmed"), use_pc(monkeypatch))
    assert names(lim, sheet)[0][0] == "Texturas"             # lo que limita el PC manda sobre la ficha


def test_compact_sheets_keep_cost_and_visibility_and_drop_values_and_anticheat():
    games = [{"game": "Juego A", "steam_app_id": 42, "anticheat": {"name": "Inventado", "kernel": True},
              "settings": [
                  {"category": "shadows", "fps_cost": "high", "visual_impact": "medium", "menu_name": "Shadows",
                   "values": ["0", "1"], "targets": {"max_fps": "0"}},
                  {"category": "shadows", "fps_cost": "low", "visual_impact": "low", "menu_name": "Contact shadows"},
                  {"category": "textures", "fps_cost": "unknown", "visual_impact": "high", "menu_name": "Textures"},
                  {"category": "upscaler", "fps_cost": "high", "visual_impact": "low", "menu_name": "DLSS"}]},
             {"game": "Juego: B!", "steam_app_id": None, "settings": [
                 {"category": "foliage", "fps_cost": "medium", "visual_impact": "low", "menu_name": "Grass"}]}]
    small = sheets.compact(games)
    assert small["steam:42"]["categories"] == {"Sombras": {"cost": 3, "visual": 2, "menu": "Shadows"}}
    assert small["name:juegob"]["categories"]["Distancia de dibujado"]["cost"] == 2
    text = str(small)
    assert "Inventado" not in text and "targets" not in text and "values" not in text


def test_bundled_sheets_load_and_a_game_without_sheet_is_not_a_problem():
    class Game:
        launcher, app_id, name = "steam", "2807960", "Battlefield 6"

    class Other:
        launcher, app_id, name = "epic", "x", "Juego Que No Está"

    sheet = sheets.for_game(Game())
    assert sheet and all(1 <= row["cost"] <= 3 for row in sheet.values())
    assert set(sheet) <= set(pcfit.LOAD)                     # solo categorías que NEXUS conoce
    assert sheets.for_game(Other()) == {}


def test_unreal_candidates_are_ordered_by_what_limits_the_pc(monkeypatch):
    candidates = [("r.SSR.Quality", "1", ""), ("r.VolumetricFog", "0", ""), ("r.ViewDistanceScale", "0.8", "")]
    lim = priority.limits(measured(cpu="confirmed"), use_pc(monkeypatch))
    ordered, skipped = priority.order(candidates, lim, category=lambda c: locks.category_of(c[0]) or "")
    assert ordered[0][0] == "r.ViewDistanceScale" and "r.SSR.Quality" in [c[0] for c in skipped]
    same, none = priority.order(candidates, priority.limits(None, None), category=lambda c: locks.category_of(c[0]) or "")
    assert same == candidates and not none


# ---------------------------------------------------------------- AUTO AI entera, con un PC simulado

def cpu_bound(count, fps, start):
    """Partida SIMULADA en la que limita el procesador: un núcleo al 97 % y la gráfica al 60 %."""
    return [{"ts": (start + timedelta(seconds=6 * i)).isoformat(), "fps": fps, "fps_1pct_low": fps * 0.8,
             "gpu_usage_percent": 60, "cpu_usage_percent": 45, "cpu_max_core_percent": 97,
             "vram_used_bytes": 1, "vram_total_bytes": 2} for i in range(count)]


def test_auto_ai_on_a_low_end_pc_starts_with_textures_and_says_it_is_an_estimate(tmp_path, monkeypatch):
    use_pc(monkeypatch, gpu="NVIDIA GeForce GTX 1050", vendor="NVIDIA", vram_gb=2)
    service, path, library, history = world(tmp_path, "PROFSAVEbf6mp_profile", FROSTBITE_FULL)
    entry = service.auto_game("steam-7")
    first = service._changes("steam-7")["experiment"]
    assert first["key"] == "GstRender.TextureQuality" and first["auto"]
    assert entry["start"]["basis"] == "estimated" and entry["start"]["tier"] == "baja"
    assert entry["start"]["lines"][0] == priority.TIER_LINE["baja"]
    assert any("AUTO AI prueba primero" in line for line in entry["start"]["lines"])
    assert service.restore_all()[0]["problems"] == [] and path.read_bytes() == FROSTBITE_FULL


def test_auto_ai_on_a_pc_with_plenty_of_video_memory_never_tests_textures(tmp_path):
    service, path, library, history = world(tmp_path, "PROFSAVEbf6mp_profile", FROSTBITE_FULL)   # RTX 3060 12 GB simulada
    entry = service.auto_game("steam-7")
    assert service._changes("steam-7")["experiment"]["key"] == "GstRender.ShadowQuality"
    assert "Texture" not in " ".join(entry["explore"]["order"]) and entry["start"]["tier"] == "alta"


def test_auto_ai_with_a_measured_processor_limit_skips_what_only_unloads_the_gpu(tmp_path):
    service, path, library, history = world(tmp_path, "PROFSAVEbf6mp_profile", FROSTBITE_FULL)
    history.extend(cpu_bound(40, 60.0, datetime.now(timezone.utc) - timedelta(days=9)))
    entry = service.auto_game("steam-7")
    assert entry["start"]["basis"] == "measured" and "cpu" in entry["start"]["limits"]
    assert service._changes("steam-7")["experiment"]["key"] == "GstRender.MeshQuality"       # geometría: procesador
    order = " ".join(entry["explore"]["order"])
    assert "AmbientOcclusion" not in order and "Lighting" not in order
    assert service.restore_all()[0]["problems"] == [] and path.read_bytes() == FROSTBITE_FULL


def test_the_keep_or_undo_rule_is_the_same_textures_stay_only_if_they_really_help(tmp_path, monkeypatch):
    use_pc(monkeypatch, gpu="AMD Radeon RX 550", vendor="AMD", vram_gb=2)
    service, path, library, history = world(tmp_path, "PROFSAVEbf6mp_profile", FROSTBITE_FULL)
    start = datetime.now(timezone.utc) - timedelta(days=9)
    history.extend({**row, "fps_1pct_low": 30.0, "_frames":{1000/30:2, (200000/60-2000/30)/198:198}} for row in cpu_bound(30, 60.0, start))      # bajones fuertes
    for row in history:
        row.update(gpu_usage_percent=96, cpu_max_core_percent=50, vram_used_bytes=97, vram_total_bytes=100)   # memoria de vídeo llena
    service.auto_game("steam-7")
    first = service._changes("steam-7")["experiment"]
    assert first["key"] == "GstRender.TextureQuality"
    play(service, library, history, 60.0)                    # misma media y el 1 % más lento pasa de 30 a 48: se queda
    done = service._changes("steam-7")["file_tests"]["done"]
    assert done["GstRender.TextureQuality"] == "kept" and value(path, first["key"]) == first["target"]
    second = service._changes("steam-7")["experiment"]
    play(service, library, history, 60.0)                    # sin mejora de media ni de bajones: se deshace
    assert service._changes("steam-7")["file_tests"]["done"][second["key"]] == "reverted"
    assert value(path, second["key"]) == second["before"]
    assert service.restore_all()[0]["problems"] == [] and path.read_bytes() == FROSTBITE_FULL


def test_what_comes_from_a_sheet_is_labelled_as_from_guides_and_only_orders():
    sheet = {"Sombras": {"cost": 3, "visual": 1, "menu": "Shadows"}, "Efectos": {"cost": 2, "visual": 2, "menu": "FX"},
             "Texturas": {"cost": None, "visual": 1, "menu": "Textures"}}
    text = sheets.line(sheet)
    assert text.startswith("Según guías, no medido en tu PC:") and "Sombras, Efectos" in text and "Texturas" not in text
    assert "lo que se queda lo decide la medición" in text
    assert sheets.line({}) is None and sheets.line({"Texturas": {"cost": None}}) is None
    # una ficha sin ningún coste conocido no entra en NEXUS
    games = [{"game": "Vacía", "steam_app_id": 1, "settings": []},
             {"game": "Sin coste", "steam_app_id": 2, "settings": [
                 {"category": "shadows", "fps_cost": "unknown", "visual_impact": "high", "menu_name": "Shadows"}]},
             {"game": "Útil", "steam_app_id": 3, "settings": [
                 {"category": "shadows", "fps_cost": "high", "visual_impact": "low", "menu_name": "Shadows"}]}]
    assert list(sheets.compact(games)) == ["steam:3"]
    # la ficha cambia el ORDEN y nada más: los mismos elementos, ninguno añadido ni quitado
    items = [{"category": "Efectos"}, {"category": "Sombras"}]
    lim = priority.limits(None, None)
    ordered, skipped = priority.order(items, lim, sheet=sheet)
    assert ordered == [{"category": "Sombras"}, {"category": "Efectos"}] and not skipped
    import inspect
    from nexus_agent.modules.game_config import adaptive, verifier
    for decides in (adaptive.judge, verifier.compare):        # quien decide si algo se queda no recibe fichas
        assert "sheet" not in inspect.signature(decides).parameters
