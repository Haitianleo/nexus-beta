"""0.41: ficha universal de cada juego, datos de Steam por juego, ruta real de Steam, Battle.net y motores nuevos."""

import os
import struct
from pathlib import Path

from nexus_agent.modules.game_center.library import real_steam_dir
from nexus_agent.modules.game_center.scanners import BattleNetScanner
from nexus_agent.modules.game_center.scanners.battlenet import products
from nexus_agent.modules.game_config import binfo, engines, gameintel, steam_appinfo

from test_game_config_phase2 import world


def test_the_sheet_of_any_game_says_what_it_is_and_what_nexus_can_do(tmp_path):
    service, ini, library, *_ = world(tmp_path)
    install = library.game.install_dir
    plugins = install / "Engine" / "Plugins" / "Runtime" / "Nvidia" / "DLSS" / "Binaries" / "ThirdParty" / "Win64"
    plugins.mkdir(parents=True)
    (plugins / "nvngx_dlss.dll").write_bytes(b"MZ" + bytes(200))
    (install / "libxess.dll").write_bytes(b"MZ" + bytes(200))
    saves = ini.parent.parent.parent / "SaveGames"
    saves.mkdir(parents=True, exist_ok=True)
    d = service.intel("steam-9")
    assert d["game"]["name"] == "My Game" and d["engine"]["name"] == "Unreal Engine"
    assert {u["family"] for u in d["upscalers"]} == {"DLSS", "XeSS"}           # también a 9 niveles de profundidad
    assert d["settings"]["total"] > 0 and d["settings"]["modifiable"] > 0
    names = {c["name"]: c["status"] for c in d["capabilities"]}
    assert names["Leer los ajustes del juego"] == names["Medir FPS"] == "confirmed"
    # escribir es posible, pero nada está comprobado en este juego: no se afirma que se pueda cambiar
    assert names["Cambiar los ajustes del juego"] == names["Variables del motor (Engine.ini)"] == "untested"
    assert {c["category"] for c in d["settings"]["checklist"]} >= {"Sombras", "DLSS", "FSR", "XeSS", "Ray tracing", "Cámara"}
    assert d["play"]["mode_text"] == "Modo de juego sin confirmar"            # sin ficha de Steam: no se inventa


def test_an_unknown_game_still_gets_a_sheet_with_its_limits(tmp_path):
    service, ini, library, *_ = world(tmp_path)
    for child in list(library.game.install_dir.iterdir()):
        if child.is_dir():
            import shutil
            shutil.rmtree(child)
    (library.game.install_dir / "juego.exe").write_bytes(b"MZ" + bytes(100))
    (library.game.install_dir / "datos.archive").write_bytes(b"XXXX" + bytes(100))
    d = service.intel("steam-9")
    assert d["engine"]["name"] is None and any("Motor no reconocido" in x for x in d["limits"])
    assert d["containers"][0]["type"] == ".archive sin firma conocida"          # la extensión sola no basta


def test_encrypted_looking_files_are_told_apart_from_compressed_and_text():
    import zlib
    assert binfo.content_kind(b"[Section]\nKey=Value\n" * 50) == "texto"
    assert binfo.content_kind(zlib.compress(os.urandom(20000))) == "comprimido"
    assert binfo.content_kind(os.urandom(20000)) == "cifrado (probable)"
    assert binfo.content_kind(bytes(range(256)) * 10 + b"\x00" * 4000) == "binario legible"


def _appinfo_v29(apps: dict[int, dict]) -> bytes:
    """appinfo.vdf v29 con la tabla de claves al final, como lo escribe Steam."""
    keys: list[str] = []

    def kid(k):
        if k not in keys:
            keys.append(k)
        return struct.pack("<i", keys.index(k))

    def kv(d):
        out = b""
        for k, v in d.items():
            if isinstance(v, dict):
                out += b"\x00" + kid(k) + kv(v)
            else:
                out += b"\x01" + kid(k) + str(v).encode() + b"\x00"
        return out + b"\x08"

    body = b""
    for appid, data in apps.items():
        payload = bytes(4 + 4 + 8 + 20 + 4 + 20) + kv({"appinfo": data})
        body += struct.pack("<II", appid, len(payload)) + payload
    body += struct.pack("<I", 0)
    head_len = 16
    table_at = head_len + len(body)
    table = struct.pack("<I", len(keys)) + b"".join(k.encode() + b"\x00" for k in keys)
    return struct.pack("<IIq", 0x07564429, 1, table_at) + body + table


