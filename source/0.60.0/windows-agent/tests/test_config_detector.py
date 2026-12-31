"""Detector de archivos de configuración: capas, validación, caché, elección a mano y registro."""

import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

from nexus_agent.api.app import create_app
from nexus_agent.core.audit import AuditLog
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules.game_config import GameConfigModule, GameConfigService, detector, discovery, engines, research
from nexus_agent.modules.security_core.policy import required_scope
from nexus_agent.modules.smart_graphics.service import GraphicsService

GUS = ("[ScalabilityGroups]\nsg.ShadowQuality=3\nsg.ViewDistanceQuality=2\n\n"
       "[/Script/Engine.GameUserSettings]\nResolutionSizeX=1920\nbUseVSync=False\nFrameRateLimit=0.000000\n")


class Game:
    def __init__(self, game_id, name, install_dir, launcher="steam", app_id=None, anticheat=None):
        self.id, self.name, self.install_dir, self.launcher = game_id, name, Path(install_dir), launcher
        self.app_id = app_id
        self._anticheat = anticheat

    def anticheat(self):
        return self._anticheat


class Library:
    def __init__(self, *games):
        self._games = {g.id: g for g in games}
        self.open: set = set()

    def games(self):
        return list(self._games.values())

    def get(self, game_id):
        return self._games[game_id]

    def running(self):
        return {game_id: [{"pid": 1}] for game_id in self.open}


def home_of(tmp_path, steam=None):
    home = tmp_path / "home"
    (home / "AppData" / "Local").mkdir(parents=True, exist_ok=True)
    (home / "AppData" / "Roaming").mkdir(parents=True, exist_ok=True)
    (home / "Documents").mkdir(parents=True, exist_ok=True)
    return discovery.Locations(home=home, env={"LOCALAPPDATA": str(home / "AppData" / "Local"),
                                               "APPDATA": str(home / "AppData" / "Roaming")}, steam=steam)


def unreal_install(root: Path, project="InternalName", shipping=True, engine_dir=False) -> Path:
    """Juego Unreal SIN la carpeta Engine (lo que antes no se reconocía)."""
    install = root / "Store Name"
    binaries = install / project / "Binaries" / "Win64"
    binaries.mkdir(parents=True)
    if shipping:
        (binaries / f"{project}-Win64-Shipping.exe").write_bytes(b"x" * 5000)
    else:
        (install / project / "Content" / "Paks").mkdir(parents=True)
    if engine_dir:
        (install / "Engine").mkdir()
    return install


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------- capa 2: motor y nombre interno

def test_unreal_project_comes_from_the_shipping_exe_or_the_paks_without_an_engine_folder(tmp_path):
    install = unreal_install(tmp_path / "a")
    found = engines.detect_engine(install)
    assert found["name"] == "Unreal Engine" and found["project"] == "InternalName"
    assert found["shipping_exe"] == "InternalName-Win64-Shipping.exe"
    paks = unreal_install(tmp_path / "b", project="Ravage", shipping=False)
    assert engines.detect_engine(paks)["project"] == "Ravage"


def test_unity_company_and_product_come_from_app_info(tmp_path):
    install = tmp_path / "unity"
    data = install / "Folder Name_Data"
    data.mkdir(parents=True)
    (install / "UnityPlayer.dll").write_bytes(b"")
    (data / "app.info").write_text("Some Studio\nReal Product\n", encoding="utf-8")
    found = engines.detect_engine(install)
    assert (found["name"], found["company"], found["project"]) == ("Unity", "Some Studio", "Real Product")


# ---------------------------------------------------------------- capa 3 y validación

def test_unreal_candidates_validation_and_confidence(tmp_path):
    locations = home_of(tmp_path)
    install = unreal_install(tmp_path)
    config = locations.local / "InternalName" / "Saved" / "Config" / "WindowsNoEditor"
    write(config / "GameUserSettings.ini", GUS)
    write(config / "Engine.ini", "[Core.System]\nPaths=../../../Engine/Content\n")      # sin ajustes gráficos
    write(config / "Input.ini", "[/Script/Engine.InputSettings]\nbAltEnterTogglesFullscreen=True\n")
    game = Game("steam-1", "Store Name", install, app_id="1")
    result = detector.Detector(tmp_path / "data", locations).detect(game)
    accepted = {Path(f["path"]).name: f for f in result["files"]}
    assert list(accepted) == ["GameUserSettings.ini"]
    gus = accepted["GameUserSettings.ini"]
    assert gus["confidence"] == "alto" and gus["layer"] == "engine" and gus["role"] == "ajustes del jugador"
    assert gus["entries"] and "sg.ShadowQuality" in gus["keys"]
    assert any(r["path"].endswith("Engine.ini") and "sin claves" in r["reason"] for r in result["rejected"])
    assert result["best"]["path"] == gus["path"]
    # Desde la caché, los descartados de la última búsqueda siguen a la vista
    cached = detector.Detector(tmp_path / "data", locations).detect(game)
    assert cached["source"] == "cache"
    assert [Path(r["path"]).name for r in cached["rejected"]] == [Path(r["path"]).name for r in result["rejected"]]
    # Cada capa queda explicada en la traza
    lines = "\n".join(result["trace"])
    assert "[capa 2] motor: Unreal Engine · ProjectName: InternalName" in lines
    assert "WindowsNoEditor → existe" in lines and "RECHAZADO" in lines


