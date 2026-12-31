"""Biblioteca de juegos: lista con caché, escáneres aislados, una sola fábrica de lanzadores y el
ejecutable que dice el lanzador (Fase 0 de la 0.40). Todo en carpetas temporales."""

import json

from fastapi.testclient import TestClient

from nexus_agent.api.app import create_app
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules.game_center import GameCenterModule
from nexus_agent.modules.game_center import library as module
from nexus_agent.modules.game_center.library import EpicScanner, Game, GameLibrary, SteamScanner, default_scanners
from nexus_agent.modules.game_config import engines
from nexus_agent.modules.security_core.policy import required_scope


class Scanner:
    """Un lanzador de prueba que cuenta cuántas veces se lee."""

    def __init__(self, launcher, folder, names=("Juego",)):
        self.launcher, self.folder, self.names, self.reads = launcher, folder, list(names), 0

    def games(self):
        self.reads += 1
        return [Game(f"{self.launcher}-{i}", name, self.launcher, str(i), self.folder / name, f"{self.launcher}://{i}")
                for i, name in enumerate(self.names)]

    def cover(self, app_id):
        return None


class Broken:
    launcher = "roto"

    def games(self):
        raise RuntimeError("manifiesto ilegible")

    def cover(self, app_id):
        return None


# ---------------------------------------------------------------- caché de la lista

def test_inside_its_lifetime_the_list_is_not_read_again(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])
    scanner = Scanner("steam", tmp_path)
    library = GameLibrary([scanner], games_ttl=30)
    first = library.games()
    for _ in range(25):
        assert library.games() == first and library.get("steam-0").name == "Juego"
    assert scanner.reads == 1
    first.clear()                                   # quien pregunta no puede estropear lo guardado
    assert len(library.games()) == 1 and scanner.reads == 1
    clock[0] += 29.9
    library.games()
    assert scanner.reads == 1
    clock[0] += 0.2                                 # caducó: se vuelve a leer
    scanner.names.append("Nuevo")
    assert [g.name for g in library.games()] == ["Juego", "Nuevo"] and scanner.reads == 2


def test_refresh_and_launch_forget_the_saved_list(tmp_path, monkeypatch):
    monkeypatch.setattr(module.time, "monotonic", lambda: 5.0)
    scanner, opened = Scanner("steam", tmp_path), []
    library = GameLibrary([scanner], opener=opened.append, games_ttl=30)
    library.games()
    scanner.names.append("Recién instalado")
    assert len(library.games()) == 1                # todavía la lista guardada
    assert len(library.refresh()) == 2 and scanner.reads == 2
    library.launch(library.get("steam-0"))
    assert opened == ["steam://0"]
    library.games()
    assert scanner.reads == 3                       # abrir un juego invalida la lista


def test_real_library_shares_the_list_and_tests_with_injected_processes_read_every_time(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "_list_processes", lambda: [])
    real, fake = Scanner("steam", tmp_path), Scanner("steam", tmp_path)
    shared = GameLibrary([real])                    # el agente de verdad: GAMES_TTL
    shared.games(), shared.running(), shared.games()
    assert real.reads == 1 and module.GAMES_TTL == 30.0
    instant = GameLibrary([fake], process_lister=list)
    instant.games(), instant.running(), instant.games()
    assert fake.reads == 3


def test_running_games_use_the_saved_list(tmp_path, monkeypatch):
    monkeypatch.setattr(module.time, "monotonic", lambda: 7.0)
    scanner = Scanner("steam", tmp_path)
    exe = str(tmp_path / "Juego" / "juego.exe")
    library = GameLibrary([scanner], process_lister=lambda: [{"pid": 4, "name": "juego.exe", "exe": exe,
                                                             "memory_bytes": 1}], games_ttl=30)
    for _ in range(5):
        assert list(library.running()) == ["steam-0"]
    assert scanner.reads == 1


# ---------------------------------------------------------------- un lanzador roto no tumba el resto

def test_a_failing_scanner_does_not_hide_the_games_of_the_others(tmp_path, caplog):
    good = Scanner("epic", tmp_path, ["Uno", "Dos"])
    library = GameLibrary([Broken(), good], process_lister=list)
    with caplog.at_level("WARNING", logger="nexus.config_detector"):
        assert [g.name for g in library.games()] == ["Uno", "Dos"]
        library.games()
    assert library.failed_scanners() == {"roto": "RuntimeError: manifiesto ilegible"}
    warnings = [r.getMessage() for r in caplog.records if "roto" in r.getMessage()]
    assert len(warnings) == 1 and "manifiesto ilegible" in warnings[0]      # el mismo fallo no llena el registro
    library.scanners = [good]
    library.games()
    assert library.failed_scanners() == {}


