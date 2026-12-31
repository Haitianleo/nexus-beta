"""Configuración interna de juegos Unreal: se lee de dentro de los .pak, nunca se escribe ni se descifra."""

import hashlib
import struct

from nexus_agent.modules.game_config import ue_pak

from test_game_config_phase2 import world

SCALABILITY = ("[ShadowQuality@0]\nr.ShadowQuality=0\nr.Shadow.MaxResolution=512\n\n"
               "[ShadowQuality@3]\nr.ShadowQuality=5\n-r.Shadow.MaxResolution=512\nr.Shadow.CSM.MaxCascades=4\n")
BASE = "[ShadowQuality@3]\nr.Shadow.MaxResolution=512\nr.Shadow.RadiusThreshold=0.01\n\n[FoliageQuality@1]\nfoliage.DensityScale=0.4\n"
ENGINE = "[/Script/Engine.RendererSettings]\nr.RayTracing=True\nr.AntiAliasingMethod=4\nr.Otra=1\n"
WINDOWS = "[/Script/Engine.RendererSettings]\nr.RayTracing=False\n"


def fstr(text: str) -> bytes:
    return struct.pack("<i", len(text) + 1) + text.encode() + b"\x00"


def fake_compress(data: bytes) -> bytes:
    return data[::-1]                       # «compresión» de pega: el descompresor de la prueba le da la vuelta


def fake_decode(blocks):
    return b"".join(data[::-1] for data, usize in blocks)


def make_pak(path, files: dict[str, tuple[str, bool]], encrypted_index=False, version=11):
    """Paquete v11 mínimo. files: nombre -> (texto, ¿comprimido?)."""
    body, encoded, offsets = b"", b"", {}
    for name, (text, compressed) in files.items():
        data = text.encode()
        stored = fake_compress(data) if compressed else data
        offsets[name] = len(encoded)
        flags = (1 << 31) | (1 << 30) | (1 << 29) | ((1 << 23) | (1 << 6) if compressed else 0)
        encoded += struct.pack("<III", flags, len(body), len(data)) + (struct.pack("<I", len(stored)) if compressed else b"")
        record = struct.pack("<qqqI", 0, len(stored), len(data), 1 if compressed else 0) + bytes(20)
        if compressed:
            record += struct.pack("<Iqq", 1, 73, 73 + len(stored))
        record += b"\x00" + struct.pack("<I", len(data) if compressed else 0)
        body += record + stored
    folders: dict[str, list[tuple[str, int]]] = {}
    for name in files:
        folder, _, leaf = name.rpartition("/")
        folders.setdefault(folder + "/", []).append((leaf, offsets[name]))
    full = struct.pack("<i", len(folders))
    for folder, items in folders.items():
        full += fstr(folder) + struct.pack("<i", len(items)) + b"".join(fstr(n) + struct.pack("<i", o) for n, o in items)
    full_offset = len(body)
    primary = (fstr("../../../") + struct.pack("<iQi", len(files), 0, 0) + struct.pack("<iqq", 1, full_offset, len(full))
               + bytes(20) + struct.pack("<i", len(encoded)) + encoded + struct.pack("<i", 0))
    index_offset = full_offset + len(full)
    foot = (bytes(16) + bytes([1 if encrypted_index else 0])
            + struct.pack("<IIQQ", ue_pak.MAGIC, version, index_offset, len(primary)) + bytes(20)
            + b"Oodle".ljust(32, b"\x00") + bytes(32 * 4))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body + full + primary + foot)
    return path


FILES = {"MyGame/Config/DefaultScalability.ini": (SCALABILITY, True),
         "Engine/Config/BaseScalability.ini": (BASE, True),
         "MyGame/Config/DefaultEngine.ini": (ENGINE, False),
         "MyGame/Platforms/Windows/Config/WindowsEngine.ini": (WINDOWS, False),
         "MyGame/Plugins/Algo/Config/DefaultEngine.ini": ("[x]\nr.RayTracing=9\n", False),
         "MyGame/Content/Secreto.bin": ("no se lee", False)}