def test_my_games_and_portable_installs_are_found_with_their_own_role(tmp_path):
    locations = home_of(tmp_path)
    install = unreal_install(tmp_path)
    write(locations.documents / "My Games" / "InternalName" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS)
    portable = write(install / "InternalName" / "Saved" / "Config" / "Windows" / "Scalability.ini",
                     "[ScalabilitySettings]\nsg.ShadowQuality=2\nsg.TextureQuality=1\n")
    result = detector.Detector(None, locations).detect(Game("steam-1", "Store Name", install))
    roles = {Path(f["path"]).parent.parent.parent.parent.name + "/" + Path(f["path"]).name: f["role"]
             for f in result["files"]}
    assert roles["InternalName/GameUserSettings.ini"] == "ajustes del jugador"
    assert [f["role"] for f in result["files"] if f["path"] == str(portable)] == ["guardado dentro de la instalación"]


def test_unity_locallow_and_exact_registry_key(tmp_path):
    locations = home_of(tmp_path)
    install = tmp_path / "unity"
    (install / "Game_Data").mkdir(parents=True)
    (install / "UnityPlayer.dll").write_bytes(b"")
    (install / "Game_Data" / "app.info").write_text("Studio\nProduct X\n", encoding="utf-8")
    write(locations.locallow / "Studio" / "Product X" / "settings.json", '{"shadowQuality": 2, "vsync": true}')
    calls = []

    def registry(company_product, name):
        calls.append(company_product)
        return {"key": "HKCU\\Software\\Studio\\Product X", "entries": [{"section": "registro", "key": "Screenmanager Resolution Width", "value": "1920"}]}

    result = detector.Detector(None, locations, registry=registry).detect(Game("epic-x", "Store Title", install, "epic"))
    assert calls == [("Studio", "Product X")]
    assert [f["name"] for f in result["files"]] == ["settings.json", "registro de Windows"]
    assert result["files"][1]["path"] == "HKCU\\Software\\Studio\\Product X"
    assert result["files"][0]["layer"] == "engine" and result["registry"]["key"].endswith("Product X")


def test_steam_cloud_folder_and_fuzzy_names(tmp_path):
    steam = tmp_path / "Steam"
    remote = write(steam / "userdata" / "123" / "777" / "remote" / "graphics_config.cfg", "resolution=1920x1080\nshadows=high\n")
    locations = home_of(tmp_path, steam=steam)
    install = tmp_path / "games" / "Cool-Game"
    install.mkdir(parents=True)
    fuzzy = write(locations.documents / "My Games" / "COOL GAME" / "options.ini", "[Video]\nTextureQuality=2\nVSync=1\n")
    write(locations.documents / "My Games" / "COOL GAME" / "user_profile.json", '{"nickname": "x"}')
    result = detector.Detector(None, locations).detect(Game("steam-777", "Cool Game™", install, "steam", "777"))
    by_path = {f["path"]: f for f in result["files"]}
    assert by_path[str(remote)]["role"] == "copia de la nube de Steam" and by_path[str(remote)]["layer"] == "generic"
    assert by_path[str(fuzzy)]["confidence"] == "bajo" and result["engine"]["name"] is None
    assert any(r["path"].endswith("user_profile.json") for r in result["rejected"])


# ---------------------------------------------------------------- capa 6: caché y elección a mano

def test_cache_is_reused_and_revalidated(tmp_path):
    locations = home_of(tmp_path)
    install = unreal_install(tmp_path)
    gus = write(locations.local / "InternalName" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS)
    found = detector.Detector(tmp_path / "data", locations)
    game = Game("steam-1", "Store Name", install)
    assert found.detect(game)["source"] == "scan"
    assert found.detect(game)["source"] == "cache"
    # Un análisis desde la caché sin cambios no reescribe nada: la traza sigue siendo la búsqueda completa
    lines = found.trace(game.id)["lines"]
    assert any("WindowsNoEditor → no existe" in line for line in lines)
    assert not any("siguen siendo válidos" in line for line in lines)
    assert (tmp_path / "data" / "game_config" / "detector" / "cache.json").is_file()
    gus.write_text("[Whatever]\nfoo=1\n", encoding="utf-8")         # ya no tiene claves de ajustes
    again = found.detect(game)
    assert again["source"] == "scan" and again["files"] == []
    assert any("ya no tiene claves de ajustes" in line for line in again["trace"])


def test_manual_choice_wins_and_never_opens_new_writes(tmp_path):
    locations = home_of(tmp_path)
    install = unreal_install(tmp_path)
    write(locations.local / "InternalName" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS)
    outside = write(tmp_path / "elsewhere" / "custom.ini", "[Video]\nShadowQuality=1\n")
    found = detector.Detector(tmp_path / "data", locations)
    game = Game("steam-1", "Store Name", install)
    chosen = found.set_manual(game, str(outside))
    assert chosen["role"] == "elegido a mano (fuera de las carpetas de usuario)" and chosen["confidence"] == "medio"
    result = found.detect(game)
    assert result["files"][0]["path"] == str(outside) and result["files"][0]["layer"] == "manual"
    assert result["manual"] == str(outside)
    try:
        found.set_manual(game, str(install / "InternalName" / "Binaries" / "Win64" / "InternalName-Win64-Shipping.exe"))
        raise AssertionError("un .exe no es un archivo de ajustes")
    except ValueError:
        pass
    found.clear_manual(game)
    assert found.detect(game)["manual"] is None


