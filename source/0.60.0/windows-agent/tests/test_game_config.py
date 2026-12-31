"""Universal Game Configuration, fase 1: descubrir y leer sin modificar nada."""

import ctypes
from pathlib import Path

from fastapi.testclient import TestClient

from nexus_agent.api.app import create_app
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules.game_config import GameConfigModule, GameConfigService
from nexus_agent.modules.game_config import catalog, diagnosis, discovery, engines, formats, nvidia, windows_prefs
from nexus_agent.modules.game_config.knowledge import KnowledgeBase
from nexus_agent.modules.security_core.policy import required_scope


# ---------------------------------------------------------------- formatos

def test_ini_reader_keeps_sections_duplicates_and_unreal_prefixes(tmp_path):
    path = tmp_path / "GameUserSettings.ini"
    path.write_bytes("\ufeff[ScalabilityGroups]\r\nsg.ShadowQuality=3\r\n; comentario\r\n\r\n[/Script/X.Y]\r\n"
                     "+Paths=a\r\n+Paths=b\r\nbUseVSync=True\r\n".encode("utf-8"))
    result = formats.read_file(path)
    assert result["format"] == "ini" and result["error"] == ""
    pairs = [(e["section"], e["key"], e["value"]) for e in result["entries"]]
    assert ("ScalabilityGroups", "sg.ShadowQuality", "3") in pairs
    assert pairs.count(("/Script/X.Y", "Paths", "a")) == 1 and ("/Script/X.Y", "Paths", "b") in pairs


def test_utf16_ini_json_xml_toml_and_cfg_are_read(tmp_path):
    (tmp_path / "a.ini").write_bytes("[Video]\r\nShadows=2\r\n".encode("utf-16"))
    assert formats.read_file(tmp_path / "a.ini")["entries"][0] == {"section": "Video", "key": "Shadows", "value": "2"}

    (tmp_path / "settings.json").write_text('{"graphics": {"shadowQuality": 2, "vsync": true, "res": [1920, 1080]}}')
    entries = {(e["section"], e["key"]): e["value"] for e in formats.read_file(tmp_path / "settings.json")["entries"]}
    assert entries[("graphics", "shadowQuality")] == "2" and entries[("graphics", "vsync")] == "true"
    assert entries[("graphics", "res")] == "[1920, 1080]"

    (tmp_path / "options.xml").write_text(
        '<config><video><setting name="TextureQuality" value="High"/><vsync>1</vsync></video></config>')
    xml = {(e["key"], e["value"]) for e in formats.read_file(tmp_path / "options.xml")["entries"]}
    assert ("TextureQuality", "High") in xml and ("vsync", "1") in xml

    (tmp_path / "prefs.toml").write_text('[display]\nfullscreen = true\nfps_limit = 144\n')
    toml = {(e["section"], e["key"]): e["value"] for e in formats.read_file(tmp_path / "prefs.toml")["entries"]}
    assert toml[("display", "fps_limit")] == "144"

    (tmp_path / "config.cfg").write_text('// consola\nseta r_shadowQuality "2"\nvid_fullscreen 1\nfov = 90\n')
    cfg = {e["key"]: e["value"] for e in formats.read_file(tmp_path / "config.cfg")["entries"]}
    assert cfg == {"r_shadowQuality": "2", "vid_fullscreen": "1", "fov": "90"}


def test_binary_broken_and_dangerous_files_are_never_guessed(tmp_path):
    (tmp_path / "Settings.sav").write_bytes(b"GVAS\x00\x02\x00\x00" + bytes(range(256)))
    binary = formats.read_file(tmp_path / "Settings.sav")
    assert binary["format"] == "binario" and binary["entries"] == [] and "no se interpreta" in binary["error"]
    (tmp_path / "bad.json").write_text('{"a": ')
    assert formats.read_file(tmp_path / "bad.json")["entries"] == [] and "JSON" in formats.read_file(tmp_path / "bad.json")["error"]
    (tmp_path / "evil.xml").write_text('<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>')
    assert "no se interpreta" in formats.read_file(tmp_path / "evil.xml")["error"]


# ---------------------------------------------------------------- motores

