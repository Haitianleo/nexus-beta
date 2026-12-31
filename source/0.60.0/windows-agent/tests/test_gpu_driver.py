"""Método «controlador de la gráfica», común a NVIDIA, AMD e Intel (0.40): contrato y fabricantes.

Con controladores de mentira (tests/gpu_fakes.py): en el equipo de pruebas no hay Radeon dedicada ni
Intel Arc, y ninguna prueba toca el PC real."""

import ctypes
import inspect
import subprocess
from pathlib import Path

import pytest

from gpu_fakes import ARC, INTEL_IGPU, INVALID, RADEON, RADEON_IGPU, RTX, FakeAdlx, FakeControlLib
from nexus_agent.modules.game_config import gpu_driver, nvidia
from nexus_agent.modules.game_config.gpu_driver import amd, intel
from nexus_agent.modules.game_config.gpu_driver import nvidia as nvidia_driver
from nexus_agent.modules.game_config.gpu_driver.base import DriverError

EXE = ["MyGame-Win64-Shipping.exe"]


# ---------------------------------------------------------------- contrato y elección de la gráfica


def test_the_game_plays_on_the_dedicated_card_with_the_most_memory():
    assert gpu_driver.choose([RTX, RADEON_IGPU])["vendor"] == "NVIDIA"          # el PC de Leo: nunca la integrada
    assert gpu_driver.choose([INTEL_IGPU, RTX])["vendor"] == "NVIDIA"           # portátil Intel + NVIDIA
    assert gpu_driver.choose([RADEON_IGPU, RADEON])["gpu"] == "AMD Radeon RX 7800 XT"
    assert gpu_driver.choose([RADEON_IGPU, ARC])["vendor"] == "Intel"
    assert gpu_driver.choose([INTEL_IGPU])["vendor"] == "Intel"
    assert gpu_driver.choose([RTX], "2")["chosen_by"] == "windows_high_performance"
    assert gpu_driver.choose([RTX], "0")["chosen_by"] == "most_vram"
    nothing = gpu_driver.choose([])
    assert nothing["vendor"] is None and nothing["reason"] == gpu_driver.NO_CARD
    odd = {"name": "Otra", "vendor_id": 0x5143, "dedicated_bytes": 2**34}       # un fabricante que NEXUS no cambia
    assert gpu_driver.choose([odd, RADEON_IGPU])["vendor"] == "AMD" and gpu_driver.choose([odd])["vendor"] is None
    assert gpu_driver.has_vendor([RTX, RADEON_IGPU], "AMD") and not gpu_driver.has_vendor([RTX], "AMD")
    assert gpu_driver.method_name("AMD") == "Controlador AMD" and gpu_driver.method_name(None) == "Controlador de la gráfica"


def test_nvidia_is_the_same_class_through_the_old_module_and_follows_the_contract():
    assert nvidia.NvidiaProfiles is nvidia_driver.NvidiaProfiles and nvidia.SETTINGS is nvidia_driver.SETTINGS
    assert nvidia.NvidiaProfiles.vendor == "NVIDIA" and nvidia.NvidiaProfiles.scope == gpu_driver.GAME
    assert issubclass(nvidia.NvidiaError, DriverError) and nvidia._IDS is nvidia_driver._IDS
    assert amd.AmdDriver.vendor == "AMD" and amd.AmdDriver.scope == gpu_driver.SESSION
    assert intel.IntelDriver.vendor == "Intel" and intel.IntelDriver.scope == gpu_driver.GAME
    for driver in (amd.AmdDriver, intel.IntelDriver):
        for method in ("info", "read", "allowed", "snapshot", "write", "restore", "begin", "end", "describe", "conflict"):
            assert callable(getattr(driver, method))
        assert all({"label", "category"} <= set(spec) for spec in driver.settings.values())


# ---------------------------------------------------------------- Intel (IGCL)


