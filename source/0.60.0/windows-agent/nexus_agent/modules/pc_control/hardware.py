"""Inteligencia de hardware (0.41): qué tiene de verdad este PC, de dónde sale cada dato y cuánto fiarse.

No duplica detectores: une lo que ya leen `metrics` (psutil, NVML, contadores de Windows), `sensors` (NEXUS
Service) y la pantalla (`smart_display`), y añade lo que faltaba con una sola consulta a Windows (CIM):
tipo y velocidad de la memoria, tipo de disco, chasis, controladores. Esa parte casi no cambia y se guarda
30 minutos.

Cada dato va con su fuente, su fecha, su confianza y si es real, estimado o desconocido. Lo que no se puede
leer se queda en None con el motivo: nunca se rellena con un valor que parezca real.

Solo lee. No cambia nada del sistema ni envía nada fuera del PC.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil

REAL, ESTIMATED, UNKNOWN = "real", "estimated", "unknown"          # códigos: la ventana pone el texto
HIGH, MEDIUM, LOW = "alta", "media", "baja"
SUPPORTED, UNSUPPORTED = "supported", "unsupported"
STATIC_TTL = 30 * 60
GIB = 1024 ** 3

# SMBIOS: tipo de memoria (Win32_PhysicalMemory.SMBIOSMemoryType).
MEMORY_TYPES = {20: "DDR", 21: "DDR2", 24: "DDR3", 26: "DDR4", 29: "LPDDR", 30: "LPDDR2", 31: "LPDDR3",
                32: "LPDDR4", 34: "DDR5", 35: "LPDDR5"}
# SMBIOS: chasis (Win32_SystemEnclosure.ChassisTypes) de un portátil o similar.
PORTABLE_CHASSIS = {8, 9, 10, 11, 12, 14, 18, 21, 30, 31, 32}
DESKTOP_CHASSIS = {3, 4, 5, 6, 7, 13, 15, 16, 24, 35, 36}

# Arquitectura por el nombre del modelo: es un dato ESTIMADO (sale del nombre comercial, no del chip).
ARCHITECTURES = (
    (r"RTX\s*50\d\d", "NVIDIA", "Blackwell", 50),
    (r"RTX\s*40\d\d", "NVIDIA", "Ada Lovelace", 40),
    (r"RTX\s*30\d\d|RTX\s*A\d{4}", "NVIDIA", "Ampere", 30),
    (r"RTX\s*20\d\d|TITAN RTX", "NVIDIA", "Turing (RTX)", 20),
    (r"GTX\s*16\d\d", "NVIDIA", "Turing (GTX, sin núcleos tensor)", 16),
    (r"GTX\s*10\d\d|TITAN X", "NVIDIA", "Pascal", 10),
    (r"RX\s*9\d{3}", "AMD", "RDNA 4", 9000),
    (r"RX\s*7\d{3}", "AMD", "RDNA 3", 7000),
    (r"RX\s*6\d{3}|Radeon\s*6[0-9]0M", "AMD", "RDNA 2", 6000),
    (r"RX\s*5\d{3}", "AMD", "RDNA 1", 5000),
    (r"Radeon\s*7[0-9]0M|Radeon\s*8[0-9]0M", "AMD", "RDNA 3 (integrada)", 7000),
    (r"Arc\s*B\d", "Intel", "Xe2 (Battlemage)", 2),
    (r"Arc\s*A\d", "Intel", "Xe-HPG (Alchemist)", 1),
    (r"Arc\s*(Graphics)?\s*1\d\dV|Arc\s*1\d\dV", "Intel", "Xe2 (integrada)", 2),
)
INTEGRATED_NAMES = re.compile(r"UHD|Iris|HD Graphics|Radeon\(TM\) Graphics|Radeon Graphics|Vega \d+ Graphics|"
                              r"Radeon\s*[5-8][0-9]0M|Arc\(TM\) Graphics|Arc Graphics", re.I)
VENDOR_IDS = {0x10DE: "NVIDIA", 0x1002: "AMD", 0x1022: "AMD", 0x8086: "Intel"}

_lock = threading.Lock()
_static: tuple[float, dict] = (0.0, {})
_last: dict = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fact(value, source: str, kind: str = REAL, confidence: str | None = HIGH, note: str = "",
         at: str | None = None) -> dict:
    """Un dato con su procedencia. Sin valor, siempre «desconocido» y sin confianza."""
    if value is None:
        return {"value": None, "source": source, "kind": UNKNOWN, "confidence": None,
                "note": note or "No disponible en este PC", "at": at or _now()}
    return {"value": value, "source": source, "kind": kind, "confidence": confidence, "note": note,
            "at": at or _now()}


# ---------------------------------------------------------------- lecturas (sustituibles en las pruebas)

STATIC_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$o = [ordered]@{}
$o.mem = @(Get-CimInstance Win32_PhysicalMemory | Select-Object SMBIOSMemoryType, Speed, ConfiguredClockSpeed, Capacity)
$o.disks = @(Get-PhysicalDisk | Select-Object DeviceId, FriendlyName, @{n='MediaType';e={[string]$_.MediaType}}, @{n='BusType';e={[string]$_.BusType}}, Size)
$o.parts = @(Get-Partition | Where-Object DriveLetter | Select-Object @{n='DriveLetter';e={[string]$_.DriveLetter}}, DiskNumber)
$o.chassis = @((Get-CimInstance Win32_SystemEnclosure).ChassisTypes)
$o.cpu = @(Get-CimInstance Win32_Processor | Select-Object Name, Manufacturer, NumberOfCores, NumberOfLogicalProcessors, MaxClockSpeed)
$o.gpu = @(Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion, DriverDate, AdapterCompatibility)
$o.os = Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber
$o | ConvertTo-Json -Depth 4 -Compress
"""