def make_unreal(root: Path, project="MyGame", exe_size=5_000_000) -> Path:
    game = root / "install"
    (game / "Engine" / "Binaries" / "Win64").mkdir(parents=True)
    (game / "Engine" / "Binaries" / "Win64" / "CrashReportClient.exe").write_bytes(b"x" * 900_000)
    binaries = game / project / "Binaries" / "Win64"
    binaries.mkdir(parents=True)
    (binaries / f"{project}-Win64-Shipping.exe").write_bytes(b"x" * exe_size)
    (binaries / "helper_tool.exe").write_bytes(b"x" * 1000)
    (game / f"{project}.exe").write_bytes(b"x" * 300_000)
    return game


def test_engine_detection_with_evidence_and_main_executable(tmp_path):
    unreal = make_unreal(tmp_path / "ue")
    found = engines.detect_engine(unreal)
    assert found["name"] == "Unreal Engine" and found["project"] == "MyGame" and "Binaries" in found["evidence"]
    assert [p.name for p in engines.find_executables(unreal, found)][0] == "MyGame-Win64-Shipping.exe"

    unity = tmp_path / "unity"
    (unity / "Cool Game_Data").mkdir(parents=True)
    (unity / "Cool Game_Data" / "globalgamemanagers").write_bytes(b"")
    (unity / "UnityPlayer.dll").write_bytes(b"")
    assert engines.detect_engine(unity) == {"name": "Unity", "evidence": "UnityPlayer.dll o carpeta <juego>_Data",
                                            "project": "Cool Game"}
    re_engine = tmp_path / "re"
    re_engine.mkdir()
    (re_engine / "re_chunk_000.pak").write_bytes(b"")
    assert engines.detect_engine(re_engine)["name"] == "RE Engine"
    unknown = tmp_path / "raro"
    unknown.mkdir()
    (unknown / "game.exe").write_bytes(b"")
    assert engines.detect_engine(unknown)["name"] is None       # «desconocido» es una respuesta válida


# ---------------------------------------------------------------- catálogo y conocimiento

def test_categories_ignore_names_that_only_sound_graphical():
    assert catalog.categorize("sg.ShadowQuality") == "Sombras"
    assert catalog.categorize("gq.Ind.RayTracingQualityLevel") == "Ray tracing"
    assert catalog.categorize("DLSSMode") == "DLSS" and catalog.categorize("bUseVSync") == "Sincronización vertical"
    assert catalog.categorize("FrameRateLimit") == "Límite de FPS"
    # resultados internos, idioma, audio… no son ajustes gráficos aunque lleven palabras parecidas
    for key in ("LastGPUBenchmarkResult", "LastUserConfirmedResolutionSizeX", "AudioQualityLevel",
                "FrameRateLimit_OnBattery", "CultureName", "MiAjusteRaro"):
        assert catalog.categorize(key) is None, key