def test_intel_structures_and_values_come_from_the_pinned_header():
    """Tamaños que da MSVC en 64 bits para las estructuras de igcl_api.h, y valores copiados de él."""
    sizes = {"_InitArgs": 36, "_DeviceProperties": 320, "_Property": 8, "_FeatureGetSet": 56, "_EnduranceGaming": 8,
             "_PropertyInfo": 24, "_FeatureDetails": 72, "_FeatureCaps": 24}
    for name, size in sizes.items():
        assert ctypes.sizeof(getattr(intel, name)) == size, name
    assert intel._FeatureGetSet.ApplicationName.offset == 16 and intel._FeatureGetSet.pCustomValue.offset == 48
    assert intel.CTL_IMPL_VERSION == 0x00010001
    assert (intel.FEATURE_ENDURANCE_GAMING, intel.FEATURE_FRAME_LIMIT, intel.FEATURE_ANISOTROPIC,
            intel.FEATURE_GAMING_FLIP_MODES, intel.FEATURE_GLOBAL_OR_PER_APP, intel.FEATURE_LOW_LATENCY) == (1, 2, 3, 9, 15, 16)
    assert (intel.APP_MODE_NONE, intel.APP_MODE_PER_APP, intel.APP_MODE_GLOBAL) == (0, 1, 2)
    assert (intel.VALUE_INT32, intel.VALUE_ENUM, intel.VALUE_CUSTOM) == (2, 4, 5)
    source = Path(inspect.getsourcefile(intel)).read_text(encoding="utf-8")
    assert "1db55c364b15649427a71a05d950ab9c1eaf9a07" in source               # el commit del header, citado
    assert set(intel.SETTINGS) == {"frame_limit", "low_latency", "sync_mode", "endurance_gaming", "anisotropic"}
    assert 64 not in intel.SETTINGS["sync_mode"]["values"]                     # «sin filtrar por aplicación» no se ofrece


def test_intel_reads_one_game_and_never_asks_for_the_global_settings():
    lib = FakeControlLib(cards=(("Intel(R) UHD Graphics 770", True), ("Intel(R) Arc(TM) A770 Graphics", False)))
    driver = intel.IntelDriver(lib)
    info = driver.info()
    assert info["available"] and info["version"] == "1.1" and info["gpu"] == "Intel(R) Arc(TM) A770 Graphics"
    assert info["integrated"] is False                                         # la dedicada, si hay
    data = driver.read([r"C:\Juegos\MyGame\Binaries\Win64\MyGame-Win64-Shipping.exe"])
    assert data["available"] and data["application"] == "MyGame-Win64-Shipping.exe"      # solo el nombre, sin ruta
    assert data["has_own_profile"] is False and data["app_mode"] == intel.APP_MODE_GLOBAL
    rows = {row["key"]: row for row in data["settings"]}
    assert set(rows) == set(intel.SETTINGS) and all(row["supported"] and row["writable"] for row in rows.values())
    assert rows["frame_limit"]["value"] == 0 and rows["frame_limit"]["text"] == "Sin límite"
    assert rows["frame_limit"]["range"] == {"min": 30, "max": 400, "off": 0, "unit": "FPS"}   # el rango, del controlador
    assert rows["low_latency"]["text"] == "Desactivado" and rows["sync_mode"]["text"] == "La decide el juego"
    assert rows["endurance_gaming"]["text"] == "Automático"
    assert rows["endurance_gaming"]["options"] == [[0, "Desactivado"], [2, "Automático"]]    # «Activado» no se pone
    assert {"key", "label", "category", "value", "text", "source", "set_by_user"} <= set(rows["anisotropic"])
    assert lib.global_sets == [] and all(app == b"MyGame-Win64-Shipping.exe" for app, _, _ in lib.calls)
    assert not any(write for _, _, write in lib.calls)                          # leer no escribe nada