def test_reads_only_graphics_config_and_never_changes_the_package(tmp_path):
    pak = make_pak(tmp_path / "g" / "MyGame" / "Content" / "Paks" / "pakchunk0-Windows.pak", FILES)
    before = hashlib.sha256(pak.read_bytes()).hexdigest()
    result = ue_pak.read_configs(tmp_path / "g", fake_decode)
    assert result["status"] == ue_pak.READ and result["problems"] == []
    assert set(result["files"]) == {"MyGame/Config/DefaultScalability.ini", "Engine/Config/BaseScalability.ini",
                                    "MyGame/Config/DefaultEngine.ini", "MyGame/Platforms/Windows/Config/WindowsEngine.ini"}
    assert result["files"]["MyGame/Config/DefaultScalability.ini"] == SCALABILITY
    assert hashlib.sha256(pak.read_bytes()).hexdigest() == before


def test_each_quality_level_is_explained_with_the_games_own_values(tmp_path):
    make_pak(tmp_path / "g" / "MyGame" / "Content" / "Paks" / "a.pak", FILES)
    files = ue_pak.read_configs(tmp_path / "g", fake_decode)["files"]
    groups = {g["group"]: g for g in ue_pak.scalability(files)}
    shadows = {level["level"]: level for level in groups["ShadowQuality"]["levels"]}
    assert shadows["0"]["cvars"] == {"r.shadowquality": "0", "r.shadow.maxresolution": "512"}
    # el nivel 3 hereda del motor, el juego quita un valor y añade otros
    assert shadows["3"]["cvars"] == {"r.shadow.radiusthreshold": "0.01", "r.shadowquality": "5", "r.shadow.csm.maxcascades": "4"}
    assert groups["ShadowQuality"]["customized"] and not groups["FoliageQuality"]["customized"]
    assert groups["ShadowQuality"]["key"] == "sg.ShadowQuality" and shadows["3"]["name"] == "Épico"
    # valores de fábrica: lo de Windows manda sobre lo general, y solo las variables que pesan
    assert ue_pak.engine_defaults(files) == {"r.raytracing": "False", "r.antialiasingmethod": "4"}


def test_encrypted_packages_are_reported_and_never_opened(tmp_path):
    make_pak(tmp_path / "g" / "MyGame" / "Content" / "Paks" / "a.pak", FILES, encrypted_index=True)
    result = ue_pak.read_configs(tmp_path / "g", fake_decode)
    assert result["status"] == ue_pak.ENCRYPTED and result["files"] == {} and result["encrypted"] == 1


def test_without_the_decompressor_compressed_files_are_listed_as_problems_not_guessed(tmp_path):
    make_pak(tmp_path / "g" / "MyGame" / "Content" / "Paks" / "a.pak", FILES)
    result = ue_pak.read_configs(tmp_path / "g", None)
    assert "MyGame/Config/DefaultEngine.ini" in result["files"] and "MyGame/Config/DefaultScalability.ini" not in result["files"]
    assert any("nexus-ooz" in problem for problem in result["problems"])


def test_damaged_or_foreign_files_do_not_break_anything(tmp_path):
    paks = tmp_path / "g" / "MyGame" / "Content" / "Paks"
    paks.mkdir(parents=True)
    (paks / "otro.pak").write_bytes(b"no soy un paquete de unreal" * 40)
    good = make_pak(paks / "bueno.pak", FILES)
    broken = good.read_bytes()
    (paks / "roto.pak").write_bytes(broken[:len(broken) - 400] + b"\xff" * 200 + broken[-200:])
    make_pak(paks / "viejo.pak", FILES, version=8)
    result = ue_pak.read_configs(tmp_path / "g", fake_decode)
    assert result["status"] == ue_pak.READ and len(result["files"]) == 4
    assert ue_pak.read_configs(tmp_path / "vacio", fake_decode)["status"] == ue_pak.NO_PAKS


def test_deep_research_includes_what_is_inside_the_packages(tmp_path):
    service, _, library, _, _, _ = world(tmp_path)
    service._pak_decoder = fake_decode
    make_pak(library.game.install_dir / "MyGame" / "Content" / "Paks" / "pakchunk0-Windows.pak", FILES)
    internal = service.research_scan("steam-9")["internal"]
    assert internal["status"] == "LEIDO" and len(internal["files"]) == 4
    assert any(g["name"] == "Sombras" for g in internal["groups"]) and internal["defaults"]["r.raytracing"] == "False"
    assert service.research_status("steam-9")["internal"]["status"] == "LEIDO"      # queda en el cuaderno