def test_categories_cover_the_names_real_games_use():
    # Nombres reales de Phantom Blade Zero, SILENT HILL: Townfall y Halloween: The Game (20-11-2026).
    # El HDR de Unreal (bUseHDRDisplayOutput) está en los tres y antes no se reconocía en ninguno.
    expected = {
        "bUseHDRDisplayOutput": "HDR", "HDRDisplayOutputNits": "HDR", "HDRMode": "HDR", "HDRUILuminance": "HDR",
        "CurrentHDRDisplayNits": "HDR", "FSR4Sharpness": "FSR", "r.FidelityFX.FSR.Enabled": "FSR",
        "DLSSFGMode_Setting": "Generación de fotogramas", "FSRFGMode_Setting": "Generación de fotogramas",
        "XeSSFGMode_Setting": "Generación de fotogramas", "DefaultFGMode": "Generación de fotogramas",
        "FrameToGenerationMode": "Generación de fotogramas", "r.Streamline.DLSSG.Enable": "Generación de fotogramas",
        "LowInputLatencyEnabled": "Latencia", "DLSSReflexEnabled": "Latencia", "NvidiaReflex": "Latencia",
        "XeSSXeLLEnabled": "Latencia", "LightQuality": "Iluminación", "gq.LightingQualityLevel": "Iluminación",
        "MaterialQuality": "Materiales", "gq.MaterialQualityLevel": "Materiales",
        "CharacterMeshQuality": "Geometría y detalle", "SceneMeshQuality": "Geometría y detalle",
        "SceneDetailQuality": "Geometría y detalle", "r.DetailMode": "Geometría y detalle",
        "GroomQuality": "Pelo", "gq.HairQualityLevel": "Pelo", "FilmGrainEnabled": "Efectos",
        "FilmGrainIntensity": "Efectos", "ToneMapperSharpen": "Efectos", "FrameLimit": "Límite de FPS",
        "gq.Ind.FrameLimit": "Límite de FPS", "AspectRatioFilter": "Resolución", "MonitorIndex": "Resolución",
        # lo que ya se reconocía sigue igual
        "DLSS_SRMode": "DLSS", "DLSSResolutionLevel": "DLSS", "Upscaler": "Escala de resolución",
        "CharacterTextureQuality": "Texturas", "sg.ShadowQuality": "Sombras", "DisplayMonitor": "Resolución",
    }
    for key, category in expected.items():
        assert catalog.categorize(key) == category, key
    for key in ("EnhancedInputUserSettings", "FrameRateLimit_InMenu", "FrameRateLimit_WhenBackgrounded",
                "LastConfirmedFullscreenMode", "DesiredScreenWidth", "NC.Character.HorizMouseMult", "SaveDateTimeTicks",
                "ChairColor"):
        assert catalog.categorize(key) is None, key


def test_a_text_copy_next_to_a_json_is_not_counted_twice():
    entry = {"section": "shared.values", "key": "ShadowQuality", "value": "3"}
    files = [{"path": "C:/j/Saved/PBZSettings.json", "name": "PBZSettings.json", "role": "ajustes del jugador",
              "format": "json", "entries": [entry]},
             {"path": "C:/j/Saved/PBZSettings.txt", "name": "PBZSettings.txt", "role": "ajustes del jugador",
              "format": "ini", "entries": [dict(entry, section="Shared settings")]},
             {"path": "C:/j/Saved/Notas.txt", "name": "Notas.txt", "role": "ajustes del jugador",
              "format": "ini", "entries": [dict(entry, key="sg.ShadowQuality")]}]
    settings = catalog.build_settings(files, {}, {"allowed": True, "reason": ""})
    assert sorted((s["file"].split("/")[-1], s["key"]) for s in settings) == [
        ("Notas.txt", "sg.ShadowQuality"), ("PBZSettings.json", "ShadowQuality")]


def files_with(entries, role="ajustes del jugador", fmt="ini"):
    return [{"path": "C:/x/GameUserSettings.ini", "name": "GameUserSettings.ini", "role": role, "format": fmt,
             "opaque": False, "error": "", "entries": entries}]


def test_states_never_borrow_verification_from_the_engine_or_another_game(tmp_path):
    base = KnowledgeBase(tmp_path)
    entries = [{"section": "ScalabilityGroups", "key": "sg.ShadowQuality", "value": "3"},
               {"section": "S", "key": "MyOwnShadowThing", "value": "1"}]
    unknown_game = base.for_game("steam-1", {"name": "Unreal Engine", "project": "NuevoJuego"})
    settings = {s["key"]: s for s in catalog.build_settings(files_with(entries), unknown_game, {"allowed": True, "reason": ""})}
    # conocido del motor: sirve para saber cómo escribirlo, pero NO está verificado en este juego
    assert settings["sg.ShadowQuality"]["state"] == catalog.MODIFIABLE
    assert "sin verificar en este juego" in settings["sg.ShadowQuality"]["evidence"]
    assert settings["MyOwnShadowThing"]["state"] == catalog.DETECTED and settings["MyOwnShadowThing"]["method"] is None

    # con antitrampas: se detecta y se lee, no se ofrece escribir
    locked = catalog.build_settings(files_with(entries), unknown_game, {"allowed": False, "reason": "el juego usa EAC"})
    assert {s["state"] for s in locked} == {catalog.DETECTED}

    # lo verificado se aprende por juego y solo vale para ese juego
    base.save("steam-1", {"verified": {"sg.ShadowQuality": "probado el 20-11-2026: el juego conservó el valor"}})
    learned = catalog.build_settings(files_with(entries), base.for_game("steam-1", {"name": "Unreal Engine", "project": "NuevoJuego"}),
                                     {"allowed": True, "reason": ""})
    assert next(s for s in learned if s["key"] == "sg.ShadowQuality")["state"] == catalog.VERIFIED
    other = catalog.build_settings(files_with(entries), base.for_game("steam-2", {"name": "Unreal Engine", "project": "OtroJuego"}),
                                   {"allowed": True, "reason": ""})
    assert next(s for s in other if s["key"] == "sg.ShadowQuality")["state"] == catalog.MODIFIABLE