def test_play_modes_come_from_the_games_own_steam_page(tmp_path):
    raw = _appinfo_v29({10: {"common": {"name": "Solo", "category": {"category_2": "1", "category_22": "1"}}},
                        20: {"common": {"name": "Versus", "category": {"category_1": "1", "category_36": "1", "category_49": "1"}}}})
    (tmp_path / "appcache").mkdir()
    (tmp_path / "appcache" / "appinfo.vdf").write_bytes(raw)
    solo = steam_appinfo.play_modes(steam_appinfo.load(tmp_path, "10"))
    versus = steam_appinfo.play_modes(steam_appinfo.load(tmp_path, "20"))
    assert solo == {"known": True, "single": True, "multiplayer": False, "competitive": False, "labels": ["Un jugador"]}
    assert versus["multiplayer"] and versus["competitive"] and "JcJ en línea" in versus["labels"]
    assert steam_appinfo.play_modes(steam_appinfo.load(tmp_path, "999"))["known"] is False


def test_the_real_steam_folder_wins_over_a_registry_value_someone_rewrote(tmp_path):
    fake = tmp_path / "juego" / "steam"                  # lo que deja un emulador de la API de Steam
    fake.mkdir(parents=True)
    real = tmp_path / "Steam"
    (real / "steamapps").mkdir(parents=True)
    (real / "steam.exe").write_bytes(b"MZ")
    assert real_steam_dir([str(fake), None, str(real)]) == real
    assert real_steam_dir([str(real / "steam.exe")]) == real
    assert real_steam_dir([str(fake)]) is None


def _pb_field(number: int, payload: bytes) -> bytes:
    def varint(n):
        out = b""
        while True:
            b = n & 0x7F
            n >>= 7
            out += bytes([b | (0x80 if n else 0)])
            if not n:
                return out
    return varint(number << 3 | 2) + varint(len(payload)) + payload


def test_battlenet_games_come_from_its_product_database(tmp_path):
    ow = tmp_path / "Overwatch"
    ow.mkdir()
    db = b"".join([
        _pb_field(1, _pb_field(1, b"prometheus") + _pb_field(2, b"Pro") + _pb_field(3, _pb_field(1, str(ow).encode()))),
        _pb_field(1, _pb_field(1, b"agent") + _pb_field(2, b"agent") + _pb_field(3, _pb_field(1, b"C:/no"))),
        _pb_field(1, _pb_field(1, b"fenris") + _pb_field(2, b"Fen") + _pb_field(3, _pb_field(1, b"C:/no/existe"))),
    ])
    assert [p["uid"] for p in products(db)] == ["prometheus", "agent", "fenris"]
    (tmp_path / "Agent").mkdir()
    (tmp_path / "Agent" / "product.db").write_bytes(db)
    games = BattleNetScanner(tmp_path).games()
    assert [(g.id, g.name, g.launch_uri) for g in games] == [("battlenet-prometheus", "Overwatch 2", "battlenet://Pro")]
    assert BattleNetScanner(tmp_path / "nada").games() == []


def test_new_engines_are_recognized_by_their_traces(tmp_path):
    gm = tmp_path / "gm"
    gm.mkdir()
    (gm / "data.win").write_bytes(b"FORM" + bytes(20))
    assert engines.detect_engine(gm)["name"] == "GameMaker"
    s2 = tmp_path / "s2"
    (s2 / "game" / "bin" / "win64").mkdir(parents=True)
    assert engines.detect_engine(s2)["name"] == "Source 2"
    rp = tmp_path / "rp"
    (rp / "renpy").mkdir(parents=True)
    assert engines.detect_engine(rp)["name"] == "Ren'Py"
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "data.win").write_bytes(b"no es GameMaker")
    assert engines.detect_engine(fake)["name"] is None                     # sin su firma no cuenta


