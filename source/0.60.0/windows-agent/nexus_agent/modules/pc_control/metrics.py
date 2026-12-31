"""Métricas reales del equipo: psutil (CPU, RAM, discos, procesos) y NVML (GPU).

Regla: lo que el sistema no expone se devuelve como None, nunca estimado.
"""

from __future__ import annotations

import sys
import threading
import time

import psutil

from . import gpu_windows, sensors

# ---------------------------------------------------------------- CPU / RAM


def _cpu_name() -> str | None:
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        ) as key:
            return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    except OSError:
        return None


def cpu(sample_seconds: float = 0.25) -> dict:
    per_core = psutil.cpu_percent(interval=sample_seconds, percpu=True)
    freq = psutil.cpu_freq()
    advanced = sensors.read()
    return {
        "name": _cpu_name(),
        "physical_cores": psutil.cpu_count(logical=False),
        "logical_cores": psutil.cpu_count(logical=True),
        "usage_percent": round(sum(per_core) / len(per_core), 1) if per_core else None,
        "per_core_percent": per_core,
        "frequency_mhz": round(freq.current) if freq else None,
        "temperature_c": advanced["cpu"]["temperature_c"],
        "temperature_note": advanced["note"],
        "power_watts": advanced["cpu"]["package_power_watts"],
    }


def memory() -> dict:
    vm = psutil.virtual_memory()
    return {
        "total_bytes": vm.total,
        "used_bytes": vm.total - vm.available,
        "available_bytes": vm.available,
        "usage_percent": vm.percent,
    }


# ---------------------------------------------------------------- Discos


def storage() -> list[dict]:
    disks = []
    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:  # unidad sin medio (lector vacío, etc.)
            continue
        disks.append(
            {
                "device": part.device,
                "mountpoint": part.mountpoint,
                "filesystem": part.fstype,
                "total_bytes": usage.total,
                "used_bytes": usage.used,
                "free_bytes": usage.free,
                "usage_percent": usage.percent,
            }
        )
    return disks


# ---------------------------------------------------------------- GPU (NVML)

_nvml_lock = threading.Lock()
_nvml_ready = False


def _nvml():
    """Inicializa NVML una sola vez. Lanza la excepción de NVML si no está disponible."""
    global _nvml_ready
    import pynvml

    with _nvml_lock:
        if not _nvml_ready:
            pynvml.nvmlInit()
            _nvml_ready = True
    return pynvml


def _optional(fn, *args):
    """Lectura NVML que algunas GPU/controladores no soportan -> None."""
    import pynvml

    try:
        return fn(*args)
    except pynvml.NVMLError:
        return None


def _text(value) -> str:
    return value.decode() if isinstance(value, bytes) else value


# NVML: motivos por los que la tarjeta baja sus relojes. 0x20 = SW thermal, 0x40 = HW thermal slowdown.
THERMAL_REASONS = 0x20 | 0x40


def _thermal_slowdown(nv, handle) -> bool | None:
    reader = getattr(nv, "nvmlDeviceGetCurrentClocksEventReasons", None) or \
        getattr(nv, "nvmlDeviceGetCurrentClocksThrottleReasons", None)
    if reader is None:
        return None
    reasons = _optional(reader, handle)
    return None if reasons is None else bool(int(reasons) & THERMAL_REASONS)


