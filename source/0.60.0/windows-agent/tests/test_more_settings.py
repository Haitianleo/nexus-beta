"""Más ajustes de controlador y Windows (0.40): dos ajustes nuevos del controlador NVIDIA, las otras
opciones de Windows por juego y las opciones de arranque de Steam (solo lectura). Con NVAPI y registro
de mentira: nada toca el controlador ni el registro de verdad."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nexus_agent.api.app import create_app
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules.game_config import (
    ConfigError, GameConfigModule, guide, locks, nvidia, optimizer, steam_launch, windows_prefs,
)
from nexus_agent.modules.security_core.policy import required_scope

from test_game_config_phase2 import FakeNvidia
from test_game_optimize import DISPLAY, by_name, setup
from test_guide import INI2, play

EXE = r"C:\Juegos\X\x.exe"
DEFAULTS = {"threaded_optimization": 0, "shader_cache_size": 0x4000}


class Nvidia(FakeNvidia):
    """El controlador de mentira de siempre, enseñando además los dos ajustes nuevos."""

    def read(self, executables):
        base = super().read(executables)
        specs = {s["key"]: s for s in nvidia.SETTINGS}
        base["settings"] = [{"key": key, "label": specs[key]["label"], "category": specs[key]["category"],
                             "value": self.profile.get(key, default),
                             "text": specs[key]["values"][self.profile.get(key, default)],
                             "source": "perfil del juego", "set_by_user": key in self.profile}
                            for key, default in DEFAULTS.items()]
        return base

    def _state(self, key):
        return {"found": True, "value": self.profile.get(key, DEFAULTS.get(key, 5)), "in_profile": key in self.profile}


def world(tmp_path, anticheat=None, hdr=False, own_profile=True):
    """El juego de las demás pruebas, con las piezas nuevas: registro de mentira completo y pantalla."""
    service, ini, library, history, _, registry = setup(tmp_path, anticheat, own_profile)
    driver = Nvidia(own_profile)
    service._nvidia = driver
    service._graphics._display = lambda: {**DISPLAY, "hdr": hdr}

    def reader():
        return dict(registry)

    def writer(name, value):
        registry.pop(name, None) if value is None else registry.__setitem__(name, value)

    service._windows_values = lambda exe, wanted: windows_prefs.set_values(exe, wanted, reader=reader, writer=writer)
    service._windows_restore_value = lambda exe, key, original: windows_prefs.restore_value(
        exe, key, original, reader=reader, writer=writer)
    return service, ini, library, history, driver, registry


def entry_of(registry):
    assert len(registry) == 1
    return next(iter(registry.values()))


# ---------------------------------------------------------------- Windows: la cadena de UserGpuPreferences

def fake_registry(initial=None):
    store = dict(initial or {})
    return store, (lambda: dict(store)), (lambda name, value: store.pop(name, None) if value is None
                                           else store.__setitem__(name, value))


def test_more_keys_are_written_in_the_same_string_keeping_the_rest_and_returning_the_previous_one():
    store, reader, writer = fake_registry({EXE: "GpuPreference=2;AppStatus=4;"})
    done = windows_prefs.set_values(EXE, {"SwapEffectUpgradeEnable": "1", "VRROptimizeEnable": "0"}, reader, writer)
    assert done["before"] == "GpuPreference=2;AppStatus=4;" and done["confirmed"] is True
    assert store[EXE] == "GpuPreference=2;AppStatus=4;SwapEffectUpgradeEnable=1;VRROptimizeEnable=0;"
    # la tarjeta preferida sigue funcionando igual, sobre la misma cadena
    again = windows_prefs.set_gpu_preference(EXE, 1, reader, writer)
    assert again["confirmed"] and store[EXE].startswith("GpuPreference=1;AppStatus=4;SwapEffectUpgradeEnable=1;")
    # devolver UNA clave a su valor no toca las demás; si no estaba, se quita
    back = windows_prefs.restore_value(EXE, "SwapEffectUpgradeEnable", None, reader, writer)
    assert back["restored"] and back["changed"] and "SwapEffectUpgradeEnable" not in store[EXE]
    assert "VRROptimizeEnable=0;" in store[EXE]
    assert windows_prefs.restore_value(EXE, "VRROptimizeEnable", "0", reader, writer)["changed"] is False
    for bad in ({"AppStatus": "1"}, {"SwapEffectUpgradeEnable": "2"}, {"GpuPreference": "7"}, {"Otra": "1"}):
        with pytest.raises(ValueError):
            windows_prefs.set_values(EXE, bad, reader, writer)
    # quitar la última clave quita la entrada, no deja una cadena vacía
    alone, reader2, writer2 = fake_registry({})
    windows_prefs.set_values(EXE, {"VRROptimizeEnable": "1"}, reader2, writer2)
    assert alone == {EXE: "VRROptimizeEnable=1;"}
    windows_prefs.set_values(EXE, {"VRROptimizeEnable": None}, reader2, writer2)
    assert alone == {}


def test_auto_hdr_keeps_the_other_bits_windows_stores_with_it():
    """Windows guarda AutoHDREnable por juego como un número con más bits (2097 en el PC de pruebas)."""
    store, reader, writer = fake_registry({EXE: "AutoHDREnable=2097;GpuPreference=2;"})
    assert windows_prefs.is_on("AutoHDREnable", "2097") is True and windows_prefs.is_on("AutoHDREnable", "2096") is False
    assert windows_prefs.is_on("AutoHDREnable", None) is None and windows_prefs.is_on("VRROptimizeEnable", "1") is True
    off = windows_prefs.set_values(EXE, {"AutoHDREnable": "0"}, reader, writer)
    assert store[EXE] == "AutoHDREnable=2096;GpuPreference=2;" and off["confirmed"]
    on = windows_prefs.set_values(EXE, {"AutoHDREnable": "1"}, reader, writer)
    assert store[EXE] == "AutoHDREnable=2097;GpuPreference=2;" and on["confirmed"]
    fresh, reader2, writer2 = fake_registry({})
    windows_prefs.set_values(EXE, {"AutoHDREnable": "1"}, reader2, writer2)
    assert fresh == {EXE: "AutoHDREnable=1;"}                                   # sin valor previo, el sencillo
    assert windows_prefs.restore_value(EXE, "AutoHDREnable", "2097", reader, writer)["restored"]   # el original, tal cual
    source = Path(windows_prefs.__file__).read_text(encoding="utf-8")
    writes = source[source.index("def _write_value"):source.index("def _entry_name")]
    assert "KEY" in writes and "GameBar" not in writes and "GraphicsDrivers" not in writes   # ni Modo de juego ni HAGS


# ---------------------------------------------------------------- controlador NVIDIA: los dos ajustes nuevos

def test_new_nvidia_settings_are_saved_and_restored_like_the_other_five(tmp_path):
    service, _, _, _, driver, _ = world(tmp_path, anticheat="Easy Anti-Cheat")      # igual con antitrampas
    report = service.analyze("steam-9")
    assert {"threaded_optimization", "shader_cache_size"} <= set(report["nvidia_writable"])
    service.set_nvidia("steam-9", "threaded_optimization", 1)
    service.set_nvidia("steam-9", "shader_cache_size", 0xFFFFFFFF)
    assert driver.profile == {"threaded_optimization": 1, "shader_cache_size": 0xFFFFFFFF}
    saved = service._changes("steam-9")["nvidia"]
    assert saved["threaded_optimization"] == {"found": True, "value": 0, "in_profile": False}     # el estado ORIGINAL
    service.set_nvidia("steam-9", "threaded_optimization", 2)                   # otro cambio no pisa el original
    assert service._changes("steam-9")["nvidia"]["threaded_optimization"]["value"] == 0
    with pytest.raises(ConfigError):
        service.set_nvidia("steam-9", "shader_cache_size", 4096)                # solo los dos valores con nombre
    service.restore_nvidia("steam-9", "shader_cache_size")
    assert driver.profile == {"threaded_optimization": 2}
    assert service.optimize_restore("steam-9")["restored"] == ["Controlador NVIDIA"]      # «Restaurar todo»
    assert driver.profile == {} and not service._changes("steam-9").get("nvidia")
    # el optimizador no los cambia por su cuenta: no hay un valor claramente mejor
    for mode in ("max_fps", "balanced", "ultra"):
        rows = service.optimize_plan("steam-9", mode)["rows"]
        assert not [r for r in rows if r["method"] == optimizer.NVIDIA and r["name"] in (
            "Optimización multihilo", "Tamaño de la caché de sombreadores")]


# ---------------------------------------------------------------- Windows por juego, desde el servicio

def test_windowed_optimizations_are_a_new_windows_row_applied_and_restored_with_everything_else(tmp_path):
    service, _, _, _, _, registry = world(tmp_path)
    plan = service.optimize_plan("steam-9", "balanced")
    row = by_name(plan)[(optimizer.WINDOWS, "Optimizaciones para juegos en ventana")]
    assert (row["current"], row["recommended"], row["status"]) == ("La decide Windows", "Sí", optimizer.PENDING)
    assert row["category"] == "Optimizaciones de ventana" and row["windows"] == {"values": {"SwapEffectUpgradeEnable": "1"}}
    names = {r["name"] for r in plan["rows"] if r["method"] == optimizer.WINDOWS}
    assert names == {"Tarjeta gráfica preferida", "Optimizaciones para juegos en ventana"}   # VRR y HDR no se deciden solos
    assert registry == {}
    applied = service.optimize_apply("steam-9", "balanced")
    assert "Windows: Optimizaciones para juegos en ventana" in applied["applied"] and applied["problems"] == []
    text = entry_of(registry)
    assert "GpuPreference=2;" in text and "SwapEffectUpgradeEnable=1;" in text
    assert service._changes("steam-9")["windows"]["before"] is None             # la cadena anterior: no había entrada
    after = by_name(service.optimize_plan("steam-9", "balanced"))[(optimizer.WINDOWS, "Optimizaciones para juegos en ventana")]
    assert (after["current"], after["status"], after["changes"]) == ("Sí", optimizer.OK, False)
    assert "Windows" in service.optimize_restore("steam-9")["restored"]
    assert registry == {}                                                       # todo vuelve: no queda entrada


def test_the_other_windows_options_can_be_set_by_hand_and_auto_hdr_only_with_an_hdr_display(tmp_path):
    service, _, _, _, _, registry = world(tmp_path, anticheat="BattlEye")       # igual con antitrampas
    registry[next(iter(["previa"]))] = "x"                                        # otra entrada, que no se toca
    registry.pop("previa")
    report = service.set_windows_setting("steam-9", "VRROptimizeEnable", "1")
    assert report["methods"]["windows"]["can_write_values"] is True and report["methods"]["windows"]["hdr_display"] is False
    assert entry_of(registry) == "VRROptimizeEnable=1;"
    with pytest.raises(ConfigError, match="HDR"):
        service.set_windows_setting("steam-9", "AutoHDREnable", "1")            # no se sabe que la pantalla tenga HDR
    for key, value in (("AppStatus", "1"), ("GpuPreference", "2"), ("VRROptimizeEnable", "2")):
        with pytest.raises(ConfigError):
            service.set_windows_setting("steam-9", key, value)
    assert entry_of(registry) == "VRROptimizeEnable=1;"
    service.restore_windows("steam-9")
    assert registry == {}
    hdr, _, _, _, _, hdr_registry = world(tmp_path / "hdr", hdr=True)
    assert hdr.set_windows_setting("steam-9", "AutoHDREnable", "1")["methods"]["windows"]["hdr_display"] is True
    assert entry_of(hdr_registry) == "AutoHDREnable=1;"


def test_windows_setting_route_asks_for_confirmation_and_the_graphics_permission(tmp_path):
    service, _, _, _, _, registry = world(tmp_path)
    module_registry = ModuleRegistry()
    module_registry.register(GameConfigModule(service))
    client = TestClient(create_app(module_registry))
    url = "/api/v1/game_config/games/steam-9/windows/setting"
    assert client.post(url, json={"key": "SwapEffectUpgradeEnable", "value": "1"}).status_code == 400
    assert registry == {}
    assert client.post(url, json={"key": "SwapEffectUpgradeEnable", "value": "5", "confirm": True}).status_code == 422
    assert client.post(url, json={"key": "AutoHDREnable", "value": "1", "confirm": True}).status_code == 409
    done = client.post(url, json={"key": "SwapEffectUpgradeEnable", "value": "1", "confirm": True})
    assert done.status_code == 200 and entry_of(registry) == "SwapEffectUpgradeEnable=1;"
    assert required_scope("POST", url) == "graphics"
    assert client.post("/api/v1/game_config/games/steam-9/windows/restore").status_code == 200 and registry == {}


def test_without_a_registry_writer_for_them_the_new_options_are_simply_not_offered(tmp_path):
    """Quien inyecta solo las dos funciones de siempre (las pruebas antiguas) no recibe filas nuevas."""
    service, *_ = setup(tmp_path)
    plan = service.optimize_plan("steam-9", "balanced")
    assert [r["name"] for r in plan["rows"] if r["method"] == optimizer.WINDOWS] == ["Tarjeta gráfica preferida"]
    with pytest.raises(ConfigError):
        service.set_windows_setting("steam-9", "SwapEffectUpgradeEnable", "1")


# ---------------------------------------------------------------- «Lo que NEXUS no toca»

def test_the_new_settings_can_be_locked_and_what_nexus_changed_goes_back(tmp_path):
    service, _, _, _, driver, registry = world(tmp_path, hdr=True)
    plan = service.optimize_plan("steam-9", "balanced")
    for name in ("Optimización multihilo", "Caché de sombreadores", "Optimizaciones de ventana", "Frecuencia variable",
                 "HDR automático"):
        assert name in plan["locks"]["lockable"] and name in locks.ORDER
    service.optimize_apply("steam-9", "balanced")
    service.set_nvidia("steam-9", "threaded_optimization", 1)
    assert "SwapEffectUpgradeEnable=1;" in entry_of(registry) and driver.profile["threaded_optimization"] == 1
    done = service.set_locks("steam-9", ["Optimizaciones de ventana", "Optimización multihilo"])
    assert "Windows: Optimizaciones para juegos en ventana" in done["restored"]
    assert "Controlador NVIDIA: Optimización multihilo" in done["restored"] and done["problems"] == []
    assert "SwapEffectUpgradeEnable" not in entry_of(registry) and "GpuPreference=2;" in entry_of(registry)
    assert "threaded_optimization" not in driver.profile
    row = by_name(service.optimize_plan("steam-9", "balanced"))[(optimizer.WINDOWS, "Optimizaciones para juegos en ventana")]
    assert row["locked"] is True and row["changes"] is False and row["note"] == "Fijado por ti: NEXUS no lo cambia."
    assert service.optimize_apply("steam-9", "balanced")["problems"] == []
    assert "SwapEffectUpgradeEnable" not in entry_of(registry)                  # fijado: no vuelve a ponerse
    with pytest.raises(ConfigError, match="fijado"):
        service.set_windows_setting("steam-9", "SwapEffectUpgradeEnable", "1")
    no_hdr, *_ = world(tmp_path / "sin-hdr")
    assert "HDR automático" not in no_hdr.optimize_plan("steam-9", "balanced")["locks"]["lockable"]


# ---------------------------------------------------------------- guía de ajustes

def test_the_guide_also_tests_driver_and_windows_settings_and_puts_each_one_back(tmp_path):
    service, ini, _, history, driver, registry = world(tmp_path)
    ini.write_text(INI2)
    before = service.guide_status("steam-9")
    assert before["names"] == ["Sombras", "Iluminación global", "Optimización multihilo",
                               "Tamaño de la caché de sombreadores", "Optimizaciones para juegos en ventana",
                               "Frecuencia de actualización variable"]            # primero el juego; el HDR no entra
    service.set_locks("steam-9", ["Sombras", "Iluminación", "Caché de sombreadores", "Frecuencia variable"])
    assert service.guide_status("steam-9")["names"] == ["Optimización multihilo", "Optimizaciones para juegos en ventana"]
    service.guide_start("steam-9")
    play(history, 60.0, 5)                                                      # referencia
    service.on_game_closed("steam-9")
    assert driver.profile == {"threaded_optimization": 1} and registry == {}    # la primera prueba, en el controlador
    assert service._changes("steam-9")["nvidia"]["threaded_optimization"]["in_profile"] is False
    play(history, 66.0, 200)
    service.on_game_closed("steam-9")
    assert driver.profile == {} and not service._changes("steam-9").get("nvidia")           # vuelve a como estaba
    assert entry_of(registry) == "SwapEffectUpgradeEnable=1;"                   # y empieza la de Windows
    play(history, 60.2, 400)
    service.on_game_closed("steam-9")
    status = service.guide_status("steam-9")
    assert status["guide"]["phase"] == guide.FINISHED and registry == {}        # nada quedó cambiado sin pedirlo
    assert not service._changes("steam-9").get("windows")
    steps = {s["id"]: s for s in status["guide"]["steps"]}
    assert steps["nvidia:threaded_optimization"]["result"]["verdict"] == "MEJORA"
    assert steps["windows:SwapEffectUpgradeEnable"]["result"]["verdict"] == "SIN_EFECTO"
    applied = service.guide_apply("steam-9", ["nvidia:threaded_optimization"])
    assert applied["applied"] == ["Optimización multihilo: Automática → Activada"] and applied["problems"] == []
    assert driver.profile == {"threaded_optimization": 1}
    service.optimize_restore("steam-9")                                         # «Restaurar todo» lo deshace
    assert driver.profile == {} and ini.read_text() == INI2


def test_an_anticheat_game_gets_a_guide_with_only_driver_and_windows_settings(tmp_path):
    service, ini, _, history, driver, registry = world(tmp_path, anticheat="Easy Anti-Cheat")
    ini.write_text(INI2)
    status = service.guide_status("steam-9")                                    # sin permisos: nada del juego
    assert status["available"] and status["route"] == guide.DRIVER
    assert status["names"][0] == "Optimización multihilo" and "Sombras" not in status["names"]
    service.guide_start("steam-9")
    play(history, 60.0, 5)
    service.on_game_closed("steam-9")
    assert driver.profile == {"threaded_optimization": 1} and ini.read_text() == INI2      # los archivos, intactos
    assert "en pausa" not in (service.guide_status("steam-9")["message"] or "")
    service.guide_stop("steam-9")
    assert driver.profile == {} and registry == {}


# ---------------------------------------------------------------- opciones de arranque de Steam (solo lectura)

LOCALCONFIG = '''"UserLocalConfigStore"
{
\t"Software"
\t{
\t\t"Valve"
\t\t{
\t\t\t"Steam"
\t\t\t{
\t\t\t\t"Apps"
\t\t\t\t{
\t\t\t\t\t"730"
\t\t\t\t\t{
\t\t\t\t\t\t"LastPlayed"\t\t"1700000000"
\t\t\t\t\t\t"LaunchOptions"\t\t"-dx11 -novid +fps_max 240 -ini:C:\\\\cfg\\\\mio.ini"
\t\t\t\t\t}
\t\t\t\t\t"440"
\t\t\t\t\t{
\t\t\t\t\t\t"LaunchOptions"\t\t"-novid"
\t\t\t\t\t}
\t\t\t\t\t"570"
\t\t\t\t\t{
\t\t\t\t\t\t"LastPlayed"\t\t"1"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
'''


def steam_with_options(tmp_path):
    steam = tmp_path / "Steam"
    config = steam / "userdata" / "123456" / "config"
    config.mkdir(parents=True)
    (config / "localconfig.vdf").write_text(LOCALCONFIG, encoding="utf-8")
    return steam, config / "localconfig.vdf"


def test_steam_launch_options_are_read_and_the_ones_that_change_performance_are_explained(tmp_path):
    steam, path = steam_with_options(tmp_path)
    before = path.read_bytes()
    found = steam_launch.read(steam, "730")                                     # la clave «Apps», con mayúscula
    assert found["available"] and found["value"] == "-dx11 -novid +fps_max 240 -ini:C:\\cfg\\mio.ini"
    assert found["notes"] == ["-dx11: fuerza DirectX 11", "-ini: carga otro archivo de ajustes del motor",
                              "+fps_max: pone un límite de FPS o de frecuencia"]
    assert steam_launch.read(steam, "440") == {"available": True, "value": "-novid", "notes": []}
    assert steam_launch.read(steam, "570") == {"available": True, "value": "", "notes": []}
    for nothing in (steam_launch.read(None, "730"), steam_launch.read(steam, "epic-x"), steam_launch.read(tmp_path / "no", "730")):
        assert nothing == {"available": False, "value": "", "notes": []}
    assert steam_launch.notes("-dx12 -high") == ["-dx12: fuerza DirectX 12", "-high: cambia cómo usa el procesador o la memoria"]
    assert path.read_bytes() == before                                          # nunca se escribe
    source = Path(steam_launch.__file__).read_text(encoding="utf-8")
    assert "write_text" not in source and "write_bytes" not in source and 'open(' not in source


def test_launch_options_show_up_in_the_analysis_and_as_a_note_but_never_in_the_audit_log(tmp_path):
    service, _, library, _, _, _ = world(tmp_path)
    steam, _ = steam_with_options(tmp_path)
    service._locations._steam = steam
    library.game.launcher, library.game.app_id = "steam", "730"
    report = service.analyze("steam-9")
    assert report["launch_options"]["value"].startswith("-dx11") and len(report["launch_options"]["notes"]) == 3
    plan = service.optimize_plan("steam-9", "balanced")
    note = next(n for n in plan["notes"] if "opciones de arranque" in n)
    assert "-dx11: fuerza DirectX 11" in note and note.endswith("NEXUS no las toca.")
    service.optimize_apply("steam-9", "balanced")
    audit = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert "mio.ini" not in audit and "-dx11" not in audit                      # pueden llevar datos de la persona
    library.game.launcher = "epic"                                              # solo se miran en juegos de Steam
    assert service.analyze("steam-9")["launch_options"] == {"available": False, "value": "", "notes": []}