def _powershell(script: str, timeout: float = 25.0) -> str:
    flags = 0x08000000 if sys.platform == "win32" else 0          # CREATE_NO_WINDOW
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, text=True, timeout=timeout, creationflags=flags)
    return done.stdout


def _read_static() -> dict:
    """Datos que casi no cambian: memoria, discos, chasis, procesador, controladores, Windows."""
    if sys.platform != "win32":
        return {}
    try:
        raw = _powershell(STATIC_SCRIPT)
        data = json.loads(raw) if raw.strip() else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_power_plan() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        out = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True, timeout=10,
                             creationflags=0x08000000).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\(([^()]+)\)\s*$", out.strip())
    return m.group(1).strip() if m else None


def _read_commit() -> dict:
    """Memoria comprometida y su límite (GetPerformanceInfo)."""
    if sys.platform != "win32":
        return {}
    import ctypes
    from ctypes import wintypes

    class PerfInfo(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("CommitTotal", ctypes.c_size_t), ("CommitLimit", ctypes.c_size_t),
                    ("CommitPeak", ctypes.c_size_t), ("PhysicalTotal", ctypes.c_size_t),
                    ("PhysicalAvailable", ctypes.c_size_t), ("SystemCache", ctypes.c_size_t),
                    ("KernelTotal", ctypes.c_size_t), ("KernelPaged", ctypes.c_size_t),
                    ("KernelNonpaged", ctypes.c_size_t), ("PageSize", ctypes.c_size_t),
                    ("HandleCount", wintypes.DWORD), ("ProcessCount", wintypes.DWORD),
                    ("ThreadCount", wintypes.DWORD)]
    info = PerfInfo()
    info.cb = ctypes.sizeof(PerfInfo)
    try:
        if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):
            return {}
    except (OSError, AttributeError):
        return {}
    return {"committed": info.CommitTotal * info.PageSize, "limit": info.CommitLimit * info.PageSize}


def _read_displays() -> list[dict]:
    try:
        from nexus_agent.modules.smart_display.backend import WinDisplayBackend
        return [d.to_dict() for d in WinDisplayBackend().list_displays()]
    except Exception:
        return []


