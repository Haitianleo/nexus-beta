"""0.43 parte A: el manifiesto de Ludusavi como otra capa del detector. Solo localiza ajustes; lo que el
manifiesto llama partida guardada no se ofrece nunca."""

import gzip
import importlib.util
import json
from pathlib import Path

from nexus_agent.modules.game_config import detector, discovery, ludusavi

from test_config_detector import GUS, Game, home_of, unreal_install, write

ROOT = Path(__file__).resolve().parent.parent
PROFILE = "GstRender.TextureQuality 2\r\nGstRender.ShadowQuality 3\r\nGstRender.ResolutionScale 1.000000\r\n"


def importer():
    spec = importlib.util.spec_from_file_location("import_ludusavi", ROOT.parent / "tools" / "import_ludusavi.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def manifest(tmp_path, games: list[dict]) -> Path:
    path = tmp_path / "manifest.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        json.dump({"source": "prueba", "imported": "2026-12-04", "games": games}, handle)
    return path


def shooter(tmp_path, onedrive=False):
    """Un juego de motor desconocido (como los de Frostbite): ajustes sin extensión en Documentos."""
    locations = home_of(tmp_path)
    if onedrive:
        real = tmp_path / "home" / "OneDrive" / "Documents"
        locations = discovery.Locations(home=tmp_path / "home", env={
            "LOCALAPPDATA": str(locations.local), "APPDATA": str(locations.roaming)},
            known_folders=lambda: {"documents": str(real)})
    install = tmp_path / "juegos" / "Shooter 9"
    install.mkdir(parents=True)
    (install / "shooter.exe").write_bytes(b"MZ" + b"x" * 4000)
    settings = locations.documents / "Shooter 9" / "settings"
    profile = write(settings / "steam" / "PROFSAVE_profile", PROFILE)
    (settings / "steam" / "PROFSAVE").write_bytes(b"FBCHUNKS\x00\x01\x02" + bytes(range(256)) * 4)
    game = Game("steam-555", "Shooter™ 9", install, app_id="555")
    return locations, game, profile


# ---------------------------------------------------------------- el importador (tools/, no va en el instalador)

def test_importer_keeps_only_windows_paths_and_separates_settings_from_saves():
    compact = importer().compact({
        "Shooter 9": {"steam": {"id": 555}, "gog": {"id": 77}, "files": {
            "<winDocuments>/Shooter 9/settings": {"tags": ["config"], "when": [{"os": "windows"}]},
            "<winDocuments>/Shooter 9/saves": {"tags": ["save"]},
            "<base>/both.dat": {"tags": ["config", "save"]},
            "<base>/sin-etiqueta.ini": {},
            "<xdgConfig>/shooter9": {"tags": ["config"]},
            "<home>/Library/Application Support/Shooter": {"tags": ["config"]},
            "<home>/.config/shooter": {"tags": ["config"]},
            "<base>/linux.cfg": {"tags": ["config"], "when": [{"os": "linux"}]},
        }, "registry": {"HKEY_CURRENT_USER/Software/Maker/Shooter": {"tags": ["config"]},
                        "HKEY_CURRENT_USER/Software/Maker/Saves": {"tags": ["save"]}}},
        "Solo Linux": {"files": {"<xdgData>/x": {"tags": ["config"]}}},
        "Sin nada": {},
    })
    assert compact == [{"n": "Shooter 9", "s": 555, "g": 77,
                        "c": ["<winDocuments>/Shooter 9/settings"],
                        "v": ["<base>/both.dat", "<winDocuments>/Shooter 9/saves"],     # ajustes y partida juntos: partida
                        "r": ["HKEY_CURRENT_USER/Software/Maker/Shooter"]}]


def test_the_shipped_manifest_loads_and_is_packaged_with_its_licence():
    data = ludusavi.index()
    assert data["games"] > 5000 and len(data["steam"]) > 3000 and data["imported"]
    with gzip.open(ludusavi.FILE, "rt", encoding="utf-8") as handle:
        shipped = json.load(handle)
    assert shipped["source"] == "https://github.com/mtkennerly/ludusavi-manifest" and "MIT" in shipped["license"]
    assert all(set(row) <= {"n", "s", "g", "c", "v", "r"} for row in shipped["games"])     # solo rutas, ningún texto
    spec = (ROOT / "packaging" / "nexus-agent.spec").read_text(encoding="utf-8")
    assert '"ludusavi_manifest.json.gz"' in spec
    notices = (ROOT / "packaging" / "THIRD-PARTY-NOTICES.txt").read_text(encoding="ascii")
    assert "Ludusavi Manifest" in notices and "Matthew T. Kennerly" in notices
    assert not (ROOT / "packaging" / "import_ludusavi.py").exists()                        # la herramienta no se instala
    assert "import_ludusavi" not in (ROOT / "packaging" / "build.ps1").read_text(encoding="utf-8")


# ---------------------------------------------------------------- buscar el juego y resolver sus rutas

def test_a_game_is_found_by_store_number_or_by_exact_name_never_by_a_similar_one(tmp_path):
    path = manifest(tmp_path, [{"n": "Shooter 9", "s": 555, "c": ["<base>/a.ini"]},
                               {"n": "Shooter 9: Remastered", "c": ["<base>/b.ini"]}])
    by_id = Game("steam-555", "Otro nombre en la tienda", tmp_path, app_id="555")
    assert ludusavi.find(by_id, path)["n"] == "Shooter 9"
    by_name = Game("epic-x", "SHOOTER™ 9", tmp_path, launcher="epic")
    assert ludusavi.find(by_name, path)["n"] == "Shooter 9"
    assert ludusavi.find(Game("epic-y", "Shooter", tmp_path, launcher="epic"), path) is None
    assert ludusavi.find(Game("epic-z", "Shooter 9 Remastered Deluxe", tmp_path, launcher="epic"), path) is None
    # un número de otra tienda no cuenta como número de Steam
    assert ludusavi.find(Game("epic-555", "Nada que ver", tmp_path, launcher="epic", app_id="555"), path) is None


def test_paths_resolve_to_this_pc_with_wildcards_and_onedrive_documents(tmp_path):
    locations, game, profile = shooter(tmp_path, onedrive=True)
    assert "OneDrive" in str(profile)
    found = ludusavi.expand("<winDocuments>/Shooter 9/settings", game, locations)
    assert found == [profile.parent.parent]
    assert ludusavi.expand("<home>/Documents/Shooter 9/settings/*/PROFSAVE_profile", game, locations) == [profile]
    assert ludusavi.expand("<winDocuments>/Shooter 9/settings/<storeUserId>/PROFSAVE*", game, locations) == [
        profile.with_name("PROFSAVE"), profile]
    local = write(locations.local / "Shooter9" / "555" / "video.cfg", "x")
    assert ludusavi.expand("<winLocalAppData>/Shooter9/<storeGameId>/video.cfg", game, locations) == [local]
    assert ludusavi.expand("<home>/AppData/Local/Shooter9/**/video.cfg", game, locations) == [local]
    base = write(game.install_dir / "config" / "user.ini", "x")
    assert ludusavi.expand("<base>/config/*.ini", game, locations) == [base]
    # lo que NEXUS no sabe resolver, o lo que se sale de su carpeta, no da nada
    assert ludusavi.expand("<winProgramData>/Shooter9", game, locations) == []
    assert ludusavi.expand("<base>/<desconocido>/x.ini", game, locations) == []
    assert ludusavi.expand("<base>/../../otro", game, locations) == []
    assert ludusavi.expand("C:/Windows/win.ini", game, locations) == []


# ---------------------------------------------------------------- el detector con la capa nueva

def test_the_manifest_finds_settings_the_other_layers_could_not(tmp_path):
    locations, game, profile = shooter(tmp_path)
    without = detector.Detector(None, locations, registry=lambda *a: None, manifest=manifest(tmp_path, []))
    assert without.detect(game)["files"] == []                    # antes: nada (el archivo no tiene extensión)
    path = manifest(tmp_path, [{"n": "Shooter 9", "s": 555, "c": ["<winDocuments>/Shooter 9/settings"]}])
    found = detector.Detector(None, locations, registry=lambda *a: None, manifest=path).detect(game)
    assert [f["path"] for f in found["files"]] == [str(profile)]
    best = found["best"]
    assert best["layer"] == detector.LAYER_MANIFEST and best["origin"] == detector.MANIFEST_ORIGIN
    assert best["confidence"] == detector.MEDIUM and best["role"] == detector.ROLE_PLAYER
    assert {"GstRender.TextureQuality", "GstRender.ShadowQuality"} <= {e["key"] for e in best["entries"]}
    # el binario de al lado se mira y se rechaza diciendo por qué; nada se inventa
    assert [r["layer"] for r in found["rejected"]] == [detector.LAYER_MANIFEST]
    assert found["rejected"][0]["path"].endswith("PROFSAVE") and "binario" in found["rejected"][0]["reason"]
    assert any("Ludusavi: «Shooter 9»" in line for line in found["trace"])
    assert detector.LAYER_LABEL[detector.LAYER_MANIFEST] == "3 · manifiesto"


def test_a_file_must_still_contain_graphics_settings_to_be_accepted(tmp_path):
    locations, game, profile = shooter(tmp_path)
    profile.write_text("PlayerName Leo\r\nLanguage es\r\n", encoding="utf-8")
    path = manifest(tmp_path, [{"n": "Shooter 9", "s": 555, "c": ["<winDocuments>/Shooter 9/settings"]}])
    found = detector.Detector(None, locations, registry=lambda *a: None, manifest=path).detect(game)
    assert found["files"] == [] and len(found["rejected"]) == 2


def test_saved_games_named_by_the_manifest_are_never_offered(tmp_path):
    locations, game, profile = shooter(tmp_path)
    settings = profile.parent.parent
    save_with_settings_inside = write(settings / "saves" / "slot1.cfg", PROFILE)
    mixed = write(settings / "steam" / "campaign_settings.cfg", PROFILE)
    path = manifest(tmp_path, [{"n": "Shooter 9", "s": 555,
                                "c": ["<winDocuments>/Shooter 9/settings", "<winDocuments>/Shooter 9/settings/steam/*.cfg"],
                                "v": ["<winDocuments>/Shooter 9/settings/saves",
                                      "<winDocuments>/Shooter 9/settings/steam/campaign_settings.cfg"]}])
    found = detector.Detector(None, locations, registry=lambda *a: None, manifest=path).detect(game)
    paths = [f["path"] for f in found["files"]] + [r["path"] for r in found["rejected"]]
    assert str(profile) in paths
    assert str(save_with_settings_inside) not in paths and str(mixed) not in paths


def test_what_the_engine_layer_already_found_keeps_its_layer_and_unknown_games_change_nothing(tmp_path):
    locations = home_of(tmp_path)
    install = unreal_install(tmp_path)
    gus = write(locations.local / "InternalName" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS)
    game = Game("steam-1", "Store Name", install, app_id="1")
    path = manifest(tmp_path, [{"n": "Store Name", "s": 1,
                                "c": ["<winLocalAppData>/InternalName/Saved/Config/Windows"]}])
    found = detector.Detector(None, locations, manifest=path).detect(game)
    assert [(f["path"], f["layer"]) for f in found["files"]] == [(str(gus), detector.LAYER_ENGINE)]
    unknown = detector.Detector(None, locations, manifest=manifest(tmp_path, [])).detect(game)
    assert [(f["path"], f["layer"]) for f in unknown["files"]] == [(str(gus), detector.LAYER_ENGINE)]
    assert any("el manifiesto no conoce este juego" in line for line in unknown["trace"])


def test_a_broken_or_missing_manifest_does_not_break_the_detector(tmp_path):
    locations, game, _ = shooter(tmp_path)
    broken = tmp_path / "roto.json.gz"
    broken.write_bytes(b"esto no es gzip")
    for path in (broken, tmp_path / "no-existe.json.gz"):
        found = detector.Detector(None, locations, registry=lambda *a: None, manifest=path).detect(game)
        assert found["files"] == [] and ludusavi.index(path)["games"] == 0


def test_an_older_cache_is_searched_again_once_only_for_games_the_manifest_knows(tmp_path):
    locations, game, profile = shooter(tmp_path)
    data = tmp_path / "data"
    empty, knows = manifest(tmp_path / "a", []) if (tmp_path / "a").mkdir() is None else None, None
    knows = manifest(tmp_path, [{"n": "Shooter 9", "s": 555, "c": ["<winDocuments>/Shooter 9/settings"]}])
    other = write(locations.documents / "Shooter 9" / "video_settings.ini", "[Video]\nShadowQuality=2\nTextureQuality=1\n")
    first = detector.Detector(data, locations, registry=lambda *a: None, manifest=empty).detect(game)
    assert [f["path"] for f in first["files"]] == [str(other)] and first["source"] == "scan"
    again = detector.Detector(data, locations, registry=lambda *a: None, manifest=empty).detect(game)
    assert again["source"] == "cache"                              # sin manifiesto para el juego, la caché vale
    updated = detector.Detector(data, locations, registry=lambda *a: None, manifest=knows)
    found = updated.detect(game)
    assert found["source"] == "scan" and str(profile) in [f["path"] for f in found["files"]]
    assert updated.detect(game)["source"] == "cache"               # y ya no se vuelve a buscar
    detector.close_log()
