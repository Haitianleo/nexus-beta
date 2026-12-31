"""Ajustes propios de los juegos: se leen tal cual y solo se cambian los medidos."""

from nexus_agent.modules.smart_graphics import game_specific
from nexus_agent.modules.smart_graphics.ue_config import UEConfig

PBZ = "\r\n".join([
    ";METADATA=(Diff=true, UseCommands=true)",
    "[ScalabilityGroups]",
    "sg.ShadowQuality=3",
    "",
    "[GraphicsQualitySettings]",
    "r.GraphicsQuality=3",
    "gq.Ind.RayTracingQualityLevel=3",
    "gq.Ind.ResolutionQualityLevel=1",
    "",
    "[/Script/ProjectPBZ.PBZSettingsLocal]",
    "bUseVSync=True",
    "ResolutionSizeX=3840",
    "ResolutionSizeY=2160",
    "FrameRateLimit_InMenu=144.000000",
    "GraphicsQualityLevel=3",
    "LastGPUBenchmarkStepFitQuality=0.027220",
    "",
    "[PBZQuickVerify]",
    "AdapterName=Una grafica",
    "",
]).encode()

OTHER = b"[ScalabilityGroups]\nsg.ShadowQuality=3\n\n[/Script/Juego.Ajustes]\nResolutionSizeX=1920\nMiAjusteRaro=7\n"


def history(fps):
    return {"samples": 30, "fps": {"avg": fps, "samples": 30}}


def test_own_settings_are_listed_as_they_are_without_noise():
    found = game_specific.own_settings(UEConfig(PBZ))
    keys = {item["key"]: item["value"] for item in found}
    assert keys["gq.Ind.RayTracingQualityLevel"] == "3" and keys["GraphicsQualityLevel"] == "3"
    assert keys["FrameRateLimit_InMenu"] == "144.000000"
    # ni los grupos estándar, ni los ajustes de pantalla que ya gestiona NEXUS, ni cachés
    assert not {"sg.ShadowQuality", "ResolutionSizeX", "bUseVSync", "AdapterName",
                "LastGPUBenchmarkStepFitQuality"} & set(keys)


def test_unknown_game_is_shown_but_never_changed():
    config = UEConfig(OTHER)
    assert game_specific.identify(config) is None
    assert [item["key"] for item in game_specific.own_settings(config)] == ["MiAjusteRaro"]
    for mode in ("auto", "balanced", "max_fps", "ultra"):
        assert game_specific.plan_changes(config, mode, history(20)) == ([], [], [])


def test_phantom_blade_only_gets_recommendations_because_it_ignores_the_file():
    config = UEConfig(PBZ)
    assert game_specific.identify(config)["name"] == "Phantom Blade Zero"
    changes, decisions, warnings = game_specific.plan_changes(config, "max_fps", None)
    assert changes == []                                   # no se escribe lo que el juego ignora
    assert "apagar el trazado de rayos" in decisions[0] and "menú" in decisions[0]
    assert any("no obedece" in w for w in warnings)
    # sin medición, AUTO no recomienda nada; con FPS bajos medidos, sí
    assert "coincide" in game_specific.plan_changes(config, "auto", None)[1][0]
    assert "apagar" in game_specific.plan_changes(config, "auto", history(47.0))[1][0]
    assert "coincide" in game_specific.plan_changes(config, "ultra", None)[1][0]


def test_a_known_game_that_obeys_its_file_gets_the_change(monkeypatch):
    game = dict(game_specific.KNOWN_GAMES[0], obeys_file=True)
    monkeypatch.setattr(game_specific, "KNOWN_GAMES", [game])
    (change,) = game_specific.plan_changes(UEConfig(PBZ), "max_fps", None)[0]
    assert (change.section, change.key, change.current, change.target) == (
        "own:GraphicsQualitySettings", "gq.Ind.RayTracingQualityLevel", "3", "0")


def test_writing_an_own_setting_changes_only_that_line():
    config = UEConfig(PBZ)
    config.set("GraphicsQualitySettings", "gq.Ind.RayTracingQualityLevel", "0")
    before, after = PBZ.decode().split("\r\n"), config.dumps().decode().split("\r\n")
    different = [(a, b) for a, b in zip(before, after) if a != b]
    assert len(before) == len(after)
    assert different == [("gq.Ind.RayTracingQualityLevel=3", "gq.Ind.RayTracingQualityLevel=0")]