# ---------------------------------------------------------------- capa 4: cambios durante la partida

def test_files_changed_while_playing_become_candidates(tmp_path):
    locations = home_of(tmp_path)
    install = tmp_path / "games" / "Mystery"
    install.mkdir(parents=True)
    write(locations.roaming / "Unrelated" / "old.ini", "[Video]\nShadowQuality=1\n")
    game = Game("steam-5", "Mystery Title", install)
    found = detector.Detector(tmp_path / "data", locations)
    assert found.detect(game)["files"] == []                       # capas 1-3: nada
    assert [g.id for g in found.pending([game])] == ["steam-5"]
    assert found.ensure_baseline([game], set())
    start = time.time()
    found.session_started(game, at=start)
    later = write(locations.local / "Some Studio" / "Mystery" / "prefs.xml",
                  "<settings><resolution>1920x1080</resolution><vsync>1</vsync></settings>")
    os.utime(write(locations.local / "Some Studio" / "Mystery" / "noise.json", '{"a": 1}'), (start, start))
    # Como la telemetría de otra app que cambió durante la partida y tiene una clave «resolution»
    write(locations.local / "OtherApp" / "sentry" / "scope_v3.json", '{"device": {"screen_resolution": "1920x1080"}}')
    assert found.session_ended(game, at=time.time()) == [str(later)]
    assert any("descartados por no estar en una carpeta del juego" in line for line in found.trace(game.id)["lines"])
    result = found.detect(game)
    assert [(f["path"], f["layer"], f["confidence"]) for f in result["files"]] == [(str(later), "changes", "medio")]
    assert found.pending([game]) == []


# ---------------------------------------------------------------- una sola forma en toda la app

def make_service(tmp_path):
    locations = home_of(tmp_path)
    install = unreal_install(tmp_path)
    gus = write(locations.local / "InternalName" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS)
    library = Library(Game("steam-1", "Store Name", install))
    service = GameConfigService(library, tmp_path / "data", locations=locations, nvidia=None,
                                windows=lambda exes: {"available": False, "reason": "prueba"},
                                audit=AuditLog(tmp_path / "audit.jsonl"))
    service._nvidia = type("N", (), {"read": lambda self, exes: {"available": False, "reason": "prueba"}})()
    return service, library, locations, install, gus


def test_analysis_reports_where_and_how_each_file_was_found(tmp_path):
    service, *_ , gus = make_service(tmp_path)
    report = service.analyze("steam-1")
    assert report["detection"]["project"] == "InternalName" and report["detection"]["confidence"] == "alto"
    files = {f["path"]: f for f in report["config_files"]}
    assert files[str(gus)]["confidence"] == "alto" and files[str(gus)]["layer"] == "engine"
    states = {s["key"]: s["state"] for s in report["settings"]}
    assert states["sg.ShadowQuality"] == "MODIFICABLE"             # lo que se puede modificar no cambia
    assert (tmp_path / "data" / "logs" / "config-detector.log").read_text(encoding="utf-8").count("[capa 3]") > 3


def test_api_manual_file_scan_all_and_trace(tmp_path):
    service, _, _, _, gus = make_service(tmp_path)
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    rows = client.post("/api/v1/game_config/detector/scan-all?rescan=true").json()["rows"]
    assert rows == [{"game_id": "steam-1", "game": "Store Name", "engine": "Unreal Engine", "project": "InternalName",
                     "file": str(gus), "confidence": "alto", "layer": "3 · motor", "files": 1, "rejected": 0,
                     "source": "scan", "registry": None}]
    picked = write(tmp_path / "home" / "Documents" / "picked.ini", "[Video]\nResolutionSizeX=1280\n")
    reply = client.post("/api/v1/game_config/games/steam-1/config-file", json={"path": str(picked)}).json()
    # Elegido a mano fuera de las rutas oficiales de Unreal: se lee, pero queda en solo lectura
    assert reply["chosen"]["role"] == "solo lectura (fuera de las rutas oficiales del motor)"
    assert reply["report"]["detection"]["manual"] == str(picked)
    assert client.post("/api/v1/game_config/games/steam-1/config-file", json={"path": str(tmp_path / "x.ini")}).status_code == 409
    assert client.post("/api/v1/game_config/games/steam-1/config-file/clear").json()["detection"]["manual"] is None
    assert client.get("/api/v1/game_config/games/steam-1/detector/trace").json()["lines"]
    assert required_scope("POST", "/api/v1/game_config/detector/scan-all") == "monitor"
    assert required_scope("POST", "/api/v1/game_config/games/steam-1/config-file") == "graphics"


