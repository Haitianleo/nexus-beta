"""Las pruebas se ejecutan en español, el idioma en el que está escrito NEXUS, sea cual sea
el idioma de Windows del equipo que las lanza. Las pruebas de idioma piden el suyo."""

import pytest


@pytest.fixture(autouse=True)
def spanish_by_default(monkeypatch):
    monkeypatch.setenv("NEXUS_LANG", "es")


@pytest.fixture(autouse=True)
def detector_log_closed():
    """Cada prueba deja cerrado el registro del detector: nada de una prueba va a otra carpeta."""
    yield
    from nexus_agent.modules.game_config import detector
    detector.close_log()


class NoRegistry:
    """Ninguna prueba toca el registro real de Windows: quien lo necesite pone uno de mentira."""

    def values(self, path):
        raise AssertionError("una prueba ha intentado leer el registro real")

    def set(self, path, name, value, kind):
        raise AssertionError("una prueba ha intentado escribir en el registro real")


@pytest.fixture(autouse=True)
def registry_never_real(monkeypatch):
    from nexus_agent.modules.game_config import registry_store
    monkeypatch.setattr(registry_store, "BACKEND", NoRegistry())


def pytest_configure(config):
    config.addinivalue_line("markers", "real_risk: la prueba usa los avisos de riesgo tal cual (sin permiso dado)")


@pytest.fixture(autouse=True)
def risk_already_accepted(request, monkeypatch):
    """Las pruebas anteriores a la 0.41 comprueban otras cosas (medir, restaurar, la guía…) a través de Engine.ini:
    para ellas la persona ya aceptó los avisos de riesgo. Las de los avisos llevan @pytest.mark.real_risk."""
    if request.node.get_closest_marker("real_risk"):
        return
    from nexus_agent.modules.game_config import risk
    monkeypatch.setattr(risk, "may_apply", lambda consents, a: a["level"] != risk.RESTRICTED)


def simulated_pc(gpu="NVIDIA GeForce RTX 3060", vram_gb=12, vendor="NVIDIA", dedicated=True, ram_gb=16,
                 cores=6, threads=12, disk=("NVMe", "SSD"), chassis=3, battery=None, temp_gpu=60,
                 slowdown=False, screen=(1920, 1080, 144), plan="Equilibrado", cpu_temp=60):
    """Lecturas de un PC SIMULADO para las pruebas (no es ningún equipo real)."""
    gib = 1024 ** 3
    bus, media = disk
    static = {"mem": [{"SMBIOSMemoryType": 34, "Speed": 5600, "ConfiguredClockSpeed": 5600, "Capacity": ram_gb * gib}],
              "disks": [{"DeviceId": "0", "FriendlyName": "Disco simulado", "MediaType": media, "BusType": bus}],
              "parts": [{"DriveLetter": "C", "DiskNumber": 0}], "chassis": [chassis],
              "cpu": [{"Name": "CPU simulada", "Manufacturer": "AuthenticAMD", "NumberOfCores": cores,
                       "NumberOfLogicalProcessors": threads, "MaxClockSpeed": 4000}],
              "gpu": [{"Name": gpu, "DriverVersion": "1.0"}], "os": {"Caption": "Windows simulado", "Version": "10"}}
    live = {"cpu": {"name": "CPU simulada", "physical_cores": cores, "logical_cores": threads, "per_core_percent": [10],
                    "frequency_mhz": 4000, "temperature_c": cpu_temp},
            "gpus": {"driver_version": "1.0", "gpus": [{"name": gpu, "vendor": vendor, "vram_total_bytes": vram_gb * gib,
                                                        "vram_used_bytes": gib, "usage_percent": 5,
                                                        "temperature_c": temp_gpu, "thermal_slowdown": slowdown,
                                                        "source": "nvml" if vendor == "NVIDIA" else "windows"}]},
            "adapters": [{"name": gpu, "vendor_id": 0x10DE, "dedicated_bytes": (vram_gb * gib) if dedicated else 128 << 20}],
            "sensors": {"available": True, "note": ""},
            "memory": {"total": ram_gb * gib, "available": ram_gb * gib // 2, "percent": 50, "swap_used": 0, "swap_total": 0},
            "cpu_freq": {"current": 4000, "max": 4000}, "battery": battery,
            "disks": [{"mountpoint": "C:\\", "total": 1000 * gib, "free": 500 * gib}],
            "commit": {"committed": ram_gb * gib // 2, "limit": ram_gb * gib}, "power_plan": plan,
            "displays": [{"name": "Pantalla simulada", "primary": True,
                          "current": {"width": screen[0], "height": screen[1], "refresh_hz": screen[2]},
                          "exact_refresh_hz": float(screen[2])}]}
    return static, live


@pytest.fixture(autouse=True)
def simulated_hardware(monkeypatch):
    """Ninguna prueba pregunta a Windows por el hardware: usan un PC simulado (las de hardware ponen el suyo)."""
    from nexus_agent.modules.pc_control import hardware
    static, live = simulated_pc()
    monkeypatch.setattr(hardware, "READERS", {"static": lambda: static, "live": lambda: live})
    monkeypatch.setattr(hardware, "_static", (0.0, {}))