def _read_live() -> dict:
    """Lo que cambia: uso, memoria libre, temperaturas, batería. Reutiliza `metrics` y `sensors`."""
    from . import gpu_windows, metrics, sensors
    out: dict = {}
    try:
        out["cpu"] = metrics.cpu(sample_seconds=0.3)
    except Exception:
        out["cpu"] = {}
    try:
        out["gpus"] = metrics.gpus()
    except Exception:
        out["gpus"] = {"gpus": []}
    try:
        out["adapters"] = gpu_windows.adapters()
    except Exception:
        out["adapters"] = []
    try:
        out["sensors"] = sensors.read()
    except Exception:
        out["sensors"] = {"available": False, "note": "No se pudieron leer los sensores"}
    vm = psutil.virtual_memory()
    swap = psutil.swap_memory()
    out["memory"] = {"total": vm.total, "available": vm.available, "percent": vm.percent,
                     "swap_used": swap.used, "swap_total": swap.total}
    try:
        freq = psutil.cpu_freq()
        out["cpu_freq"] = {"current": freq.current, "max": freq.max} if freq else {}
    except Exception:
        out["cpu_freq"] = {}
    try:
        battery = psutil.sensors_battery()
    except Exception:
        battery = None
    out["battery"] = None if battery is None else {"percent": battery.percent, "plugged": battery.power_plugged}
    disks = []
    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        disks.append({"mountpoint": part.mountpoint, "total": usage.total, "free": usage.free})
    out["disks"] = disks
    out["commit"] = _read_commit()
    out["power_plan"] = _read_power_plan()
    out["displays"] = _read_displays()
    return out


READERS = {"static": _read_static, "live": _read_live}


# ---------------------------------------------------------------- piezas

def architecture(name: str) -> tuple[str | None, str | None, int | None]:
    for pattern, vendor, arch, gen in ARCHITECTURES:
        if re.search(pattern, name or "", re.I):
            return vendor, arch, gen
    return None, None, None


def is_integrated(name: str, dedicated_bytes: int | None) -> bool | None:
    if INTEGRATED_NAMES.search(name or ""):
        return True
    if dedicated_bytes is None:
        return None
    return dedicated_bytes < 1 * GIB


def technologies(gpus: list[dict]) -> list[dict]:
    """Qué tecnologías admite la gráfica principal según su fabricante y arquitectura (estimado, por el modelo).
    Que un juego traiga sus archivos es otra cosa: eso lo dice la ficha de cada juego."""
    main = next((g for g in gpus if g.get("integrated") is False), gpus[0] if gpus else None)
    if main is None:
        return [{"name": n, "status": UNKNOWN, "reason": "No se detectó ninguna tarjeta gráfica"}
                for n in ("DLSS", "Generación de fotogramas DLSS", "FSR", "XeSS")]
    vendor, gen, name = main.get("vendor"), main.get("generation"), main.get("name") or ""
    rtx = vendor == "NVIDIA" and gen is not None and gen >= 20
    out = [
        {"name": "DLSS (superresolución)", "status": SUPPORTED if rtx else UNSUPPORTED,
         "reason": f"{name}: tiene núcleos tensor (RTX)" if rtx else "Solo funciona en tarjetas NVIDIA RTX"},
        {"name": "Generación de fotogramas DLSS",
         "status": SUPPORTED if vendor == "NVIDIA" and gen and gen >= 40 else UNSUPPORTED,
         "reason": "Necesita una RTX de la serie 40 o posterior"},
        {"name": "FSR (superresolución)", "status": SUPPORTED if main.get("vendor") else UNKNOWN,
         "reason": "FSR 1 a 3 funciona en gráficas de cualquier fabricante con DirectX 11 o 12"},
        {"name": "FSR 4", "status": SUPPORTED if vendor == "AMD" and gen and gen >= 9000 else UNSUPPORTED,
         "reason": "Necesita una AMD Radeon RX 9000 (RDNA 4)"},
        {"name": "Generación de fotogramas FSR 3", "status": SUPPORTED if main.get("vendor") else UNKNOWN,
         "reason": "Funciona en gráficas de cualquier fabricante; el juego tiene que traerla"},
        {"name": "XeSS", "status": SUPPORTED if main.get("vendor") else UNKNOWN,
         "reason": ("Intel Arc: con su aceleración XMX" if vendor == "Intel" and gen else
                    "Funciona en otras gráficas por un camino más lento (DP4a)")},
    ]
    for t in out:
        t["kind"] = ESTIMATED
        t["source"] = "fabricante y arquitectura de la gráfica (por el nombre del modelo)"
    return out