def test_research_and_smart_graphics_use_the_detector(tmp_path):
    service, library, locations, install, gus = make_service(tmp_path)
    roots = [str(p) for p, _ in research.roots_for("Store Name", install, engines.detect_engine(install), locations)]
    assert roots == [str(locations.local / "InternalName")]    # la carpeta de fuera engloba Saved: nada dos veces
    graphics = GraphicsService(library, tmp_path / "data", AuditLog(tmp_path / "audit.jsonl"),
                               local_appdata=locations.local)
    assert graphics.detector.unreal_user_settings(library.get("steam-1")) == gus
    assert graphics.analyze("steam-1")["config_file"] == str(gus)
    # Elegido a mano en la ficha del juego: Smart Graphics edita ese GameUserSettings.ini
    mine = write(locations.local / "InternalName" / "Saved" / "Config" / "WinGDK" / "GameUserSettings.ini", GUS)
    service.set_config_file("steam-1", str(mine))
    assert graphics.detector.unreal_user_settings(library.get("steam-1")) == mine
    # Uno elegido a mano fuera de las rutas oficiales nunca llega a Smart Graphics
    other = write(locations.documents / "My Games" / "Other" / "GameUserSettings.ini", GUS)
    service.set_config_file("steam-1", str(other))
    assert graphics.detector.unreal_user_settings(library.get("steam-1")) == gus


def test_text_table_has_the_requested_columns():
    table = detector.format_table([{"game": "A", "engine": "unknown", "project": None, "file": None,
                                    "confidence": None, "layer": None}])
    head = [cell.strip() for cell in table.splitlines()[0].split(" | ")]
    assert head == ["juego", "motor", "ProjectName", "archivo encontrado", "confianza", "capa"]
    assert "(ninguno)" in table.splitlines()[2]


# ---------------------------------------------------------------- mods y rutas no oficiales: solo lectura

def test_mod_files_and_files_outside_the_engine_paths_are_read_only(tmp_path):
    service, library, locations, install, gus = make_service(tmp_path)
    saved = locations.local / "InternalName" / "Saved"
    # Como PBZSettings.json: lo escribe un mod, junto a la carpeta oficial, con nombres de ajustes reales.
    dump = write(saved / "ModSettings.json", '{"sg.ShadowQuality": 3, "ResolutionSizeX": 1920, "bUseVSync": false}')
    in_mod = write(saved / "Mods" / "BossTweaks" / "config.ini", "[Video]\nsg.ShadowQuality=1\nFrameRateLimit=60\n")
    report = service.analyze("steam-1", rescan=True)
    roles = {f["path"]: f["role"] for f in report["config_files"]}
    assert roles[str(gus)] == "ajustes del jugador"
    assert roles[str(dump)] == "solo lectura (fuera de las rutas oficiales del motor)"
    assert roles[str(in_mod)] == "solo lectura (carpeta de mod)"
    states = {}
    for s in report["settings"]:
        states.setdefault(s["file"], set()).add(s["state"])
    assert "MODIFICABLE" in states[str(gus)]
    assert states[str(dump)] == states[str(in_mod)] == {"DETECTADO"}
    assert all(s["risk"] == "ninguno: no se escribe" for s in report["settings"] if s["file"] == str(in_mod))
    # Ni aunque se verifique la clave en el archivo bueno: el de solo lectura no se vuelve escribible.
    try:
        service.start_experiment("steam-1", "sg.ShadowQuality", "1", file=str(in_mod))
        raise AssertionError("un archivo de mod no se prueba")
    except Exception as exc:
        assert "NEXUS lo lee, pero no lo cambia" in str(exc)
    # Smart Graphics sigue editando solo el GameUserSettings.ini oficial
    graphics = GraphicsService(library, tmp_path / "data", AuditLog(tmp_path / "audit.jsonl"),
                               local_appdata=locations.local)
    assert graphics.detector.unreal_user_settings(library.get("steam-1")) == gus


def test_hand_picked_mod_file_is_read_only_and_unknown_engines_keep_their_files(tmp_path):
    locations = home_of(tmp_path)
    install = unreal_install(tmp_path)
    found = detector.Detector(tmp_path / "data", locations)
    mod = write(locations.documents / "ReShade" / "game.ini", "[Video]\nResolutionSizeX=1280\n")
    assert found.set_manual(Game("steam-1", "Store Name", install), str(mod))["role"] == "solo lectura (carpeta de mod)"
    # Un juego sin motor conocido no tiene rutas oficiales: su carpeta por nombre sigue siendo la del jugador.
    plain = tmp_path / "Mods" / "Library" / "Plain Game"       # biblioteca dentro de una carpeta «Mods»
    plain.mkdir(parents=True)
    options = write(locations.documents / "Plain Game" / "options.ini", "[Video]\nShadowQuality=1\n")
    portable = write(plain / "settings.ini", "[Video]\nTextureQuality=2\n")
    result = found.detect(Game("steam-2", "Plain Game", plain))
    roles = {f["path"]: f["role"] for f in result["files"]}
    assert roles.get(str(options)) == "ajustes del jugador"
    assert detector.in_mod_folder(portable, Game("steam-2", "Plain Game", plain), locations) is None


