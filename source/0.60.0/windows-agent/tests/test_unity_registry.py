"""0.43: NEXUS escribe los ajustes de juegos de Unity en el registro de Windows, con copia y vuelta atrás.

TODO es SIMULADO: el registro es uno de mentira en memoria (`FakeRegistry`) con claves de prueba. Ninguna
prueba toca el registro real de Windows (conftest lo impide). El juego «Muck» de aquí es una carpeta de
prueba con la forma de un juego de Unity, no el juego real.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from nexus_agent.core.audit import AuditLog
from nexus_agent.modules.game_config import ConfigError, GameConfigService, discovery, registry_store

from test_game_config import FakeGame
from test_game_config_phase2 import FakeNvidia, Library, samples

KEY = "HKCU\\Software\\Dani\\Muck"
XML = ('<?xml version="1.0" encoding="utf-8"?>\r\n<PlayerSave><shadowQuality>3</shadowQuality>'
       '<textureQuality>1</textureQuality><lightingQuality>2</lightingQuality>'
       '<resolution><x>1920</x><y>1080</y></resolution><vSync>0</vSync><volume>4</volume></PlayerSave>'
       ).encode("utf-8") + b"\x00"


class FakeRegistry:
    """Registro de mentira: {clave: [(nombre, valor, tipo)]}. Lo que no existe no se puede escribir."""

    def __init__(self, keys):
        self.keys = {k: list(v) for k, v in keys.items()}
        self.writes = []

    def values(self, path):
        if str(path) not in self.keys:
            raise registry_store.RegistryError("no existe")
        return list(self.keys[str(path)])

    def set(self, path, name, value, kind):
        rows = self.keys[str(path)]
        index = next((i for i, row in enumerate(rows) if row[0] == name), None)
        if index is None:
            raise registry_store.RegistryError("NEXUS nunca crea valores")
        rows[index] = (name, value, kind)
        self.writes.append((str(path), name))

    def reader(self, company_product, name):
        rows = [(n, v, k) for n, v, k in self.keys.get(KEY, []) if k != registry_store.OTHER]
        return {"key": KEY, "entries": discovery.registry_entries(rows)} if rows else None


def values():
    return [("Screenmanager Fullscreen mode_h3630240806", 3, "dword"),
            ("UnityGraphicsQuality_h1669003810", 4, "dword"),
            ("ShadowQualityLevel_h11", 2, "dword"),
            ("MasterVolume_h22", None, "other"),                 # un decimal de Unity (8 bytes): no se toca
            ("save_h2088338340", XML, "binary"),
            ("unity.player_session_count_h922449978", b"3\x00", "binary")]


def world(tmp_path, monkeypatch, anticheat=None):
    registry = FakeRegistry({KEY: values()})
    monkeypatch.setattr(registry_store, "BACKEND", registry)
    install = tmp_path / "Muck"
    (install / "Muck_Data").mkdir(parents=True)
    (install / "UnityPlayer.dll").write_bytes(b"")
    (install / "Muck.exe").write_bytes(b"MZ")
    (install / "Muck_Data" / "app.info").write_text("Dani\nMuck\n", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    locations = discovery.Locations(home=home, env={"LOCALAPPDATA": str(home / "AppData" / "Local"),
                                                    "APPDATA": str(home / "AppData" / "Roaming")})
    library = Library(FakeGame("steam-7", "Muck", install, anticheat))
    history = []
    service = GameConfigService(
        library, tmp_path / "data", history=lambda game_id: list(history), locations=locations, nvidia=FakeNvidia(),
        windows=lambda exes: {"available": True, "has_entry": False, "entry": None, "user_defaults": [],
                              "system": [], "note": ""},
        registry=registry.reader, audit=AuditLog(tmp_path / "audit.jsonl"))
    return service, registry, library, history


def setting(service, key):
    return next(s for s in service.analyze("steam-7")["settings"] if s["key"] == key)


def play(service, library, history, fps, game_does=None):
    start = datetime.now(timezone.utc) - timedelta(days=5) + timedelta(hours=len(history) // 100 + 1)
    changes = service._changes("steam-7")
    if changes.get("experiment"):
        changes["experiment"]["written_at"] = (start - timedelta(seconds=5)).isoformat()
        service._save_changes("steam-7", changes)
    library.open = True
    history.extend(samples(130, fps, start))
    if game_does:
        game_does()
    library.open = False
    return service.on_game_closed("steam-7")


# ---------------------------------------------------------------- la pieza suelta

def test_one_number_is_written_with_a_copy_of_the_whole_key_and_restore_is_exact(tmp_path, monkeypatch):
    registry = FakeRegistry({KEY: values()})
    monkeypatch.setattr(registry_store, "BACKEND", registry)
    original = registry.values(KEY)
    backup = tmp_path / "copias" / "Muck"
    assert registry_store.read_value(KEY, "registro", "ShadowQualityLevel") == "2"
    assert registry_store.write_one(KEY, "registro", "ShadowQualityLevel", "1", backup) == {"before": "2"}
    now = registry.values(KEY)
    assert [row for row in now if row not in original] == [("ShadowQualityLevel_h11", 1, "dword")]
    saved = json.loads(backup.read_text(encoding="utf-8"))
    assert saved["registry"] == KEY and len(saved["values"]) == 5            # todo menos el decimal
    registry_store.write_one(KEY, "registro", "UnityGraphicsQuality", "2", backup)
    assert json.loads(backup.read_text(encoding="utf-8")) == saved            # la copia es la del original
    assert sorted(registry_store.restore(backup, KEY)) == ["ShadowQualityLevel_h11", "UnityGraphicsQuality_h1669003810"]
    assert registry.values(KEY) == original


def test_a_setting_inside_an_xml_value_changes_only_that_piece_of_text(tmp_path, monkeypatch):
    registry = FakeRegistry({KEY: values()})
    monkeypatch.setattr(registry_store, "BACKEND", registry)
    original = registry.values(KEY)
    section = "registro · save · PlayerSave"
    assert registry_store.read_value(KEY, section, "shadowQuality") == "3"
    assert registry_store.write_one(KEY, section, "shadowQuality", "2", tmp_path / "copia")["before"] == "3"
    new = dict((n, v) for n, v, _ in registry.values(KEY))["save_h2088338340"]
    assert new == XML.replace(b"<shadowQuality>3<", b"<shadowQuality>2<") and new.endswith(b"\x00")
    registry_store.restore(tmp_path / "copia", KEY)
    assert registry.values(KEY) == original


def test_nothing_is_created_and_odd_values_are_refused(tmp_path, monkeypatch):
    registry = FakeRegistry({KEY: values()})
    monkeypatch.setattr(registry_store, "BACKEND", registry)
    original = registry.values(KEY)
    for section, key, target in (("registro", "NoExiste", "1"), ("registro", "ShadowQualityLevel", "alto"),
                                 ("registro", "ShadowQualityLevel", "-1"), ("registro", "MasterVolume", "1"),
                                 ("registro", "unity.player_session_count", "4"),
                                 ("registro · save · PlayerSave", "nuevo", "1"),
                                 ("registro · save · PlayerSave", "shadowQuality", "a<b")):
        with pytest.raises(registry_store.RegistryError):
            registry_store.write_one(KEY, section, key, target, tmp_path / "copia")
    assert registry.values(KEY) == original and not registry.writes
    for bad in ("HKLM\\Software\\X\\Y", "HKCU\\Software\\Solo", "HKCU\\Software\\..\\..\\X", "C:\\archivo"):
        with pytest.raises(registry_store.RegistryError):
            registry_store._subkey(bad)


def test_if_the_registry_does_not_end_as_expected_it_is_left_as_it_was(tmp_path, monkeypatch):
    class Stubborn(FakeRegistry):
        def set(self, path, name, value, kind):
            super().set(path, name, value, kind)
            if len(self.writes) == 1:                                # otro programa toca otro valor a la vez
                self.keys[KEY][0] = ("Screenmanager Fullscreen mode_h3630240806", 1, "dword")

    registry = Stubborn({KEY: values()})
    monkeypatch.setattr(registry_store, "BACKEND", registry)
    with pytest.raises(registry_store.RegistryError, match="no quedó como se esperaba"):
        registry_store.write_one(KEY, "registro", "ShadowQualityLevel", "1", tmp_path / "copia")
    assert registry_store.read_value(KEY, "registro", "ShadowQualityLevel") == "2"


def test_restore_keeps_what_the_game_added_and_never_creates_values(tmp_path, monkeypatch):
    registry = FakeRegistry({KEY: values()})
    monkeypatch.setattr(registry_store, "BACKEND", registry)
    registry_store.write_one(KEY, "registro", "ShadowQualityLevel", "1", tmp_path / "copia")
    registry.keys[KEY].append(("NuevoDelJuego_h9", 7, "dword"))
    registry.keys[KEY] = [row for row in registry.keys[KEY] if not row[0].startswith("UnityGraphicsQuality")]
    registry_store.restore(tmp_path / "copia", KEY)
    names = dict((n, v) for n, v, _ in registry.values(KEY))
    assert names["ShadowQualityLevel_h11"] == 2 and names["NuevoDelJuego_h9"] == 7
    assert "UnityGraphicsQuality_h1669003810" not in names
    with pytest.raises(registry_store.RegistryError):
        registry_store.restore(tmp_path / "copia", "HKCU\\Software\\Otra\\Clave")


# ---------------------------------------------------------------- por el servicio, como un juego más

def test_unity_settings_in_the_registry_are_writable_with_a_scale_from_the_registry_itself(tmp_path, monkeypatch):
    service, registry, library, history = world(tmp_path, monkeypatch)
    row = setting(service, "ShadowQualityLevel")
    assert row["format"] == "registro" and row["state"] == "MODIFICABLE" and row["scale"]["values"] == ["1", "2", "3", "4"]
    inner = setting(service, "shadowQuality")
    assert inner["state"] == "MODIFICABLE" and inner["section"] == "registro · save · PlayerSave"
    with pytest.raises(ConfigError):
        service.start_experiment("steam-7", "ShadowQualityLevel", "9")     # fuera de la escala: no se escribe


def test_experiment_cancel_and_restore_all_leave_the_registry_exact(tmp_path, monkeypatch):
    service, registry, library, history = world(tmp_path, monkeypatch)
    original = registry.values(KEY)
    service.start_experiment("steam-7", "ShadowQualityLevel", "1")
    assert registry_store.read_value(KEY, "registro", "ShadowQualityLevel") == "1"
    library.open = True
    with pytest.raises(ConfigError):
        service.cancel_experiment("steam-7")                               # con el juego abierto no se escribe
    library.open = False
    service.cancel_experiment("steam-7")
    assert registry.values(KEY) == original
    service.start_experiment("steam-7", "shadowQuality", "2")
    assert registry.values(KEY) != original
    rows = service.restore_all()
    assert rows[0]["problems"] == [] and registry.values(KEY) == original
    assert not list((tmp_path / "data" / "graphics" / "backups" / "steam-7").glob("*"))


def test_auto_ai_runs_the_whole_cycle_alone_on_a_unity_game(tmp_path, monkeypatch):
    service, registry, library, history = world(tmp_path, monkeypatch)
    original = registry.values(KEY)
    history.extend(samples(30, 60.0, datetime.now(timezone.utc) - timedelta(days=9)))
    entry = service.auto_game("steam-7")
    assert entry["problems"] == []
    first = service._changes("steam-7")["experiment"]
    assert first and first["auto"] and registry.values(KEY) != original
    play(service, library, history, 72.0)                                  # el juego lo conserva y suben los FPS
    done = service._changes("steam-7")["file_tests"]["done"]
    assert done[first["key"]] == "kept"
    second = service._changes("steam-7")["experiment"]
    assert second and second["key"] != first["key"]

    def game_puts_it_back():                                               # el juego reescribe su valor al salir
        name = next(n for n, _, _ in registry.keys[KEY] if registry_store._clean(n) in (second["key"], "save"))
        old = next(row for row in original if row[0] == name)
        registry.keys[KEY] = [old if row[0] == name else row for row in registry.keys[KEY]]

    play(service, library, history, 72.0, game_does=game_puts_it_back)
    assert service._changes("steam-7")["file_tests"]["done"][second["key"]] == "solo_menu"
    rows = service.restore_all()
    assert rows[0]["problems"] == [] and registry.values(KEY) == original


def test_with_anticheat_the_registry_is_not_written_without_permission(tmp_path, monkeypatch):
    service, registry, library, history = world(tmp_path, monkeypatch, anticheat="Easy Anti-Cheat")
    service.auto_game("steam-7")
    assert not registry.writes
    with pytest.raises(ConfigError):
        service.start_experiment("steam-7", "ShadowQualityLevel", "1")
