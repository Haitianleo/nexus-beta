"""Tarjetas gráficas leídas de Windows, para las que NVML no cubre (AMD, Intel).

Dos fuentes públicas, sin privilegios y sin controladores propios:

- DXGI (`EnumAdapters1`): nombre, fabricante, memoria de vídeo dedicada y el
  identificador local (LUID) de cada adaptador.
- Contadores de rendimiento de Windows, los mismos que usa el Administrador de
  tareas: «GPU Engine» (uso) y «GPU Adapter Memory» (memoria dedicada en uso),
  que identifican al adaptador por ese mismo LUID.

Windows no ofrece por esta vía temperatura, ventilador ni consumo: se devuelven
como None y `note` lo explica. Nunca se estima nada.
"""

from __future__ import annotations

import ctypes
import re
import sys
import threading
import time

VENDORS = {0x10DE: "NVIDIA", 0x1002: "AMD", 0x1022: "AMD", 0x8086: "Intel", 0x5143: "Qualcomm"}
NVIDIA_VENDOR_ID = 0x10DE
NOTE = ("Datos leídos de Windows. Para esta tarjeta Windows no ofrece temperatura, "
        "ventilador ni consumo.")
NOTE_SENSORS = ("Uso y memoria leídos de Windows; temperatura, ventilador y consumo, de los sensores "
                "de NEXUS Service. Lo que la tarjeta no da se queda sin dato.")
# Tipo de hardware de NEXUS Service (LibreHardwareMonitor) de cada fabricante.
SENSOR_TYPES = {"AMD": "GpuAmd", "Intel": "GpuIntel"}


def _plain(name: str) -> str:
    """Nombre de tarjeta para comparar: sin (R), (TM) ni espacios de más."""
    return " ".join(re.sub(r"\((?:r|tm|c)\)", " ", str(name or ""), flags=re.IGNORECASE).lower().split())


def with_sensors(cards: list[dict], sensor_gpus: list[dict]) -> list[dict]:
    """Rellena temperatura, ventilador y consumo de las tarjetas AMD e Intel con lo que lee NEXUS
    Service, emparejando por nombre (y por orden si hay dos iguales). Nunca inventa un dato."""
    free = [g for g in sensor_gpus or [] if isinstance(g, dict)]
    for card in cards:
        kind = SENSOR_TYPES.get(card.get("vendor"))
        mine = [g for g in free if g.get("type") == kind]
        if not kind or not mine:
            continue
        name = _plain(card.get("name"))
        match = (next((g for g in mine if _plain(g.get("name")) == name), None)
                 or next((g for g in mine if name and (name in _plain(g.get("name")) or _plain(g.get("name")) in name)), None))
        if match is None and len(mine) == 1 and sum(1 for c in cards if c.get("vendor") == card.get("vendor")) == 1:
            match = mine[0]                      # una sola tarjeta de ese fabricante en los dos lados
        if match is None:
            continue
        free.remove(match)
        values = {key: match.get(key) for key in ("temperature_c", "fan_percent", "power_watts")}
        card.update(values, hot_spot_c=match.get("hot_spot_c"), fan_rpm=match.get("fan_rpm"))
        if any(card.get(key) is not None for key in ("temperature_c", "fan_percent", "power_watts", "hot_spot_c",
                                                     "fan_rpm")):
            card.update(source="windows+lhm", note=NOTE_SENSORS)
    return cards

_LUID = re.compile(r"luid_0x([0-9a-f]{8})_0x([0-9a-f]{8})", re.IGNORECASE)
_ENGINE = re.compile(r"_eng_(\d+)_", re.IGNORECASE)


def luid_key(high: int, low: int) -> str:
    return f"{high & 0xFFFFFFFF:08x}:{low & 0xFFFFFFFF:08x}"


def _instance_luid(name: str) -> str | None:
    match = _LUID.search(name)
    return luid_key(int(match.group(1), 16), int(match.group(2), 16)) if match else None


def usage_by_adapter(samples: list[tuple[str, float]]) -> dict[str, float]:
    """Uso de cada adaptador a partir de las instancias de «GPU Engine».

    Cada instancia es un proceso en un motor de la tarjeta (3D, copia, vídeo…).
    Como el Administrador de tareas: se suma por motor y se toma el motor más
    ocupado, con tope en 100.
    """
    engines: dict[tuple[str, str], float] = {}
    for name, value in samples:
        luid = _instance_luid(name)
        engine = _ENGINE.search(name)
        if luid is None or engine is None or value < 0:
            continue
        key = (luid, engine.group(1))
        engines[key] = engines.get(key, 0.0) + value
    result: dict[str, float] = {}
    for (luid, _), value in engines.items():
        result[luid] = max(result.get(luid, 0.0), min(value, 100.0))
    return {luid: round(value, 1) for luid, value in result.items()}