def test_a_cache_from_an_older_detector_is_searched_again_and_times_are_local(tmp_path):
    import json
    import re

    locations = home_of(tmp_path)
    install = unreal_install(tmp_path)
    config = locations.local / "InternalName" / "Saved" / "Config" / "Windows"
    gus = write(config / "GameUserSettings.ini", GUS)
    write(config / "Engine.ini", "[Core.System]\nPaths=../../../Engine/Content\n")
    game = Game("steam-1", "Store Name", install)
    # Caché que dejó la 0.37 (versión 1): sin lista de descartados
    cache = tmp_path / "data" / "game_config" / "detector" / "cache.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"steam-1": {
        "version": 1, "install_dir": str(install), "project": "InternalName", "manual": None, "changes": [],
        "files": [{"path": str(gus), "layer": "engine", "origin": "", "confidence": "alto"}], "rejected": 1}}),
        encoding="utf-8")
    found = detector.Detector(tmp_path / "data", locations)
    first = found.detect(game)
    assert first["source"] == "scan"                                # desde el primer análisis tras actualizar
    assert [Path(r["path"]).name for r in first["rejected"]] == ["Engine.ini"]
    assert any("versión anterior del detector" in line for line in first["trace"])
    # La hora de la última búsqueda completa, en hora local y formato normal
    found._save_trace(game.id, detector.Trace(game), full=False)   # p. ej. tras una partida de la capa 4
    separator = next(line for line in found.trace(game.id)["lines"] if line.startswith("— Última búsqueda completa"))
    assert re.search(r"\(\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}\)", separator), separator
    assert detector.local_time("no es una fecha") == "no es una fecha"


def test_unity_settings_kept_as_xml_inside_one_registry_value_are_read_and_count(tmp_path):
    """Como Muck: todos los ajustes en un XML dentro de un solo valor binario de PlayerPrefs."""
    xml = ('<?xml version="1.0" encoding="utf-16"?>\r\n<PlayerSave><shadowResolution>1</shadowResolution>'
           '<resolution><x>1920</x><y>1080</y></resolution><vSync>0</vSync><fpsLimit>144</fpsLimit>'
           '<volume>4</volume></PlayerSave>').encode("utf-8") + b"\x00"
    entries = discovery.registry_entries([
        ("Screenmanager Fullscreen mode_h3630240806", 3, "dword"),
        ("save_h2088338340", xml, "binary"),
        ("unity.player_session_count_h922449978", b"3\x00", "binary"),
        ("huge_h1", b"x" * (discovery.REGISTRY_TEXT_MAX + 1), "binary"),
    ])
    keys = {(e["section"], e["key"]): e["value"] for e in entries}
    assert keys[("registro · save · PlayerSave", "shadowResolution")] == "1"
    assert keys[("registro · save · PlayerSave", "vSync")] == "0"
    assert keys[("registro", "Screenmanager Fullscreen mode")] == "3"
    assert not any(e["key"] == "huge" for e in entries)

    locations = home_of(tmp_path)
    install = tmp_path / "Muck"
    (install / "Muck_Data").mkdir(parents=True)
    (install / "UnityPlayer.dll").write_bytes(b"")
    (install / "Muck_Data" / "app.info").write_text("Dani\nMuck\n", encoding="utf-8")
    (locations.locallow / "Dani" / "Muck").mkdir(parents=True)     # solo registros del juego
    write(locations.locallow / "Dani" / "Muck" / "Player.log", "log")
    game = Game("steam-1625450", "Muck", install)
    found = detector.Detector(tmp_path / "data", locations,
                              registry=lambda cp, name: {"key": "HKCU\\Software\\Dani\\Muck", "entries": entries})
    result = found.detect(game)
    assert result["best"]["path"] == "HKCU\\Software\\Dani\\Muck" and result["best"]["format"] == "registro"
    assert result["best"]["confidence"] == "medio" and result["best"]["layer"] == "engine"
    assert found.pending([game]) == []                             # no hace falta la capa 4
    again = found.detect(game)
    assert again["source"] == "cache" and again["best"]["path"] == "HKCU\\Software\\Dani\\Muck"
    rows = found.scan_all([game])
    assert (rows[0]["file"], rows[0]["confidence"], rows[0]["layer"]) == ("HKCU\\Software\\Dani\\Muck", "medio", "3 · motor")


def test_a_wrong_layer_4_guess_is_forgotten_and_the_engine_source_wins(tmp_path):
    """Lo visto con Fall Guys: la capa 4 había aprendido la telemetría de otra app."""
    import json

    locations = home_of(tmp_path)
    install = tmp_path / "FallGuys"
    (install / "FallGuys_client_game_Data").mkdir(parents=True)
    (install / "UnityPlayer.dll").write_bytes(b"")
    (install / "FallGuys_client_game_Data" / "app.info").write_text("Mediatonic\nFallGuys_client\n", encoding="utf-8")
    telemetry = write(locations.local / "OtherApp" / "sentry" / "scope_v3.json", '{"screen_resolution": "1920x1080"}')
    cache = tmp_path / "data" / "game_config" / "detector" / "cache.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"epic-fg": {"version": 2, "install_dir": str(install), "project": "FallGuys_client",
                                             "changes": [str(telemetry)], "files": []}}), encoding="utf-8")
    key = "HKCU/Software/Mediatonic/FallGuys_client"
    found = detector.Detector(tmp_path / "data", locations, registry=lambda cp, name: {
        "key": key, "entries": [{"section": "registro", "key": "Vsync", "value": "false"},
                                {"section": "registro", "key": "Screenmanager Resolution Width", "value": "1920"}]})
    game = Game("epic-fg", "Fall Guys", install, "epic")
    result = found.detect(game)
    assert [f["path"] for f in result["files"]] == [key] and result["best"]["layer"] == "engine"
    assert any("se olvida" in line for line in result["trace"])
    assert json.loads(cache.read_text(encoding="utf-8"))["epic-fg"]["changes"] == []