def test_intel_write_turns_on_per_app_settings_verifies_and_restores_exactly():
    lib = FakeControlLib()
    driver = intel.IntelDriver(lib)
    state = driver.begin(EXE)                                                   # solo lee: cómo estaba el juego
    assert state == {"application": EXE[0], "app_mode": intel.APP_MODE_GLOBAL} and lib.mode() == intel.APP_MODE_GLOBAL
    before = driver.snapshot(EXE, "low_latency")
    assert before == {"found": True, "value": 0}
    result = driver.write(EXE, "low_latency", 2)
    assert result["confirmed"] and result["before"] == before and result["after"]["value"] == 2
    assert lib.mode() == intel.APP_MODE_PER_APP                                 # sin esto el ajuste propio no vale
    assert lib.own() == {intel.FEATURE_LOW_LATENCY: 2} and lib.globals[intel.FEATURE_LOW_LATENCY] == 0
    assert driver.read(EXE)["has_own_profile"] is True

    restored = driver.restore(EXE, "low_latency", before)
    assert restored["restored"] and restored["after"]["value"] == 0
    assert driver.end(EXE, state) == [] and lib.mode() == intel.APP_MODE_GLOBAL  # vuelve a los ajustes generales
    assert lib.global_sets == []

    # Un juego que ya usaba ajustes propios se queda usándolos
    lib.apps[b"Otro.exe"] = {"mode": intel.APP_MODE_PER_APP, "own": {intel.FEATURE_ANISOTROPIC: 4}}
    own = driver.begin(["Otro.exe"])
    was = driver.snapshot(["Otro.exe"], "anisotropic")
    assert driver.write(["Otro.exe"], "anisotropic", 16)["confirmed"]
    assert driver.restore(["Otro.exe"], "anisotropic", was)["restored"] and driver.end(["Otro.exe"], own) == []
    assert lib.mode("Otro.exe") == intel.APP_MODE_PER_APP and lib.own("Otro.exe") == {intel.FEATURE_ANISOTROPIC: 4}


def test_intel_frame_limit_and_endurance_gaming_keep_what_they_had():
    lib = FakeControlLib()
    lib.globals[intel.FEATURE_FRAME_LIMIT] = {"enabled": False, "raw": 144}     # apagado, con su número guardado
    driver = intel.IntelDriver(lib)
    driver.read(EXE)
    assert driver.allowed("frame_limit", 0) and driver.allowed("frame_limit", 60)
    assert not driver.allowed("frame_limit", 10) and not driver.allowed("frame_limit", 999)   # fuera del rango del controlador
    assert not driver.allowed("frame_limit", True) and not driver.allowed("frame_limit", "60")
    before = driver.snapshot(EXE, "frame_limit")
    assert before == {"found": True, "value": 0, "enabled": False, "raw": 144}
    assert driver.write(EXE, "frame_limit", 60)["confirmed"]
    assert lib.own()[intel.FEATURE_FRAME_LIMIT] == {"enabled": True, "raw": 60}
    assert driver.write(EXE, "frame_limit", 0)["confirmed"]
    assert lib.own()[intel.FEATURE_FRAME_LIMIT] == {"enabled": False, "raw": 60}      # al apagarlo no se inventa otro número
    assert driver.restore(EXE, "frame_limit", before)["restored"]
    assert lib.own()[intel.FEATURE_FRAME_LIMIT] == {"enabled": False, "raw": 144}

    # Endurance Gaming: solo apagado o automático, y el modo que tenía se conserva
    assert driver.allowed("endurance_gaming", 0) and driver.allowed("endurance_gaming", 2)
    assert not driver.allowed("endurance_gaming", 1) and not driver.allowed("low_latency", 7)
    assert not driver.allowed("dlss", 1)
    saved = driver.snapshot(EXE, "endurance_gaming")
    assert saved == {"found": True, "value": 2, "mode": 1}
    assert driver.write(EXE, "endurance_gaming", 0)["confirmed"]
    assert lib.own()[intel.FEATURE_ENDURANCE_GAMING] == {"control": 0, "mode": 1}
    assert driver.restore(EXE, "endurance_gaming", saved)["restored"]
    with pytest.raises(DriverError):
        driver.write(EXE, "endurance_gaming", 1)
    assert lib.global_sets == []