def test_module_health_says_which_launcher_failed(tmp_path):
    class NoMeter:
        fps_meter = None
        interval = 5

    library = GameLibrary([Broken(), Scanner("steam", tmp_path)], process_lister=list)
    health = GameCenterModule(library=library, recorder=NoMeter()).probe()
    assert health.state.value == "ready"
    assert health.detail == ("Juegos detectados: 1 de steam; sin medidor de FPS; lanzadores que no se pudieron leer: "
                             "roto (RuntimeError: manifiesto ilegible)")
    fine = GameCenterModule(library=GameLibrary([Scanner("steam", tmp_path)], process_lister=list), recorder=NoMeter())
    assert fine.probe().detail == "Juegos detectados: 1 de steam; sin medidor de FPS"


def test_refresh_route_rereads_the_launchers_and_needs_the_games_permission(tmp_path, monkeypatch):
    monkeypatch.setattr(module.time, "monotonic", lambda: 9.0)
    scanner = Scanner("steam", tmp_path)
    library = GameLibrary([scanner, Broken()], process_lister=list, opener=print, games_ttl=30)
    registry = ModuleRegistry()
    registry.register(GameCenterModule(library=library, profile_reader=lambda game_id: None))
    client = TestClient(create_app(registry))
    assert len(client.get("/api/v1/game_center/games").json()) == 1
    scanner.names.append("Otro")
    assert len(client.get("/api/v1/game_center/games").json()) == 1          # la lista guardada
    reply = client.post("/api/v1/game_center/games/refresh")
    assert reply.status_code == 200
    assert reply.json() == {"games": 2, "failed": {"roto": "RuntimeError: manifiesto ilegible"}}
    assert len(client.get("/api/v1/game_center/games").json()) == 2
    assert required_scope("POST", "/api/v1/game_center/games/refresh") == "games"


# ---------------------------------------------------------------- una sola fábrica de lanzadores

def test_one_factory_lists_the_launchers_for_the_agent_and_the_command_line(tmp_path):
    scanners = default_scanners(tmp_path / "covers")
    assert [type(s) for s in scanners[:2]] == [SteamScanner, EpicScanner]
    assert [s.launcher for s in scanners[:2]] == ["steam", "epic"] and scanners[1].covers_dir == tmp_path / "covers"
    assert len({s.launcher for s in scanners}) == len(scanners)             # un escáner por lanzador
    import nexus_agent.__main__ as cli
    from pathlib import Path

    source = Path(cli.__file__).read_text(encoding="utf-8")
    assert "GameLibrary(default_scanners(" in source and "GameLibrary()" not in source
    center = Path(module.__file__).with_name("__init__.py").read_text(encoding="utf-8")
    assert "GameLibrary(default_scanners(data_dir / \"covers\", data_dir)," in center


# ---------------------------------------------------------------- antitrampas: una lectura por juego

def test_anticheat_is_looked_up_once_per_game_object(tmp_path):
    install = tmp_path / "Juego"
    install.mkdir()
    game = Game("steam-1", "Juego", "steam", "1", install, "steam://1")
    assert game.anticheat() is None
    (install / "EasyAntiCheat").mkdir()
    assert game.anticheat() is None                  # este objeto ya lo miró: vale lo que la lista de juegos
    again = Game("steam-1", "Juego", "steam", "1", install, "steam://1")
    assert again.anticheat() == "Easy Anti-Cheat"    # la siguiente lectura de la biblioteca lo ve
    assert game == again and hash(game) == hash(again)                       # el dato guardado no cambia el juego


# ---------------------------------------------------------------- el ejecutable que dice el lanzador