# ---------------------------------------------------------------- Documentos reales (copia de seguridad de OneDrive)

def onedrive_home(tmp_path, usual=False):
    """Un usuario con Documentos movido a OneDrive: solo Windows sabe dónde está (lector de carpetas falso)."""
    home = tmp_path / "home"
    (home / "AppData" / "Local").mkdir(parents=True, exist_ok=True)
    (home / "AppData" / "Roaming").mkdir(parents=True, exist_ok=True)
    real = home / "OneDrive" / "Documents"
    real.mkdir(parents=True)
    if usual:
        (home / "Documents").mkdir()
    locations = discovery.Locations(home=home, env={"LOCALAPPDATA": str(home / "AppData" / "Local"),
                                                    "APPDATA": str(home / "AppData" / "Roaming")},
                                    known_folders=lambda: {"documents": real})
    return locations, real


def test_documents_moved_to_onedrive_are_found_and_belong_to_the_player(tmp_path):
    locations, real = onedrive_home(tmp_path)
    assert locations.documents == real and locations.documents_folders() == [real]
    install = tmp_path / "games" / "Cool-Game"
    install.mkdir(parents=True)
    options = write(real / "My Games" / "Cool Game" / "options.ini", "[Display]\nShadowQuality=2\nResolution=1920x1080\n")
    result = detector.Detector(None, locations).detect(Game("steam-777", "Cool Game", install, "steam", "777"))
    found = {f["path"]: f for f in result["files"]}
    assert found[str(options)]["role"] == "ajustes del jugador" and found[str(options)]["layer"] == "generic"
    assert locations.is_user_path(options)
    # En un juego Unreal, <Documentos>/My Games/<Proyecto>/Saved sigue siendo su ruta oficial también ahí
    unreal = unreal_install(tmp_path)
    gus = write(real / "My Games" / "InternalName" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS)
    game = Game("steam-1", "Store Name", unreal)
    mine = next(f for f in detector.Detector(None, locations).detect(game)["files"] if f["path"] == str(gus))
    assert (mine["layer"], mine["role"], mine["confidence"]) == ("engine", "ajustes del jugador", "alto")
    assert detector.is_official(gus, game, engines.detect_engine(unreal), locations)


def test_the_usual_documents_folder_is_also_searched_when_it_exists_apart(tmp_path):
    """Hay juegos que ignoran la redirección de OneDrive y siguen escribiendo en %USERPROFILE%\\Documents."""
    locations, real = onedrive_home(tmp_path, usual=True)
    usual = locations.home / "Documents"
    assert locations.documents_folders() == [real, usual]
    for roots in (locations.generic_roots(), locations.user_roots()):
        assert len(roots) == len(set(roots))                              # sin repetir
        assert {real, real / "My Games", usual, usual / "My Games"} <= set(roots)
    assert locations.is_user_path(usual / "My Games" / "X" / "a.ini") and locations.is_user_path(real / "a.ini")
    install = tmp_path / "games" / "Stubborn"
    install.mkdir(parents=True)
    options = write(usual / "My Games" / "Stubborn" / "settings.ini", "[Video]\nTextureQuality=2\nVSync=1\n")
    result = detector.Detector(None, locations).detect(Game("steam-9", "Stubborn", install))
    assert [(f["path"], f["role"]) for f in result["files"]] == [(str(options), "ajustes del jugador")]


def test_saved_games_can_be_somewhere_else_too(tmp_path):
    home = tmp_path / "home"
    moved = tmp_path / "otro disco" / "Partidas guardadas"
    locations = discovery.Locations(home=home, env={}, known_folders=lambda: {"saved_games": moved})
    assert locations.saved_games == moved and locations.documents == home / "Documents"
    assert locations.saved_games_folders() == [moved]                      # la de siempre no existe: no se añade
    (home / "Saved Games").mkdir(parents=True)
    assert locations.saved_games_folders() == [moved, home / "Saved Games"]
    assert locations.generic_roots()[:2] == [moved, home / "Saved Games"]
    assert locations.is_user_path(moved / "Respawn" / "Apex" / "local" / "videoconfig.txt")


def test_without_a_reader_or_when_it_fails_the_folders_are_the_usual_ones(tmp_path):
    plain = home_of(tmp_path)                                               # como todas las demás pruebas
    home = tmp_path / "home"
    assert plain.documents == home / "Documents" and plain.saved_games == home / "Saved Games"
    assert plain.generic_roots() == [home / "Saved Games", home / "Documents", home / "Documents" / "My Games",
                                     plain.roaming, plain.local]
    assert plain.user_roots() == [plain.local, plain.roaming, home / "Documents", home / "Documents" / "My Games",
                                  home / "Saved Games"]

    def broken():
        raise OSError("sin shell32")

    for reader in (broken, lambda: {}, lambda: None, lambda: {"documents": "sin/unidad", "saved_games": None}):
        locations = discovery.Locations(home=home, env={}, known_folders=reader)
        assert locations.documents == home / "Documents" and locations.saved_games == home / "Saved Games"