def gpus() -> dict:
    """Tarjetas gráficas: las NVIDIA por NVML (primero) y el resto por Windows.

    NVML da todo (uso, memoria, temperatura, ventilador, consumo). Para AMD e
    Intel se usa lo que ofrece Windows (`gpu_windows`): nombre, uso y memoria;
    y, si NEXUS Service está en marcha, su temperatura, ventilador y consumo
    (`source: "windows+lhm"`). Lo que no se sabe queda en None. Cada tarjeta
    indica su `source`.
    """
    result = []
    report: dict = {}
    nvml_detail = None
    try:
        nv = _nvml()
        count = nv.nvmlDeviceGetCount()
    except Exception as exc:  # sin controlador NVIDIA, sin DLL, etc.
        nv, count = None, 0
        nvml_detail = f"NVML no disponible: {exc}"

    for index in range(count):
        h = nv.nvmlDeviceGetHandleByIndex(index)
        # v2 separa la memoria reservada por el controlador; la v1 la suma a
        # "used" y no coincide con nvidia-smi.
        mem = _optional(nv.nvmlDeviceGetMemoryInfo, h, nv.nvmlMemory_v2)
        if mem is None:
            mem = nv.nvmlDeviceGetMemoryInfo(h)
        util = _optional(nv.nvmlDeviceGetUtilizationRates, h)
        power_mw = _optional(nv.nvmlDeviceGetPowerUsage, h)
        limit_mw = _optional(nv.nvmlDeviceGetEnforcedPowerLimit, h)
        result.append(
            {
                "index": index,
                "name": _text(nv.nvmlDeviceGetName(h)),
                "usage_percent": util.gpu if util else None,
                "vram_total_bytes": mem.total,
                "vram_used_bytes": mem.used,
                "vram_usage_percent": round(mem.used / mem.total * 100, 1) if mem.total else None,
                "temperature_c": _optional(
                    nv.nvmlDeviceGetTemperature, h, nv.NVML_TEMPERATURE_GPU
                ),
                "fan_percent": _optional(nv.nvmlDeviceGetFanSpeed, h),
                "power_watts": round(power_mw / 1000, 1) if power_mw is not None else None,
                "power_limit_watts": round(limit_mw / 1000, 1) if limit_mw is not None else None,
                # Para avisar de temperatura peligrosa: el umbral de la propia tarjeta a partir del que se
                # frena, y si ahora mismo está frenando por calor (motivos «thermal slowdown» de NVML).
                "slowdown_temp_c": _optional(nv.nvmlDeviceGetTemperatureThreshold, h, 1),   # NVML_..._SLOWDOWN
                "thermal_slowdown": _thermal_slowdown(nv, h),
                "vendor": "NVIDIA",
                "source": "nvml",
                "note": "",
            }
        )
    if count:
        report["driver_version"] = _text(nv.nvmlSystemGetDriverVersion())

    # Lo que NVML no cubre. Si NVML funciona, las NVIDIA ya están en la lista.
    try:
        others = gpu_windows.read(
            skip_vendor_ids=(gpu_windows.NVIDIA_VENDOR_ID,) if count else ())
    except Exception:  # una lectura de Windows fallida no debe tumbar el estado del PC
        others = []
    if others:
        try:  # temperatura, ventilador y consumo de las AMD e Intel: los lee NEXUS Service
            gpu_windows.with_sensors(others, sensors.read().get("gpus") or [])
        except Exception:
            pass
    for card in others:
        result.append({"index": len(result), **card})

    report["available"] = bool(result)
    report["gpus"] = result
    if not result:
        try:
            names = [a["name"] for a in gpu_windows.adapters()]
        except Exception:
            names = []
        report["detail"] = (
            (f"Windows ve «{', '.join(names)}» pero no ofrece sus datos de uso"
             if names else "Windows no informa de ninguna tarjeta gráfica")
            + (f" ({nvml_detail})" if nvml_detail else ""))
    return report


# ---------------------------------------------------------------- Procesos


def processes(limit: int = 15, sort: str = "memory", sample_seconds: float = 0.25) -> list[dict]:
    """Procesos principales. sort='cpu' toma una muestra real de `sample_seconds`."""
    if sort not in ("memory", "cpu"):
        raise ValueError("sort debe ser 'memory' o 'cpu'")
    procs = [p for p in psutil.process_iter(["pid", "name"]) if p.pid != 0]
    if sort == "cpu":
        for p in procs:
            try:
                p.cpu_percent(None)  # primera llamada: fija el punto de referencia
            except psutil.Error:
                pass
        time.sleep(sample_seconds)

    ncpu = psutil.cpu_count() or 1
    rows = []
    for p in procs:
        try:
            rows.append(
                {
                    "pid": p.pid,
                    "name": p.info["name"],
                    "memory_bytes": p.memory_info().rss,
                    # porcentaje sobre el total de la CPU (todos los núcleos = 100)
                    "cpu_percent": round(p.cpu_percent(None) / ncpu, 1) if sort == "cpu" else None,
                }
            )
        except psutil.Error:  # el proceso terminó o está protegido
            continue
    key = "memory_bytes" if sort == "memory" else "cpu_percent"
    rows.sort(key=lambda r: r[key], reverse=True)
    return rows[:limit]


# ---------------------------------------------------------------- Aplicaciones


def applications() -> list[dict]:
    """Aplicaciones con ventana visible (título, PID y proceso)."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def on_window(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                found.append((pid.value, buf.value))
        return True

    user32.EnumWindows(on_window, 0)

    apps = []
    for pid, title in found:
        if title == "Program Manager":  # el escritorio
            continue
        try:
            name = psutil.Process(pid).name()
        except psutil.Error:
            name = None
        apps.append({"pid": pid, "process": name, "title": title})
    return apps


def cooling() -> dict:
    """Ventiladores y temperaturas de la placa base (los lee NEXUS Service)."""
    advanced = sensors.read()
    return {
        "available": advanced["available"],
        "note": advanced["note"] if not advanced["available"] else "",
        "motherboard": advanced["motherboard"]["name"],
        "fans": advanced["motherboard"]["fans"],
        "temperatures": advanced["motherboard"]["temperatures"],
    }


def status() -> dict:
    return {"cpu": cpu(), "memory": memory(), "gpu": gpus(), "storage": storage(),
            "cooling": cooling()}