def _static_data(force: bool = False) -> tuple[dict, str]:
    global _static
    with _lock:
        stamp, data = _static
        if force or not data or time.monotonic() - stamp > STATIC_TTL:
            data = READERS["static"]() or {}
            _static = (time.monotonic(), data)
            stamp = _static[0]
    age = time.monotonic() - stamp
    at = datetime.fromtimestamp(time.time() - age, timezone.utc).isoformat(timespec="seconds")
    return data, at


def inventory(force: bool = False) -> dict:
    """Todo lo que NEXUS sabe del hardware de este PC, con la procedencia de cada dato."""
    global _last
    started = time.perf_counter()
    static, static_at = _static_data(force)
    live = READERS["live"]() or {}
    now = _now()
    problems: list[str] = []
    if not static:
        problems.append("Windows no respondió a la consulta de hardware (CIM): tipo de memoria, discos y chasis "
                        "quedan sin saber.")

    # ---- gráficas: NVML / Windows (metrics) + DXGI (memoria dedicada) + CIM (controlador)
    wmi_gpus = static.get("gpu") or []
    adapters = {a["name"]: a for a in live.get("adapters") or []}
    driver_nvml = (live.get("gpus") or {}).get("driver_version")
    gpus = []
    for g in (live.get("gpus") or {}).get("gpus") or []:
        name = g.get("name") or ""
        adapter = adapters.get(name) or {}
        vendor, arch, gen = architecture(name)
        vendor = g.get("vendor") or vendor or VENDOR_IDS.get(adapter.get("vendor_id"))
        integrated = is_integrated(name, adapter.get("dedicated_bytes", g.get("vram_total_bytes")))
        wmi = next((w for w in wmi_gpus if (w.get("Name") or "").strip() == name), {})
        total, used = g.get("vram_total_bytes"), g.get("vram_used_bytes")
        source = "NVML (controlador de NVIDIA)" if g.get("source") == "nvml" else "Windows (DXGI y contadores)"
        gpus.append({
            "name": name, "vendor": vendor, "integrated": integrated, "generation": gen,
            "facts": {
                "Modelo": fact(name, source),
                "Tipo": fact(None if integrated is None else ("integrada" if integrated else "dedicada"),
                             "nombre del modelo y memoria dedicada (DXGI)", ESTIMATED, MEDIUM),
                "Arquitectura": fact(arch, "nombre comercial del modelo", ESTIMATED, MEDIUM,
                                     note="" if arch else "Modelo que NEXUS no tiene en su tabla"),
                "Memoria de vídeo total": fact(total, source),
                "Memoria de vídeo libre": fact(total - used if total is not None and used is not None else None,
                                               source),
                "Controlador": fact(driver_nvml if g.get("source") == "nvml" and driver_nvml else
                                    (wmi.get("DriverVersion") or None),
                                    "NVML" if g.get("source") == "nvml" and driver_nvml else "Windows (CIM)"),
                "Uso": fact(g.get("usage_percent"), source),
                "Temperatura": fact(g.get("temperature_c"), source if g.get("source") == "nvml" else
                                    "NEXUS Service (sensores)",
                                    note="" if g.get("temperature_c") is not None else
                                    "Esta tarjeta no da su temperatura (o NEXUS Service no está en marcha)"),
                "Frenando por calor": fact(g.get("thermal_slowdown"), "NVML (motivos de bajada de relojes)",
                                           note="" if g.get("thermal_slowdown") is not None else
                                           "Solo lo dicen las NVIDIA (NVML)"),
            },
            "vram_total": total, "vram_used": used, "temperature": g.get("temperature_c"),
            "thermal_slowdown": g.get("thermal_slowdown"),
        })
    if not gpus:
        problems.append((live.get("gpus") or {}).get("detail") or "No se detectó ninguna tarjeta gráfica.")

    # ---- procesador
    cpu_live = live.get("cpu") or {}
    cpu_wmi = (static.get("cpu") or [{}])[0] if static.get("cpu") else {}
    freq = live.get("cpu_freq") or {}
    sensors = live.get("sensors") or {}
    cpu_name = (cpu_live.get("name") or cpu_wmi.get("Name") or "").strip() or None
    cpu_vendor = ("AMD" if "AMD" in (cpu_wmi.get("Manufacturer") or cpu_name or "") else
                  "Intel" if "Intel" in (cpu_wmi.get("Manufacturer") or cpu_name or "") else None)
    per_core = cpu_live.get("per_core_percent") or []
    cpu = {
        "name": cpu_name, "vendor": cpu_vendor,
        "cores": cpu_live.get("physical_cores") or cpu_wmi.get("NumberOfCores"),
        "threads": cpu_live.get("logical_cores") or cpu_wmi.get("NumberOfLogicalProcessors"),
        "temperature": cpu_live.get("temperature_c"),
        "facts": {
            "Modelo": fact(cpu_name, "Registro de Windows / CIM"),
            "Fabricante": fact(cpu_vendor, "CIM (Win32_Processor)", ESTIMATED if not cpu_wmi else REAL),
            "Núcleos": fact(cpu_live.get("physical_cores") or cpu_wmi.get("NumberOfCores"), "psutil"),
            "Hilos": fact(cpu_live.get("logical_cores") or cpu_wmi.get("NumberOfLogicalProcessors"), "psutil"),
            "Frecuencia máxima": fact(cpu_wmi.get("MaxClockSpeed") or (round(freq["max"]) if freq.get("max") else None),
                                      "CIM (Win32_Processor.MaxClockSpeed)" if cpu_wmi.get("MaxClockSpeed") else "psutil",
                                      note="La que anuncia el procesador; con turbo puede subir más"),
            "Frecuencia actual": fact(cpu_live.get("frequency_mhz"), "psutil",
                                      note="En Windows suele ser la nominal, no la instantánea"),
            "Uso por núcleo": fact(per_core or None, "psutil (0,3 s de muestra)"),
            "Temperatura": fact(cpu_live.get("temperature_c"), "NEXUS Service (sensores)",
                                note=sensors.get("note") or cpu_live.get("temperature_note") or ""),
        },
    }

    # ---- memoria
    mem = live.get("memory") or {}
    modules = static.get("mem") or []
    types = sorted({MEMORY_TYPES.get(m.get("SMBIOSMemoryType")) for m in modules} - {None})
    speeds = sorted({m.get("ConfiguredClockSpeed") or m.get("Speed") for m in modules} - {None, 0})
    commit = live.get("commit") or {}
    pressure = None
    if mem.get("total"):
        free_ratio = mem["available"] / mem["total"]
        pressure = "alta" if free_ratio < 0.1 else "media" if free_ratio < 0.25 else "baja"
    ram = {
        "total": mem.get("total"), "available": mem.get("available"), "pressure": pressure,
        "facts": {
            "Total": fact(mem.get("total"), "psutil"),
            "Disponible": fact(mem.get("available"), "psutil"),
            "En uso": fact(mem["total"] - mem["available"] if mem.get("total") else None, "psutil"),
            "Tipo": fact("/".join(types) if types else None, "CIM (Win32_PhysicalMemory, SMBIOS)",
                         note="" if types else "La placa no informa del tipo de memoria"),
            "Velocidad": fact(speeds[-1] if speeds else None, "CIM (velocidad configurada, MT/s)",
                              note="" if speeds else "La placa no informa de la velocidad"),
            "Módulos": fact(len(modules) or None, "CIM (Win32_PhysicalMemory)"),
            "Comprometida": fact(commit.get("committed"), "Windows (GetPerformanceInfo)"),
            "Límite de compromiso": fact(commit.get("limit"), "Windows (GetPerformanceInfo)"),
            "Archivo de paginación en uso": fact(mem.get("swap_used"), "psutil"),
            "Presión de memoria": fact(pressure, "libre frente a total", ESTIMATED, MEDIUM,
                                       note="Baja: más de un 25 % libre; alta: menos de un 10 %"),
        },
    }

    # ---- almacenamiento
    disk_by_number = {str(d.get("DeviceId")): d for d in static.get("disks") or []}
    letter_disk = {str(p.get("DriveLetter")).upper(): str(p.get("DiskNumber")) for p in static.get("parts") or []}
    storage = []
    for d in live.get("disks") or []:
        letter = str(d["mountpoint"])[:1].upper()
        phys = disk_by_number.get(letter_disk.get(letter, ""), {})
        kind = _disk_kind(phys)
        storage.append({
            "drive": f"{letter}:", "kind": kind, "free": d.get("free"), "total": d.get("total"),
            "facts": {
                "Unidad": fact(f"{letter}:", "psutil"),
                "Tipo": fact(kind, "CIM (Get-PhysicalDisk: MediaType y BusType)",
                             note="" if kind else "Windows no dice si es SSD o HDD (p. ej. discos virtuales o RAID)"),
                "Modelo": fact(phys.get("FriendlyName"), "CIM (Get-PhysicalDisk)"),
                "Libre": fact(d.get("free"), "psutil"),
                "Total": fact(d.get("total"), "psutil"),
            },
        })

    # ---- sistema
    os_info = static.get("os") or {}
    chassis = [int(c) for c in static.get("chassis") or [] if str(c).isdigit()]
    battery = live.get("battery")
    portable = True if set(chassis) & PORTABLE_CHASSIS else False if set(chassis) & DESKTOP_CHASSIS else None
    if portable is None and battery is not None:
        portable = True
    displays = live.get("displays") or []
    system = {
        "portable": portable, "battery": battery, "power_plan": live.get("power_plan"),
        "displays": [{"name": d.get("name") or d.get("device"), "primary": d.get("primary"),
                      "width": (d.get("current") or {}).get("width"), "height": (d.get("current") or {}).get("height"),
                      "refresh": d.get("exact_refresh_hz") or (d.get("current") or {}).get("refresh_hz")}
                     for d in displays],
        "facts": {
            "Windows": fact(" ".join(x for x in (os_info.get("Caption"), os_info.get("Version")) if x) or None,
                            "CIM (Win32_OperatingSystem)"),
            "Equipo": fact(None if portable is None else ("portátil" if portable else "sobremesa"),
                           "CIM (tipo de chasis)" if chassis else "hay batería",
                           REAL if chassis else ESTIMATED, HIGH if chassis else MEDIUM),
            "Batería": (fact("sin batería", "CIM (tipo de chasis: sobremesa)") if battery is None and portable is False
                        else fact(None if battery is None else
                                  (f"{round(battery['percent'])} %, enchufado" if battery["plugged"] else
                                   f"{round(battery['percent'])} %, con batería"),
                                  "psutil", note="" if battery else "Windows no ve ninguna batería")),
            "Plan de energía": fact(live.get("power_plan"), "powercfg /getactivescheme"),
            "Sensores": fact("NEXUS Service" if sensors.get("available") else None, "NEXUS Service",
                             note=sensors.get("note") or ""),
        },
    }
    for d in system["displays"]:
        system["facts"][f"Pantalla {d['name']}"] = fact(
            f"{d['width']}x{d['height']} a {round(d['refresh']) if d['refresh'] else '?'} Hz" if d["width"] else None,
            "Windows (modo de pantalla actual)")

    result = {
        "at": now, "static_at": static_at, "took_ms": round((time.perf_counter() - started) * 1000),
        "gpus": gpus, "cpu": cpu, "ram": ram, "storage": storage, "system": system,
        "technologies": technologies(gpus),
        "detection": {"problems": problems,
                      "sources": ["psutil", "NVML", "Windows (DXGI, contadores, CIM, powercfg)", "NEXUS Service"],
                      "privacy": "Se lee en este PC y NEXUS no lo envía. Solo un resumen (procesador, gráfica y "
                                 "memoria) va en el diagnóstico, si tú lo exportas."},
    }
    _last = result
    return result