def test_windows_is_asked_first_and_the_registry_is_the_fallback(monkeypatch):
    import sys

    found = discovery.windows_known_folders()                               # el PC de verdad: solo se pregunta
    if sys.platform != "win32":
        assert found == {}
        return
    assert "documents" in found and all(path.is_absolute() for path in found.values())
    asked = []
    monkeypatch.setattr(discovery, "_known_folder_from_shell", lambda folder_id: None)
    monkeypatch.setattr(discovery, "_known_folder_from_registry",
                        lambda value: asked.append(value) or Path(r"D:\Datos\Documentos"))
    assert discovery.windows_known_folders() == {"documents": Path(r"D:\Datos\Documentos"),
                                                 "saved_games": Path(r"D:\Datos\Documentos")}
    assert asked == ["Personal", "{4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}"]

    def broken(_):
        raise OSError("sin acceso")

    monkeypatch.setattr(discovery, "_known_folder_from_shell", broken)
    monkeypatch.setattr(discovery, "_known_folder_from_registry", lambda value: None)
    assert discovery.windows_known_folders() == {}                         # tampoco: se usa lo de siempre


def test_registry_folders_have_their_variables_expanded(monkeypatch):
    import sys

    if sys.platform != "win32":
        return
    import winreg

    values = {"Personal": (r"%USERPROFILE%\OneDrive\Documentos", winreg.REG_EXPAND_SZ),
              "Literal": (r"D:\Docs", winreg.REG_SZ), "Rota": (r"%NO_EXISTE_NEXUS%\Docs", winreg.REG_EXPAND_SZ),
              "Vacia": ("", winreg.REG_EXPAND_SZ)}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(winreg, "OpenKey", lambda hive, path: Key())
    monkeypatch.setattr(winreg, "QueryValueEx", lambda key, name: values[name])
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ana")
    assert discovery._known_folder_from_registry("Personal") == Path(r"C:\Users\Ana\OneDrive\Documentos")
    assert discovery._known_folder_from_registry("Literal") == Path(r"D:\Docs")
    assert discovery._known_folder_from_registry("Rota") is None            # variable sin expandir: no es una ruta
    assert discovery._known_folder_from_registry("Vacia") is None


def test_diagnostics_hide_the_user_in_onedrive_documents_too():
    from nexus_desktop import diagnostics

    for path in (r"C:\Users\Ana\OneDrive\Documents\My Games\X\a.ini", r"C:\Users\Ana\OneDrive\Documentos\My Games\X\a.ini",
                 r"C:\Users\Ana\OneDrive - Empresa SL\Documentos\My Games\X\a.ini", r"C:\Users\Ana\Documents\My Games\X\a.ini"):
        assert diagnostics.anonymize_path(path) == r"%DOCUMENTS%\My Games\X\a.ini", path


def test_the_saved_cache_survives_the_update_unless_the_search_folders_changed(tmp_path):
    """La caché de la 0.39 (sin «searched») sigue valiendo con Documentos donde siempre; con Documentos en
    OneDrive se busca una vez de nuevo. Por eso no hace falta subir VERSION."""
    import json

    assert detector.VERSION == 3
    locations = home_of(tmp_path)
    install = unreal_install(tmp_path)
    gus = write(locations.local / "InternalName" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS)
    game = Game("steam-1", "Store Name", install)
    cache = tmp_path / "data" / "game_config" / "detector" / "cache.json"
    old = {"steam-1": {"version": 3, "install_dir": str(install), "project": "InternalName", "manual": None,
                       "changes": [], "rejected": 0, "rejected_list": [],
                       "files": [{"path": str(gus), "layer": "engine", "origin": "ubicación estándar de Unreal Engine",
                                  "confidence": "alto"}]}}
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps(old), encoding="utf-8")
    kept = detector.Detector(tmp_path / "data", locations).detect(game)
    assert kept["source"] == "cache" and [f["path"] for f in kept["files"]] == [str(gus)]
    # El mismo PC, pero Windows dice que Documentos está en OneDrive: lo guardado no cuenta esa carpeta
    cache.write_text(json.dumps(old), encoding="utf-8")
    real = tmp_path / "home" / "OneDrive" / "Documents"
    extra = write(real / "My Games" / "InternalName" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS)
    moved = discovery.Locations(home=tmp_path / "home", env={"LOCALAPPDATA": str(locations.local),
                                                           "APPDATA": str(locations.roaming)},
                                known_folders=lambda: {"documents": real})
    again = detector.Detector(tmp_path / "data", moved).detect(game)
    assert again["source"] == "scan" and {f["path"] for f in again["files"]} == {str(gus), str(extra)}
    assert any("carpetas donde se busca han cambiado" in line for line in again["trace"])
    assert detector.Detector(tmp_path / "data", moved).detect(game)["source"] == "cache"     # y ya vale otra vez


# ---------------------------------------------------------------- juegos de Xbox: sus propias carpetas (2.6)