def test_phantom_blade_knowledge_marks_everything_menu_only(tmp_path):
    knowledge = KnowledgeBase(tmp_path).for_game("steam-4115450", {"name": "Unreal Engine", "project": "ProjectPBZ"})
    entries = [{"section": "GraphicsQualitySettings", "key": "gq.Ind.RayTracingQualityLevel", "value": "0"},
               {"section": "ScalabilityGroups", "key": "sg.ShadowQuality", "value": "1"}]
    settings = catalog.build_settings(files_with(entries), knowledge, {"allowed": True, "reason": ""})
    assert {s["state"] for s in settings} == {catalog.MENU_ONLY}
    assert "arrancó con su propio valor" in settings[0]["evidence"] and settings[0]["method"] is None
    assert any("Trazado de rayos" in item for item in knowledge["menu_recommendations"])


# ---------------------------------------------------------------- diagnóstico

def rows(count, **values):
    base = {"fps": 60.0, "fps_1pct_low": 50.0, "gpu_usage_percent": 70, "cpu_usage_percent": 30,
            "vram_used_bytes": 4 * 2**30, "vram_total_bytes": 10 * 2**30, "ram_usage_percent": 40,
            "gpu_temperature_c": 65, "ts": "t"}
    return [{**base, **values} for _ in range(count)]


def test_diagnosis_needs_data_and_names_the_limit():
    assert diagnosis.diagnose(rows(3))["available"] is False
    gpu = diagnosis.diagnose(rows(20, gpu_usage_percent=98, vram_used_bytes=int(9.5 * 2**30)))
    assert gpu["limited_by"] == "tarjeta gráfica" and any("memoria de vídeo" in f for f in gpu["findings"])
    core = diagnosis.diagnose(rows(20, gpu_usage_percent=60, cpu_max_core_percent=97))
    assert core["limited_by"] == "procesador (un núcleo)"
    capped = diagnosis.diagnose(rows(20, gpu_usage_percent=60, cpu_max_core_percent=50))
    assert "límite de FPS" in capped["limited_by"]
    # sin medición por núcleo no se afirma nada
    assert diagnosis.diagnose(rows(20, gpu_usage_percent=60))["limited_by"] == "sin determinar"
    # los menús y las cargas (gráfica casi parada) no cuentan como juego
    assert diagnosis.diagnose(rows(20, gpu_usage_percent=5))["available"] is False


# ---------------------------------------------------------------- NVIDIA y Windows (lectura)

def test_nvapi_structures_match_the_official_header_sizes():
    assert ctypes.sizeof(nvidia.Setting) == 12320        # NVDRS_SETTING_V1, pack(4)
    assert ctypes.sizeof(nvidia.Application) == 20492    # NVDRS_APPLICATION_V4
    assert ctypes.sizeof(nvidia.Profile) == 4116         # NVDRS_PROFILE_V1
    # escribir está limitado a una lista cerrada: nada de DLSS ni de claves internas
    assert set(nvidia.WRITABLE) == {"power_mode", "vsync", "prerender_limit", "texture_filtering", "max_frame_rate",
                                    "threaded_optimization", "shader_cache_size"}       # los dos últimos, 0.40
    assert nvidia.NvidiaProfiles.allowed("max_frame_rate", 120) and not nvidia.NvidiaProfiles.allowed("max_frame_rate", 5)
    assert not nvidia.NvidiaProfiles.allowed("power_mode", 99)