def test_executable_version_is_read_even_when_resources_were_moved(tmp_path):
    marker = "VS_VERSION_INFO".encode("utf-16-le")
    block = marker + b"\x00\x00" + "FileVersion".encode("utf-16-le") + b"\x00\x00" + "1.2.3".encode("utf-16-le") + b"\x00\x00"
    pe = bytearray(4096)
    pe[:2] = b"MZ"
    struct.pack_into("<I", pe, 0x3C, 0x80)
    pe[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", pe, 0x86, 0)                                    # sin secciones .rsrc
    exe = tmp_path / "juego.exe"
    exe.write_bytes(bytes(pe) + bytes(5000) + block)
    assert binfo.pe_version(exe)["FileVersion"] == "1.2.3"


def test_the_installer_carries_the_risk_evidence_list():
    spec = (Path(__file__).resolve().parents[1] / "packaging" / "nexus-agent.spec").read_text(encoding="utf-8")
    assert "risk_rules.json" in spec
    assert gameintel.UPSCALER_DLLS["nvngx_dlss.dll"][0] == "DLSS"


# ---- Auditoría de la 0.41: juegos instalados, desinstalados y rutas que no existen, por lanzador

def test_steam_lists_only_installed_games_and_ignores_leftovers_and_broken_manifests(tmp_path):
    from nexus_agent.modules.game_center.library import SteamScanner
    steam = tmp_path / "Steam"
    apps = steam / "steamapps"
    (apps / "common" / "Instalado").mkdir(parents=True)
    (apps / "common" / "Restos de uno desinstalado").mkdir(parents=True)        # carpeta sin manifiesto
    (steam / "steam.exe").write_bytes(b"MZ")
    (apps / "appmanifest_10.acf").write_text('"AppState"\n{\n "appid" "10"\n "name" "Instalado"\n "installdir" "Instalado"\n}\n')
    (apps / "appmanifest_20.acf").write_text('"AppState"\n{\n "appid" "20"\n "name" "Sin carpeta"\n "installdir" "Borrado"\n}\n')
    (apps / "appmanifest_30.acf").write_text("esto no es un manifiesto")
    (apps / "appmanifest_228980.acf").write_text('"AppState"\n{\n "appid" "228980"\n "name" "Steamworks Common Redistributables"\n "installdir" "Instalado"\n}\n')
    games = SteamScanner(steam).games()
    assert [(g.app_id, g.name) for g in games] == [("10", "Instalado")]


def test_epic_lists_only_manifests_whose_folder_exists(tmp_path):
    import json as _json
    from nexus_agent.modules.game_center.library import EpicScanner
    manifests = tmp_path / "Manifests"
    manifests.mkdir()
    real = tmp_path / "Juegos" / "Real"
    real.mkdir(parents=True)
    game = {"bIsApplication": True, "AppCategories": ["public", "games"]}
    (manifests / "a.item").write_text(_json.dumps({**game, "AppName": "real", "DisplayName": "Real", "InstallLocation": str(real),
                                                   "LaunchExecutable": "Real.exe"}))
    (manifests / "b.item").write_text(_json.dumps({**game, "AppName": "gone", "DisplayName": "Borrado",
                                                   "InstallLocation": str(tmp_path / "no-existe")}))
    (manifests / "c.item").write_text("{roto")
    games = EpicScanner(manifests_dir=manifests, catalog_file=tmp_path / "nada.bin").games()
    assert [g.name for g in games] == ["Real"]


def test_steam_tells_confirmed_from_probable_and_never_lists_a_game_twice(tmp_path):
    from nexus_agent.modules.game_center.library import SteamScanner
    steam, other = tmp_path / "Steam", tmp_path / "D" / "SteamLibrary"
    for lib in (steam, other):
        (lib / "steamapps" / "common").mkdir(parents=True)
    (steam / "steam.exe").write_bytes(b"MZ")
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n "0"\n {\n  "path" "%s"\n }\n "1"\n {\n  "path" "%s"\n }\n}\n'
        % (str(steam).replace("\\", "\\\\"), str(other).replace("\\", "\\\\")))
    def manifest(lib, appid, name, folder, flags="4", exe=True):
        (lib / "steamapps" / "common" / folder).mkdir(exist_ok=True)
        if exe:
            (lib / "steamapps" / "common" / folder / "Juego.exe").write_bytes(b"MZ")
        (lib / "steamapps" / f"appmanifest_{appid}.acf").write_text(
            f'"AppState"\n{{\n "appid" "{appid}"\n "name" "{name}"\n "installdir" "{folder}"\n "StateFlags" "{flags}"\n}}\n')
    manifest(steam, "10", "Completo", "Completo")
    manifest(steam, "20", "Bajando", "Bajando", flags="1026")
    manifest(steam, "30", "Vacio", "Vacio", exe=False)
    manifest(other, "40", "En otra biblioteca", "Otra")                      # biblioteca secundaria (otro disco)
    manifest(other, "10", "Completo", "Copia vieja")                         # el mismo juego otra vez
    games = {g.app_id: g for g in SteamScanner(steam).games()}
    assert sorted(games) == ["10", "20", "30", "40"] and games["10"].install_dir.name == "Completo"
    assert games["10"].detection()["level"] == games["40"].detection()["level"] == "confirmed"
    assert games["20"].detection()["level"] == "probable" and "a medias" in games["20"].detection()["reasons"][0]
    assert games["30"].detection()["level"] == "probable" and "ejecutable" in games["30"].detection()["reasons"][0]