def xbox_game(tmp_path, locations, engine="unreal"):
    from nexus_agent.modules.game_center.library import Game as LibraryGame

    family = "Studio.JuegoXbox_abcdefgh12345"
    package = locations.local / "Packages" / family
    for name in ("LocalState", "LocalCache/Local", "SystemAppData/wgs", "TempState"):
        (package / name).mkdir(parents=True)
    if engine == "unreal":
        install = unreal_install(tmp_path / "XboxGames", project="Proyecto")
    else:
        install = tmp_path / "XboxGames" / "Juego Raro" / "Content"
        install.mkdir(parents=True)
    game = LibraryGame(f"xbox-{family}", "Nombre En La Tienda", "xbox", family, install, f"shell:AppsFolder\\{family}!Game",
                       package_family=family, data_dirs=(package / "LocalState", package / "LocalCache" / "Local"))
    return game, package


def test_xbox_unreal_settings_in_the_package_folder_are_found_as_the_engine_path(tmp_path):
    locations = home_of(tmp_path)
    game, package = xbox_game(tmp_path, locations)
    gus = write(package / "LocalCache" / "Local" / "Proyecto" / "Saved" / "Config" / "WinGDK" / "GameUserSettings.ini", GUS)
    extra = write(package / "LocalState" / "launcher_settings.json", '{"resolution": "1920x1080", "vsync": true}')
    result = detector.Detector(tmp_path / "data", locations).detect(game)
    found = {f["path"]: f for f in result["files"]}
    mine = found[str(gus)]
    assert (mine["layer"], mine["role"], mine["confidence"]) == ("engine", "ajustes del jugador", "alto")
    assert mine["origin"] == "carpeta de datos del juego (Xbox)" and result["best"]["path"] == str(gus)
    # lo demás de sus carpetas se lee como genérico: en un juego Unreal, fuera de la ruta oficial, solo lectura
    assert found[str(extra)]["layer"] == "generic" and found[str(extra)]["role"].startswith("solo lectura")
    engine = engines.detect_engine(game.install_dir)
    assert detector.is_official(gus, game, engine, locations) and not detector.is_official(extra, game, engine, locations)
    assert any("Xbox:" in line and "Saved de Unreal" in line for line in result["trace"])
    assert (package / "LocalState", "carpeta de datos del juego (Xbox)") in detector.Detector(None, locations).roots(game)


def test_xbox_games_of_other_engines_get_their_data_folders_as_generic_roots(tmp_path):
    locations = home_of(tmp_path)
    game, package = xbox_game(tmp_path, locations, engine="otro")
    settings = write(package / "LocalState" / "settings.json", '{"shadowQuality": 2, "resolution": "2560x1440"}')
    result = detector.Detector(None, locations).detect(game)
    assert [(f["path"], f["layer"], f["role"]) for f in result["files"]] == [(str(settings), "generic", "ajustes del jugador")]


def test_xbox_cloud_saves_are_never_listed_nor_writable(tmp_path):
    locations = home_of(tmp_path)
    game, package = xbox_game(tmp_path, locations, engine="otro")
    cloud = write(package / "SystemAppData" / "wgs" / "000900000ABC_settings.json", '{"resolution": "1920x1080", "shadowQuality": 1}')
    odd = type(game)(game.id, game.name, "xbox", game.app_id, game.install_dir, "", package_family=game.package_family,
                     data_dirs=(package / "SystemAppData" / "wgs", package / "LocalState"))     # aunque alguien lo pasara
    found = detector.Detector(tmp_path / "data", locations)
    assert found.detect(odd)["files"] == [] and detector.data_dirs_of(odd) == [package / "LocalState"]
    chosen = found.set_manual(game, str(cloud))                                 # ni elegido a mano se vuelve escribible
    assert chosen["role"] == "solo lectura (partidas en la nube de Xbox)" and detector.is_read_only(chosen["role"])
    assert detector.role_for(cloud, game, locations) == "solo lectura (partidas en la nube de Xbox)"
    assert "wgs" in discovery.SKIP_DIRS and "systemappdata" in discovery.SKIP_DIRS


def test_layer_4_photographs_only_the_package_of_the_xbox_game_being_played(tmp_path):
    locations = home_of(tmp_path)
    game, package = xbox_game(tmp_path, locations, engine="otro")
    other = locations.local / "Packages" / "Otra.App_zzzzzzzzzzzzz" / "LocalState"
    other.mkdir(parents=True)
    found = detector.Detector(tmp_path / "data", locations)
    assert found.detect(game)["files"] == []                                    # capas 1-3: nada
    roots = found.snapshot_roots([game])
    assert package in roots and other.parent not in roots and locations.local / "Packages" not in roots
    assert found.snapshot_roots([Game("steam-1", "Otro", tmp_path / "x")]) == [r for r in roots if r != package]
    assert found.ensure_baseline([game], set())
    start = time.time()
    found.session_started(game, at=start)
    # el juego guarda sus ajustes en su paquete, en una carpeta que no lleva su nombre
    mine = write(package / "LocalState" / "prefs.xml", "<settings><resolution>1920x1080</resolution><vsync>1</vsync></settings>")
    write(other / "prefs.xml", "<settings><resolution>1280x720</resolution><vsync>0</vsync></settings>")
    write(package / "SystemAppData" / "wgs" / "partida.json", '{"resolution": "1920x1080", "vsync": 1}')
    assert found.session_ended(game, at=time.time()) == [str(mine)]             # ni la otra app ni las partidas en la nube
    result = found.detect(game)
    assert [(f["path"], f["layer"]) for f in result["files"]] == [(str(mine), "generic")]