def test_the_two_new_nvidia_settings_come_from_the_official_header_and_take_only_named_values():
    """NvApiDriverSettings.h de NVIDIA/nvapi, commit 51e5aae4bc40c3ccd3fb7d4dfd94256e7bfc496e."""
    by_key = {s["key"]: s for s in nvidia.SETTINGS}
    threaded, cache = by_key["threaded_optimization"], by_key["shader_cache_size"]
    assert threaded["id"] == 0x20C1221E and cache["id"] == 0x00AC8497           # OGL_THREAD_CONTROL_ID, PS_SHADERDISKCACHE_MAX_SIZE_ID
    assert threaded["values"] == {0: "Automática", 1: "Activada", 2: "Desactivada"}
    assert cache["values"] == {0x4000: "Predeterminado del controlador", 0xFFFFFFFF: "Sin límite"}
    allowed = nvidia.NvidiaProfiles.allowed
    assert all(allowed("threaded_optimization", v) for v in (0, 1, 2)) and not allowed("threaded_optimization", 3)
    assert allowed("shader_cache_size", 0x4000) and allowed("shader_cache_size", 0xFFFFFFFF)
    assert not allowed("shader_cache_size", 1024) and not allowed("shader_cache_size", 0)     # nada de tamaños inventados
    # ni DLSS ni claves internas, y lo que el header no trae (latencia baja, límite en segundo plano) no está
    assert not any("dlss" in key or "latency" in key or "background" in key for key in nvidia.WRITABLE)
    assert len({s["id"] for s in nvidia.SETTINGS}) == len(nvidia.SETTINGS) == 9
    source = __import__("pathlib").Path(__import__("inspect").getsourcefile(nvidia.NvidiaProfiles)).read_text(encoding="utf-8")
    assert "51e5aae4bc40c3ccd3fb7d4dfd94256e7bfc496e" in source                 # el commit del header, citado
    # el optimizador no los decide por su cuenta: no hay un valor claramente mejor para todos los juegos
    from nexus_agent.modules.game_config import optimizer
    for mode in ("max_fps", "balanced", "ultra"):
        assert optimizer.NVIDIA_TARGETS[mode]["threaded_optimization"] is None
        assert optimizer.NVIDIA_TARGETS[mode]["shader_cache_size"] is None
    assert optimizer.NVIDIA_TEXT["threaded_optimization"][1] == "Activada" and optimizer.NVIDIA_REASONS["shader_cache_size"][0xFFFFFFFF]


def test_windows_preferences_are_parsed_per_executable():
    values = {r"C:\Juegos\MyGame\MyGame-Win64-Shipping.exe": "GpuPreference=2;AutoHDREnable=1;",
              "DirectXUserGlobalSettings": "SwapEffectUpgradeEnable=1;", "otro.exe": "GpuPreference=1;"}
    result = windows_prefs.read([r"C:\Juegos\MyGame\MyGame-Win64-Shipping.exe"], reader=lambda: values,
                                global_reader=lambda: [])
    assert result["has_entry"]
    assert {s["key"]: s["text"] for s in result["entry"]["settings"]}["GpuPreference"] == "Alto rendimiento"
    assert result["user_defaults"][0]["text"] == "Sí"
    missing = windows_prefs.read([r"C:\x\nada.exe"], reader=lambda: values, global_reader=lambda: [])
    assert missing["has_entry"] is False and "valores generales" in missing["note"]


# ---------------------------------------------------------------- servicio completo

class FakeGame:
    def __init__(self, game_id, name, install_dir, anticheat=None):
        self.id, self.name, self.install_dir, self.launcher = game_id, name, install_dir, "Steam"
        self._anticheat = anticheat

    def anticheat(self):
        return self._anticheat


class FakeLibrary:
    def __init__(self, games):
        self._games = {g.id: g for g in games}

    def games(self):
        return list(self._games.values())

    def get(self, game_id):
        return self._games[game_id]


class FakeNvidia:
    def read(self, executables):
        return {"available": True, "has_own_profile": False, "profile_name": "Base Profile", "settings": [],
                "predefined_by_nvidia": None, "asked": executables}