def test_intel_says_why_it_is_not_available_instead_of_failing():
    assert intel.IntelDriver(FakeControlLib(init=0x40000020)).read(EXE) == {
        "available": False, "reason": "IGCL no se inició: plataforma no admitida, código 0x40000020"}
    assert intel.IntelDriver(FakeControlLib(cards=())).info()["error"] == "IGCL no encontró ninguna gráfica Intel"
    driver = intel.IntelDriver(FakeControlLib())
    assert driver.read([])["reason"] == "No se identificó el ejecutable del juego"
    assert driver.read(["juego-ñ.exe"])["available"] is False and driver.read(["x" * 200 + ".exe"])["available"] is False
    with pytest.raises(DriverError):
        driver.write([], "low_latency", 1)                                      # sin nombre serían los ajustes generales

    lib = FakeControlLib()
    lib.unsupported = {intel.FEATURE_LOW_LATENCY}
    lib.global_only = {intel.FEATURE_ANISOTROPIC}
    rows = {row["key"]: row for row in intel.IntelDriver(lib).read(EXE)["settings"]}
    assert rows["low_latency"]["supported"] is False and rows["low_latency"]["text"] == "No lo admite esta gráfica"
    assert rows["anisotropic"]["supported"] and rows["anisotropic"]["writable"] is False   # solo general: no se cambia
    with pytest.raises(DriverError):
        intel.IntelDriver(lib).snapshot(EXE, "low_latency")


def test_a_failure_inside_the_intel_library_never_takes_the_agent_down():
    lib = FakeControlLib()
    driver = intel.IntelDriver(lib)
    assert driver.read(EXE)["available"]
    lib.crash = True
    broken = driver.read(EXE)
    assert broken["available"] is False and "IGCL falló" in broken["reason"]
    for call in (lambda: driver.write(EXE, "low_latency", 1), lambda: driver.snapshot(EXE, "low_latency"),
                 lambda: driver.restore(EXE, "low_latency", {"found": True, "value": 0}), lambda: driver.begin(EXE)):
        with pytest.raises(DriverError):
            call()
    assert driver.end(EXE, {"app_mode": intel.APP_MODE_GLOBAL}) != []           # lo dice, no revienta
    assert lib.closed >= 1                                                      # se cerró para volver a empezar
    lib.crash = False
    assert driver.read(EXE)["available"]                                        # y se recupera sola


def test_intel_reports_a_change_the_driver_refused_or_ignored():
    lib = FakeControlLib()
    driver = intel.IntelDriver(lib)
    lib.reject = {intel.FEATURE_LOW_LATENCY}
    with pytest.raises(DriverError, match="rechazó el cambio"):
        driver.write(EXE, "low_latency", 1)
    lib.reject, lib.silent = set(), {intel.FEATURE_GAMING_FLIP_MODES}
    ignored = driver.write(EXE, "sync_mode", 2)
    assert ignored["confirmed"] is False and ignored["after"]["value"] == 1     # releído: no quedó guardado
    assert intel.result_text(INVALID) == "valor no válido, código 0x4000000B"


# ---------------------------------------------------------------- AMD (ADLX, con la pieza aparte)


def amd_driver(fake=None, cards=(RADEON,)):
    fake = fake or FakeAdlx()
    return amd.AmdDriver(runner=fake, adapters=lambda: list(cards)), fake


def test_nexus_amd_is_only_run_when_windows_sees_an_amd_card(tmp_path, monkeypatch):
    fake = FakeAdlx()
    driver = amd.AmdDriver(runner=fake, adapters=lambda: [RTX, INTEL_IGPU])
    assert driver.has_card() is False
    assert driver.info()["available"] is False and driver.info()["error"] == amd.NO_AMD_CARD
    assert driver.read([]) == {"available": False, "reason": amd.NO_AMD_CARD}
    for call in (lambda: driver.snapshot([], "anti_lag"), lambda: driver.write([], "anti_lag", 1),
                 lambda: driver.restore([], "anti_lag", {"found": True, "value": 0, "raw": {"anti_lag": 0}}),
                 lambda: driver.begin([])):
        with pytest.raises(DriverError):
            call()
    assert driver.end([], {"snapshot": {"anti_lag": {"found": True, "value": 0, "raw": {"anti_lag": 0}}}}) != []
    assert fake.runs == []                                                      # la pieza no se ejecutó ni una vez

    # Con la pieza instalada de verdad tampoco se arranca sin gráfica AMD
    (tmp_path / "nexus-amd.exe").write_bytes(b"MZ")
    monkeypatch.setenv("NEXUS_AMD_DIR", str(tmp_path))
    launched = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: launched.append(args) or pytest.fail("se ejecutó"))
    real = amd.AmdDriver(adapters=lambda: [RTX])
    assert amd.find_exe() == tmp_path / "nexus-amd.exe"
    assert real.info()["available"] is False and real.read([])["reason"] == amd.NO_AMD_CARD and launched == []

    # Con una gráfica AMD (aunque sea la integrada) sí, y sin la pieza lo dice
    monkeypatch.delenv("NEXUS_AMD_DIR")
    alone = amd.AmdDriver(adapters=lambda: [RTX, RADEON_IGPU])
    assert alone.has_card() and alone.read([]) == {"available": False, "reason": amd.MISSING} and launched == []
    assert amd_driver(cards=(RADEON_IGPU,))[0].read([])["available"] is True