def _disk_kind(phys: dict) -> str | None:
    bus = str(phys.get("BusType") or "")
    media = str(phys.get("MediaType") or "")
    if bus.upper() == "NVME":
        return "NVMe"
    if bus.upper() == "USB":
        return "USB (externo)"
    if media.upper() == "SSD":
        return "SSD SATA" if bus.upper() in ("SATA", "SAS", "RAID") else "SSD"
    if media.upper() == "HDD":
        return "HDD"
    return None


def last() -> dict:
    """La última lectura completa, sin volver a leer (vacía si todavía no se hizo ninguna)."""
    return _last


def summary(inv: dict) -> dict:
    """Los números que usa el motor de decisiones, sin procedencia (ya va en el inventario)."""
    gpus = inv.get("gpus") or []
    dedicated = [g for g in gpus if g.get("integrated") is False]
    main = dedicated[0] if dedicated else (gpus[0] if gpus else {})
    cpu, ram, system = inv.get("cpu") or {}, inv.get("ram") or {}, inv.get("system") or {}
    primary = next((d for d in system.get("displays") or [] if d.get("primary")), None) or \
        next(iter(system.get("displays") or []), None) or {}
    return {
        "driver_version": main.get("driver_version") or main.get("driver"),
        "gpu_name": main.get("name"), "gpu_vendor": main.get("vendor"), "gpu_generation": main.get("generation"),
        "gpu_integrated_only": bool(gpus) and not dedicated and all(g.get("integrated") for g in gpus),
        "vram_gb": round(main["vram_total"] / GIB, 1) if main.get("vram_total") else None,
        "vram_free_gb": round((main["vram_total"] - main["vram_used"]) / GIB, 1)
        if main.get("vram_total") and main.get("vram_used") is not None else None,
        "gpu_temperature": main.get("temperature"), "gpu_thermal_slowdown": main.get("thermal_slowdown"),
        "cpu_name": cpu.get("name"), "cpu_cores": cpu.get("cores"), "cpu_threads": cpu.get("threads"),
        "cpu_temperature": cpu.get("temperature"),
        "ram_gb": round(ram["total"] / GIB, 1) if ram.get("total") else None,
        "ram_free_gb": round(ram["available"] / GIB, 1) if ram.get("available") else None,
        "ram_pressure": ram.get("pressure"),
        "portable": system.get("portable"), "on_battery": bool(system.get("battery") and
                                                              not system["battery"].get("plugged")),
        "power_plan": system.get("power_plan"),
        "screen": {"width": primary.get("width"), "height": primary.get("height"), "refresh": primary.get("refresh")},
        "storage": {s["drive"]: s.get("kind") for s in inv.get("storage") or []},
    }


def fingerprint(s: dict) -> str:
    """Lo que hace distinto a este PC para las recomendaciones (no identifica a nadie: no lleva números de serie)."""
    import hashlib
    key = [s.get("gpu_name"), s.get("vram_gb"), s.get("cpu_name"), s.get("ram_gb"),
           (s.get("screen") or {}).get("width"), (s.get("screen") or {}).get("height")]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:12]


def drive_kind(s: dict, path) -> str | None:
    letter = str(Path(str(path)).drive or "").upper()
    return (s.get("storage") or {}).get(letter)