def make_service(tmp_path, anticheat=None):
    install = make_unreal(tmp_path / "ue")
    home = tmp_path / "home"
    config = home / "AppData" / "Local" / "MyGame" / "Saved" / "Config" / "Windows"
    config.mkdir(parents=True)
    ini = config / "GameUserSettings.ini"
    ini.write_text("[ScalabilityGroups]\nsg.ShadowQuality=3\nsg.TextureQuality=2\n\n[/Script/MyGame.Settings]\n"
                   "ResolutionSizeX=1920\nbUseVSync=True\nMyRayTracingLevel=2\nLastGPUBenchmarkResult=1.0\n")
    saves = config.parent.parent / "SaveGames"
    saves.mkdir()
    (saves / "UserSettings.sav").write_bytes(b"GVAS\x00\x01")
    locations = discovery.Locations(home=home, env={"LOCALAPPDATA": str(home / "AppData" / "Local"),
                                                    "APPDATA": str(home / "AppData" / "Roaming")})
    library = FakeLibrary([FakeGame("steam-9", "My Game", install, anticheat)])
    service = GameConfigService(library, tmp_path / "data", history=lambda game_id: rows(20, gpu_usage_percent=97),
                                locations=locations, nvidia=FakeNvidia(),
                                windows=lambda exes: {"available": True, "has_entry": False, "entry": None,
                                                      "user_defaults": [], "system": [], "note": "sin entrada"})
    return service, ini


def test_full_analysis_reads_everything_and_changes_nothing(tmp_path):
    service, ini = make_service(tmp_path)
    before = ini.read_bytes()
    report = service.analyze("steam-9")
    assert ini.read_bytes() == before                              # fase 1: solo lectura
    assert report["engine"]["name"] == "Unreal Engine" and report["executables"][0] == "MyGame-Win64-Shipping.exe"
    states = {s["key"]: s["state"] for s in report["settings"]}
    assert states["sg.ShadowQuality"] == "MODIFICABLE" and states["MyRayTracingLevel"] == "MODIFICABLE"   # 0.43: un nivel de una cifra admite de 0 a su valor
    assert "LastGPUBenchmarkResult" not in states
    assert report["counts"] == {"DETECTADO": 0, "MODIFICABLE": 5, "ACEPTADO": 0, "VERIFICADO": 0, "SOLO_MENU": 0}
    # peldaños: analizado y modificable, pero NEXUS aún no ha aplicado nada
    assert report["ladder"]["state"] == "MODIFICABLE"
    assert [s["done"] for s in report["ladder"]["steps"]] == [True, True, True, False, False, False, False]
    methods = report["methods"]
    assert methods["game_files"]["state"] == "MODIFICABLE" and methods["nvidia"]["state"] == "LECTURA"   # sin perfil propio
    assert methods["windows"]["state"] == "MODIFICABLE" and methods["game_menu"]["state"] == "RECOMENDACION"
    assert "UserSettings.sav" in methods["game_menu"]["items"][0]   # binario: solo se identifica
    assert report["diagnosis"]["limited_by"] == "tarjeta gráfica"
    assert service.report("steam-9")["analyzed_at"] == report["analyzed_at"]   # queda guardado


def test_anticheat_restricts_one_method_not_all_of_them(tmp_path):
    service, _ = make_service(tmp_path, anticheat="Easy Anti-Cheat")
    report = service.analyze("steam-9")
    assert report["methods"]["game_files"]["state"] == "RESTRINGIDO"
    assert report["counts"]["MODIFICABLE"] == 0 and report["counts"]["DETECTADO"] == 5
    assert report["methods"]["nvidia"]["state"] == "LECTURA" and report["methods"]["windows"]["state"] == "MODIFICABLE"
    assert any("DLSS" in item for item in report["blocked"])


def test_api_and_scopes(tmp_path):
    service, _ = make_service(tmp_path)
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    overview = client.get("/api/v1/game_config/games").json()
    assert overview[0]["id"] == "steam-9" and overview[0]["methods"]["game_files"] == "MODIFICABLE"
    assert client.post("/api/v1/game_config/games/steam-9/analyze").json()["game"]["name"] == "My Game"
    assert client.get("/api/v1/game_config/games/no-existe").status_code == 404
    assert required_scope("POST", "/api/v1/game_config/games/steam-9/analyze") == "monitor"
    assert required_scope("GET", "/api/v1/game_config/games/steam-9") == "monitor"