def test_amd_reads_every_setting_and_says_what_the_card_supports():
    driver, fake = amd_driver()
    info = driver.info()
    assert info["available"] and info["version"] == "2.0.0.125" and info["gpu"] == "AMD Radeon RX 7800 XT"
    fake.state.update(frame_limit=1, frame_limit_fps=141, anisotropic=1, anisotropic_level=8, tessellation_mode=2,
                      tessellation_level=16, vsync=3)
    data = driver.read([])
    rows = {row["key"]: row for row in data["settings"]}
    assert data["available"] and data["has_own_profile"] is False and set(rows) == set(amd.SETTINGS)
    assert rows["frame_limit"]["value"] == 141 and rows["frame_limit"]["text"] == "141 FPS"
    assert rows["frame_limit"]["range"] == {"min": 15, "max": 500, "unit": "FPS", "off": 0}
    assert rows["anisotropic"]["text"] == "8x" and rows["tessellation"]["value"] == 1016 and rows["tessellation"]["text"] == "16x"
    assert rows["vsync"]["text"] == "Siempre activada" and rows["chill_min_fps"]["text"] == "70 FPS"
    assert rows["anti_lag"]["options"] == [[0, "Desactivado"], [1, "Activado"]] and rows["anti_lag"]["source"] == "toda la gráfica"
    assert rows["afmf"]["supported"] is False and rows["afmf"]["writable"] is False
    assert all(row["set_by_user"] is False for row in rows.values())
    assert driver.allowed("frame_limit", 0) and driver.allowed("frame_limit", 120) and not driver.allowed("frame_limit", 5)
    assert driver.allowed("chill_min_fps", 60) and not driver.allowed("chill_min_fps", 0)
    assert driver.allowed("tessellation", 1064) and not driver.allowed("tessellation", 1003) and not driver.allowed("vsync", 4)
    assert not driver.allowed("anti_lag", 2) and not driver.allowed("anti_lag", True) and not driver.allowed("dlss", 1)
    # una lectura vale unos segundos: el análisis de un juego no arranca la pieza cada vez
    runs = len(fake.runs)
    driver.read([])
    driver.read([])
    assert len(fake.runs) == runs and fake.sets == []


def test_amd_write_is_verified_in_a_new_process_and_restore_puts_back_even_hidden_numbers():
    driver, fake = amd_driver()
    before = driver.snapshot([], "frame_limit")
    assert before == {"found": True, "value": 0, "raw": {"frame_limit": 0, "frame_limit_fps": 60}}
    result = driver.write([], "frame_limit", 120)
    assert result["confirmed"] and result["before"] == before and result["after"]["value"] == 120
    assert fake.sets == [("frame_limit", 1), ("frame_limit_fps", 120)]
    assert [request["op"] for request in fake.runs[-1]] == ["read"]             # releído en otra ejecución
    assert driver.restore([], "frame_limit", before)["restored"]
    assert fake.state["frame_limit"] == 0 and fake.state["frame_limit_fps"] == 60    # también el número que tenía

    was = driver.snapshot([], "tessellation")
    assert driver.write([], "tessellation", 1008)["confirmed"] and fake.state["tessellation_mode"] == 2
    assert driver.restore([], "tessellation", was)["restored"]
    assert (fake.state["tessellation_mode"], fake.state["tessellation_level"]) == (0, 64)
    aniso = driver.snapshot([], "anisotropic")
    assert driver.write([], "anisotropic", 16)["confirmed"] and driver.write([], "anisotropic", 0)["confirmed"]
    assert driver.restore([], "anisotropic", aniso)["restored"]
    assert (fake.state["anisotropic"], fake.state["anisotropic_level"]) == (0, 2)
    assert driver.write([], "chill_max_fps", 200)["confirmed"] and fake.state["chill_max_fps"] == 200