def exe(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def test_epic_tells_which_executable_it_launches(tmp_path):
    manifests = tmp_path / "Manifests"
    manifests.mkdir()
    for name, launch in (("a", "Bin/Juego.exe"), ("b", ""), ("c", None)):
        install = tmp_path / name
        install.mkdir()
        data = {"DisplayName": name, "AppName": name, "bIsApplication": True, "AppCategories": ["games"],
                "InstallLocation": str(install)}
        if launch is not None:
            data["LaunchExecutable"] = launch
        (manifests / f"{name}.item").write_text(json.dumps(data), encoding="utf-8")
    games = {g.app_id: g for g in EpicScanner(manifests).games()}
    assert games["a"].exe_hints == ("Bin/Juego.exe",) and games["b"].exe_hints == () and games["c"].exe_hints == ()
    # un juego creado por posición, como antes de este campo, sigue valiendo
    assert Game("steam-1", "X", "steam", "1", tmp_path, "steam://1").exe_hints == ()


def test_the_launcher_hint_goes_first_when_it_exists(tmp_path):
    install = tmp_path / "Juego"
    editor = exe(install / "Extras" / "Editor.exe", 900_000)               # el más grande no es el juego
    real = exe(install / "bin" / "Juego.exe", 300_000)
    assert engines.find_executables(install, {})[0] == editor              # sin pista, como siempre
    found = engines.find_executables(install, {}, hints=("bin/Juego.exe",))
    assert found == [real, editor]
    assert engines.find_executables(install, {}, hints=("bin\\Juego.exe", "bin/Juego.exe")) == [real, editor]
    assert engines.find_executables(install, {}, hints=("no/existe.exe",)) == [editor, real]
    assert engines.find_executables(install, {}, limit=1, hints=("bin/Juego.exe",)) == [real]


def test_a_hint_outside_the_game_or_pointing_to_a_helper_is_ignored(tmp_path):
    install = tmp_path / "Juego"
    real = exe(install / "Juego.exe", 500_000)
    exe(install / "start_protected_game.exe", 400_000)                     # arranque del antitrampas
    exe(install / "JuegoLauncher.exe", 300_000)
    exe(tmp_path / "Otro" / "otro.exe", 900_000)
    exe(install / "datos.bin", 10)
    for hint in ("..\\Otro\\otro.exe", str(tmp_path / "Otro" / "otro.exe"), "start_protected_game.exe",
                 "JuegoLauncher.exe", "datos.bin", "", "   ", None, 7):
        assert engines.hinted_executables(install, (hint,)) == [], hint
        assert engines.find_executables(install, {}, hints=(hint,))[0] == real, hint
    assert engines.hinted_executables(install, ('"Juego.exe"',)) == [real]


def test_in_unreal_the_shipping_executable_stays_first(tmp_path):
    """Lo que abre el lanzador en un juego Unreal es un arranque pequeño; el que dibuja es el Shipping."""
    install = tmp_path / "Store Name"
    shipping = exe(install / "Proyecto" / "Binaries" / "Win64" / "Proyecto-Win64-Shipping.exe", 2_000_000)
    boot = exe(install / "Proyecto.exe", 250_000)
    engine = engines.detect_engine(install)
    assert engine["shipping_exe"] == "Proyecto-Win64-Shipping.exe"
    assert engines.find_executables(install, engine) == [shipping, boot]
    assert engines.find_executables(install, engine, hints=("Proyecto.exe",)) == [shipping, boot]


def test_game_config_passes_the_launcher_hints(tmp_path):
    from nexus_agent.modules.game_config import GameConfigService

    install = tmp_path / "Juego"
    editor = exe(install / "Extras" / "Editor.exe", 900_000)
    real = exe(install / "bin" / "Juego.exe", 300_000)
    game = Game("epic-x", "Juego", "epic", "x", install, "", exe_hints=("bin/Juego.exe",))

    class Library:
        def games(self):
            return [game]

        def get(self, game_id):
            return game

        def running(self):
            return {}

    seen = []

    class Nvidia:
        def read(self, executables):
            seen.append(list(executables))
            return {"available": False, "reason": "prueba"}

    service = GameConfigService(Library(), tmp_path / "data", nvidia=Nvidia(),
                                windows=lambda exes: {"available": False, "reason": "prueba"})
    assert service._executables(game) == [real, editor]
    service.analyze("epic-x")
    assert seen and seen[0][0] == "Juego.exe"          # el perfil del controlador se busca primero por ese nombre


def test_steam_landscape_prefers_horizontal_art_and_keeps_the_portrait(tmp_path):
    scanner = SteamScanner(tmp_path)
    folder = tmp_path / "appcache" / "librarycache" / "42" / "version"
    folder.mkdir(parents=True)
    game = Game("steam-42", "Example", "steam", "42", tmp_path, "steam://run/42")
    library = GameLibrary([scanner])
    assert library.cover(game, landscape=True) is None
    portrait = folder / "library_600x900.jpg"
    portrait.touch()
    assert library.cover(game, landscape=True) == portrait
    header = folder / "library_header.jpg"
    header.touch()
    assert library.cover(game, landscape=True) == header
    hero = folder / "library_hero.jpg"
    hero.touch()
    assert library.cover(game, landscape=True) == hero
    assert library.cover(game) == portrait
    assert library.has_cover(game)