def memory_by_adapter(samples: list[tuple[str, float]]) -> dict[str, int]:
    """Memoria dedicada en uso de cada adaptador («GPU Adapter Memory»)."""
    result: dict[str, int] = {}
    for name, value in samples:
        luid = _instance_luid(name)
        if luid is not None and value >= 0:
            result[luid] = result.get(luid, 0) + int(value)
    return result


# ---------------------------------------------------------------- DXGI


class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16),
                ("d", ctypes.c_ubyte * 8)]


class _AdapterDesc1(ctypes.Structure):
    _fields_ = [
        ("Description", ctypes.c_wchar * 128),
        ("VendorId", ctypes.c_uint), ("DeviceId", ctypes.c_uint),
        ("SubSysId", ctypes.c_uint), ("Revision", ctypes.c_uint),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("LuidLow", ctypes.c_uint32), ("LuidHigh", ctypes.c_int32),
        ("Flags", ctypes.c_uint),
    ]


_IID_FACTORY1 = _GUID(0x770AAE78, 0xF26F, 0x4DBA,
                      (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
_ADAPTER_FLAG_SOFTWARE = 2
_ENUM_ADAPTERS1 = 12  # IDXGIFactory1::EnumAdapters1
_GET_DESC1 = 10       # IDXGIAdapter1::GetDesc1
_RELEASE = 2          # IUnknown::Release


def _method(obj: ctypes.c_void_p, index: int, restype, *argtypes):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(table[index])


def adapters() -> list[dict]:
    """Adaptadores físicos que ve Windows. Lista vacía si no se puede preguntar."""
    if sys.platform != "win32":
        return []
    try:
        dxgi = ctypes.WinDLL("dxgi")
    except OSError:
        return []
    create = dxgi.CreateDXGIFactory1
    create.restype = ctypes.c_long
    create.argtypes = [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
    factory = ctypes.c_void_p()
    if create(ctypes.byref(_IID_FACTORY1), ctypes.byref(factory)) != 0 or not factory:
        return []
    found = []
    try:
        index = 0
        while index < 16:
            adapter = ctypes.c_void_p()
            enum = _method(factory, _ENUM_ADAPTERS1, ctypes.c_long,
                           ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))
            if enum(factory, index, ctypes.byref(adapter)) != 0 or not adapter:
                break  # DXGI_ERROR_NOT_FOUND: no hay más
            index += 1
            try:
                desc = _AdapterDesc1()
                get = _method(adapter, _GET_DESC1, ctypes.c_long, ctypes.POINTER(_AdapterDesc1))
                if get(adapter, ctypes.byref(desc)) != 0:
                    continue
                if desc.Flags & _ADAPTER_FLAG_SOFTWARE:
                    continue  # «Microsoft Basic Render Driver»: no es una tarjeta
                found.append({
                    "name": desc.Description.strip(),
                    "vendor_id": desc.VendorId,
                    "dedicated_bytes": int(desc.DedicatedVideoMemory),
                    "luid": luid_key(desc.LuidHigh, desc.LuidLow),
                })
            finally:
                _method(adapter, _RELEASE, ctypes.c_ulong)(adapter)
    finally:
        _method(factory, _RELEASE, ctypes.c_ulong)(factory)
    return found


# ---------------------------------------------------------------- contadores (PDH)


class _CounterValue(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_uint32), ("doubleValue", ctypes.c_double)]


class _CounterItem(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _CounterValue)]


_PDH_MORE_DATA = 0x800007D2
_PDH_FMT_DOUBLE = 0x00000200
_PDH_FMT_NOCAP100 = 0x00008000
_VALID = (0x00000000, 0x00000001)  # PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA


class Counters:
    """Consulta abierta a los contadores de GPU de Windows.

    El uso es un contador de ritmo: necesita dos muestras. La consulta se deja
    abierta y cada lectura devuelve la media desde la anterior; solo la primera
    espera un instante para tener con qué comparar.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._query = None
        self._engine = None
        self._memory = None
        self._pdh = None

    def _open(self) -> bool:
        pdh = ctypes.WinDLL("pdh")
        handle = ctypes.c_void_p
        pdh.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(handle)]
        pdh.PdhAddEnglishCounterW.argtypes = [handle, ctypes.c_wchar_p, ctypes.c_size_t,
                                              ctypes.POINTER(handle)]
        pdh.PdhCollectQueryData.argtypes = [handle]
        pdh.PdhCloseQuery.argtypes = [handle]
        pdh.PdhGetFormattedCounterArrayW.argtypes = [
            handle, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        for function in (pdh.PdhOpenQueryW, pdh.PdhAddEnglishCounterW, pdh.PdhCollectQueryData,
                         pdh.PdhCloseQuery, pdh.PdhGetFormattedCounterArrayW):
            function.restype = ctypes.c_uint32
        query, engine, memory = handle(), handle(), handle()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)) != 0:
            return False
        ok = (pdh.PdhAddEnglishCounterW(query, r"\GPU Engine(*)\Utilization Percentage", 0,
                                        ctypes.byref(engine)) == 0
              and pdh.PdhAddEnglishCounterW(query, r"\GPU Adapter Memory(*)\Dedicated Usage", 0,
                                            ctypes.byref(memory)) == 0)
        if not ok:
            pdh.PdhCloseQuery(query)
            return False
        self._pdh, self._query, self._engine, self._memory = pdh, query, engine, memory
        pdh.PdhCollectQueryData(query)
        time.sleep(0.25)
        return True

    def _close(self) -> None:
        if self._pdh is not None and self._query is not None:
            self._pdh.PdhCloseQuery(self._query)
        self._pdh = self._query = self._engine = self._memory = None

    def _values(self, counter) -> list[tuple[str, float]]:
        size, count = ctypes.c_uint32(0), ctypes.c_uint32(0)
        flags = _PDH_FMT_DOUBLE | _PDH_FMT_NOCAP100
        status = self._pdh.PdhGetFormattedCounterArrayW(
            counter, flags, ctypes.byref(size), ctypes.byref(count), None)
        if status != _PDH_MORE_DATA or size.value == 0:
            return []
        buffer = ctypes.create_string_buffer(size.value)
        if self._pdh.PdhGetFormattedCounterArrayW(
                counter, flags, ctypes.byref(size), ctypes.byref(count), buffer) != 0:
            return []
        items = ctypes.cast(buffer, ctypes.POINTER(_CounterItem))
        return [(items[i].szName or "", float(items[i].FmtValue.doubleValue))
                for i in range(count.value) if items[i].FmtValue.CStatus in _VALID]

    def sample(self) -> tuple[list[tuple[str, float]], list[tuple[str, float]]] | None:
        """(muestras de uso, muestras de memoria) o None si Windows no las da."""
        if sys.platform != "win32":
            return None
        with self._lock:
            try:
                if self._query is None and not self._open():
                    return None
                if self._pdh.PdhCollectQueryData(self._query) != 0:
                    self._close()  # se reabre en la siguiente lectura
                    return None
                return self._values(self._engine), self._values(self._memory)
            except OSError:
                self._close()
                return None


_counters = Counters()


def read(skip_vendor_ids: tuple[int, ...] = (), list_adapters=adapters, sampler=None,
         require_memory: bool = True) -> list[dict]:
    """Tarjetas vistas por Windows, con el mismo formato que las de NVML.

    `skip_vendor_ids` deja fuera a los fabricantes que ya cubre otra fuente.
    Primero las de más memoria dedicada (una gráfica dedicada antes que la
    integrada).

    Con `require_memory` solo se devuelven las tarjetas de las que Windows da
    la memoria en uso: las apps cuentan con ese dato en cada tarjeta listada y
    no se rellena con un cero. Las demás se pueden nombrar con `adapters()`.
    """
    cards = [a for a in list_adapters() if a["vendor_id"] not in skip_vendor_ids]
    if not cards:
        return []
    samples = (sampler or _counters.sample)()
    usage = usage_by_adapter(samples[0]) if samples else {}
    memory = memory_by_adapter(samples[1]) if samples else {}
    result = []
    for card in sorted(cards, key=lambda a: a["dedicated_bytes"], reverse=True):
        total = card["dedicated_bytes"]
        # Sin muestras no se sabe nada; con muestras, un adaptador sin actividad
        # no aparece en «GPU Engine» y su uso es 0.
        used = memory.get(card["luid"]) if samples else None
        if used is None and require_memory:
            continue
        result.append({
            "name": card["name"],
            "vendor": VENDORS.get(card["vendor_id"]),
            "usage_percent": usage.get(card["luid"], 0.0) if samples else None,
            "vram_total_bytes": total,
            "vram_used_bytes": used,
            "vram_usage_percent": round(used / total * 100, 1) if used is not None and total else None,
            "temperature_c": None,
            "fan_percent": None,
            "power_watts": None,
            "power_limit_watts": None,
            "source": "windows",
            "note": NOTE if samples else NOTE + " Windows tampoco está dando su uso ni su memoria ahora.",
        })
    return result