def test_amd_begin_and_end_also_put_back_what_the_driver_switched_off_by_itself():
    driver, fake = amd_driver()
    fake.state["chill"] = 1                                                     # la persona usa Radeon Chill
    state = driver.begin([])
    assert state["snapshot"]["chill"]["value"] == 1 and "afmf" not in state["snapshot"]
    before = driver.snapshot([], "anti_lag")
    assert driver.write([], "anti_lag", 1)["confirmed"]
    assert fake.state["chill"] == 0                                             # ADLX lo apaga solo: no pueden ir juntos
    assert driver.restore([], "anti_lag", before)["restored"] and fake.state["chill"] == 0
    assert driver.end([], state) == []                                          # y vuelve con lo demás
    assert fake.state["chill"] == 1 and fake.state["anti_lag"] == 0
    assert driver.end([], None) == [] and driver.end([], {}) == []

    assert "Chill" in amd.AmdDriver.conflict({"chill": 1, "anti_lag": 1}) and amd.AmdDriver.conflict({"chill": 1, "boost": 1})
    assert amd.AmdDriver.conflict({"enhanced_sync": 1, "vsync": 3}) and not amd.AmdDriver.conflict({"enhanced_sync": 1, "vsync": 1})
    assert amd.AmdDriver.conflict({"anti_lag": 1, "boost": 1, "chill": 0}) == ""


def test_amd_reports_what_the_driver_refused_ignored_or_could_not_do():
    driver, fake = amd_driver()
    fake.reject = {"boost"}
    with pytest.raises(DriverError, match="rechazó el cambio"):
        driver.write([], "boost", 1)
    fake.reject, fake.silent = set(), {"anti_lag"}
    assert driver.write([], "anti_lag", 1)["confirmed"] is False               # dijo que sí y no cambió nada
    with pytest.raises(DriverError):
        driver.write([], "afmf", 1)                                             # esta gráfica no lo admite
    with pytest.raises(DriverError):
        driver.write([], "anti_lag", 5)
    fake.dead = True                                                            # la pieza deja de responder
    driver.forget()
    assert driver.read([])["available"] is False and "dejó de responder" in driver.read([])["reason"]
    with pytest.raises(DriverError):
        driver.snapshot([], "boost")

    gone, _ = amd_driver(FakeAdlx(available=False, reason="adlx_init"))
    assert gone.read([]) == {"available": False, "reason": "AMD: ADLX no se pudo iniciar"}
    assert gone.info()["available"] is False and gone.info()["version"] is None


def test_the_real_tool_is_called_once_per_batch_without_a_window_and_never_trusted_blindly(tmp_path, monkeypatch):
    (tmp_path / "nexus-amd.exe").write_bytes(b"MZ")
    monkeypatch.setenv("NEXUS_AMD_DIR", str(tmp_path))
    seen = {}

    class Done:
        returncode = 0
        stdout = b'{"ok":true,"op":"info","available":false,"reason":"no_library","code":0}\r\n'

    def run(command, **kwargs):
        seen.update(command=command, **kwargs)
        return Done()

    monkeypatch.setattr(subprocess, "run", run)
    driver = amd.AmdDriver(adapters=lambda: [RADEON])
    info = driver.info()
    assert info["available"] is False and info["error"] == "AMD: no hay controlador de AMD con ADLX en este equipo"
    assert seen["command"] == [str(tmp_path / "nexus-amd.exe")] and seen["input"] == b'{"op":"info"}\n'
    assert seen["timeout"] == amd.TIMEOUT and seen["capture_output"] is True and "shell" not in seen
    Done.stdout = b"no es JSON\n"
    assert driver.info()["error"] == "nexus-amd.exe contestó algo que no se entiende"
    Done.stdout = b""
    assert "dejó de responder" in driver.info()["error"]

    def slow(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", slow)
    assert driver.info()["error"] == "El controlador de AMD no respondió a tiempo"