def test_engine_versions_are_read_or_said_to_be_unknown(tmp_path):
    rp = tmp_path / "rp"
    (rp / "renpy").mkdir(parents=True)
    (rp / "renpy" / "vc_version.py").write_text("branch = 'fix'\nversion = '8.1.3.23091805'\n")
    files = [rp / "renpy" / "vc_version.py"]
    assert gameintel._engine_version({"name": "Ren'Py"}, files, None)["version"] == "8.1.3.23091805"
    unknown = gameintel._engine_version({"name": "GameMaker"}, [], None)
    assert unknown["version"] is None and "no se supone ninguna" in unknown["note"]


def test_a_folder_bigger_than_the_cap_is_said_not_hidden(tmp_path, monkeypatch):
    service, ini, library, *_ = world(tmp_path)
    monkeypatch.setattr(gameintel, "MAX_FILES", 3)
    for i in range(5):
        (library.game.install_dir / f"extra{i}.bin").write_bytes(b"x")
    d = service.intel("steam-9")
    assert any("más de 3 archivos" in x for x in d["limits"])


def test_reading_an_executable_twice_uses_the_cache_until_it_changes(tmp_path):
    exe = tmp_path / "juego.exe"
    exe.write_bytes(b"MZ" + bytes(100) + b"Godot Engine v4.2.1.stable")
    assert binfo.scan(exe, (binfo.GODOT_VERSION,)) == ["Godot Engine v4.2.1.stable"]
    calls = []
    real = binfo._scan
    binfo._scan = lambda *a: calls.append(1) or real(*a)
    try:
        assert binfo.scan(exe, (binfo.GODOT_VERSION,)) == ["Godot Engine v4.2.1.stable"] and not calls
        exe.write_bytes(b"MZ" + bytes(100) + b"Godot Engine v4.3.0.stable")          # el juego se actualizó
        assert binfo.scan(exe, (binfo.GODOT_VERSION,)) == ["Godot Engine v4.3.0.stable"] and calls
    finally:
        binfo._scan = real
