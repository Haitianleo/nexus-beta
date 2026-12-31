"""Controladores de mentira para las pruebas de AMD e Intel: en el equipo de pruebas no hay ni una
Radeon dedicada ni una Intel Arc, y las pruebas nunca tocan el PC real.

- `FakeControlLib`: hace de `ControlLib.dll` (IGCL) con las mismas estructuras que usa el módulo real.
- `FakeAdlx`: hace de `nexus-amd.exe` (peticiones → respuestas), con las incompatibilidades que
  documenta ADLX: activar Anti-Lag o Boost apaga Chill, y al revés.
"""

import ctypes

from nexus_agent.modules.game_config.gpu_driver import intel
from nexus_agent.modules.game_config.gpu_driver.base import DriverError

RTX = {"name": "NVIDIA GeForce RTX 3080", "vendor_id": 0x10DE, "dedicated_bytes": 10 * 2**30, "luid": "0:1"}
RADEON_IGPU = {"name": "AMD Radeon(TM) Graphics", "vendor_id": 0x1002, "dedicated_bytes": 512 * 2**20, "luid": "0:2"}
RADEON = {"name": "AMD Radeon RX 7800 XT", "vendor_id": 0x1002, "dedicated_bytes": 16 * 2**30, "luid": "0:3"}
ARC = {"name": "Intel(R) Arc(TM) A770 Graphics", "vendor_id": 0x8086, "dedicated_bytes": 16 * 2**30, "luid": "0:4"}
INTEL_IGPU = {"name": "Intel(R) UHD Graphics 770", "vendor_id": 0x8086, "dedicated_bytes": 128 * 2**20, "luid": "0:5"}

OK, UNSUPPORTED, INVALID = 0, 0x4000000A, 0x4000000B


class FakeControlLib:
    """ControlLib.dll de mentira: ajustes generales y ajustes propios de cada aplicación."""

    def __init__(self, cards=(("Intel(R) Arc(TM) A770 Graphics", False),), init=OK):
        self.cards, self.init = list(cards), init
        self.globals = {intel.FEATURE_FRAME_LIMIT: {"enabled": False, "raw": 0},
                        intel.FEATURE_LOW_LATENCY: 0, intel.FEATURE_GAMING_FLIP_MODES: 1,
                        intel.FEATURE_ENDURANCE_GAMING: {"control": 2, "mode": 1}, intel.FEATURE_ANISOTROPIC: 0}
        self.apps: dict[bytes, dict] = {}        # nombre.exe -> {"mode": …, "own": {función: valor}}
        self.calls: list[tuple] = []             # (aplicación, función, ¿escritura?)
        self.global_sets: list[int] = []         # escrituras sin nombre de aplicación: nunca debe haber
        self.unsupported: set[int] = set()       # funciones que esta tarjeta no ofrece
        self.reject: set[int] = set()            # el controlador devuelve error al escribirlas
        self.silent: set[int] = set()            # dice que sí, pero no guarda nada
        self.global_only: set[int] = set()       # sin ajuste por aplicación
        self.crash = False                       # la biblioteca falla por dentro
        self.closed = 0
        self.on_set = None                       # se llama justo antes de cada escritura

    # ---- las seis funciones

    def ctlInit(self, args, api):
        if self.init != OK:
            return self.init
        assert args._obj.Size == ctypes.sizeof(intel._InitArgs) and args._obj.AppVersion == intel.CTL_IMPL_VERSION
        args._obj.SupportedVersion = (1 << 16) | 1
        api._obj.value = 0x1000
        return OK

    def ctlClose(self, api):
        self.closed += 1
        return OK

    def ctlEnumerateDevices(self, api, count, devices):
        if devices is None:
            count._obj.value = len(self.cards)
            return OK
        for index in range(len(self.cards)):
            devices[index] = 0x2000 + index
        return OK

    def ctlGetDeviceProperties(self, device, props):
        data = props._obj
        assert data.Size == ctypes.sizeof(intel._DeviceProperties) and data.device_id_size == 8
        name, integrated = self.cards[device.value - 0x2000]
        data.device_type, data.pci_vendor_id = intel.DEVICE_TYPE_GRAPHICS, intel.INTEL_VENDOR_ID
        data.name = name.encode()
        data.graphics_adapter_properties = intel.ADAPTER_INTEGRATED if integrated else 0
        data.driver_version = 0x0020006500000001
        return OK

    def ctlGetSupported3DCapabilities(self, device, caps):
        data = caps._obj
        offered = [f for f in self.globals if f not in self.unsupported] + [intel.FEATURE_GLOBAL_OR_PER_APP]
        if not data.pFeatureDetails:
            data.NumSupportedFeatures = len(offered)
            return OK
        for index, feature in enumerate(offered):
            item = data.pFeatureDetails[index]
            item.FeatureType, item.PerAppSupport = feature, feature not in self.global_only
            if feature == intel.FEATURE_FRAME_LIMIT:
                item.ValueType = intel.VALUE_INT32
                item.Value.IntType.RangeInfo.min_possible_value, item.Value.IntType.RangeInfo.max_possible_value = 30, 400
            else:
                item.ValueType = (intel.VALUE_CUSTOM if feature == intel.FEATURE_ENDURANCE_GAMING else intel.VALUE_ENUM)
        return OK

    def ctlGetSet3DFeature(self, device, request):
        if self.crash:
            raise OSError("exception: access violation reading 0x0000000000000010")
        data = request._obj
        assert data.Size == ctypes.sizeof(intel._FeatureGetSet) and data.Version == 0
        app, feature, write = data.ApplicationName, data.FeatureType, bool(data.bSet)
        self.calls.append((app, feature, write))
        assert app is None or len(app) == data.ApplicationNameLength
        if not app:
            if write:
                self.global_sets.append(feature)
            return INVALID                       # estas pruebas nunca deben llegar a los ajustes generales
        entry = self.apps.setdefault(app, {"mode": intel.APP_MODE_GLOBAL, "own": {}})
        if feature == intel.FEATURE_GLOBAL_OR_PER_APP:
            if write:
                entry["mode"] = data.Value.EnumType.EnableType
            else:
                data.Value.EnumType.EnableType = entry["mode"]
            return OK
        if feature in self.unsupported:
            return UNSUPPORTED
        if write:
            if self.on_set:
                self.on_set(app, feature)
            if feature in self.reject:
                return INVALID
            if feature in self.silent:
                return OK
            entry["own"][feature] = self._incoming(feature, data)
            return OK
        # Los ajustes propios solo valen si la aplicación está en «por aplicación».
        own = entry["mode"] == intel.APP_MODE_PER_APP and feature in entry["own"]
        self._outgoing(feature, data, entry["own"][feature] if own else self.globals[feature])
        return OK

    @staticmethod
    def _block(data):
        return ctypes.cast(data.pCustomValue, ctypes.POINTER(intel._EnduranceGaming)).contents

    def _incoming(self, feature, data):
        if feature == intel.FEATURE_FRAME_LIMIT:
            return {"enabled": bool(data.Value.IntType.Enable), "raw": int(data.Value.IntType.Value)}
        if feature == intel.FEATURE_ENDURANCE_GAMING:
            block = self._block(data)
            return {"control": int(block.EGControl), "mode": int(block.EGMode)}
        return int(data.Value.EnumType.EnableType)

    def _outgoing(self, feature, data, value):
        if feature == intel.FEATURE_FRAME_LIMIT:
            data.Value.IntType.Enable, data.Value.IntType.Value = value["enabled"], value["raw"]
        elif feature == intel.FEATURE_ENDURANCE_GAMING:
            block = self._block(data)
            block.EGControl, block.EGMode = value["control"], value["mode"]
        else:
            data.Value.EnumType.EnableType = value

    # ---- para las comprobaciones

    def own(self, app="MyGame-Win64-Shipping.exe"):
        return dict(self.apps.get(app.encode(), {}).get("own", {}))

    def mode(self, app="MyGame-Win64-Shipping.exe"):
        return self.apps.get(app.encode(), {}).get("mode", intel.APP_MODE_GLOBAL)


class FakeAdlx:
    """nexus-amd.exe de mentira: una gráfica AMD con sus ajustes de toda la tarjeta."""

    EXCLUSIVE = {"anti_lag": ("chill",), "boost": ("chill",), "chill": ("anti_lag", "boost")}

    def __init__(self, available=True, reason="no_library"):
        self.available, self.reason = available, reason
        self.state = {"anti_lag": 0, "chill": 0, "chill_min_fps": 70, "chill_max_fps": 144, "boost": 0, "vsync": 1,
                      "frame_limit": 0, "frame_limit_fps": 60, "enhanced_sync": 0, "sharpening": 0,
                      "anisotropic": 0, "anisotropic_level": 2, "tessellation_mode": 0, "tessellation_level": 64,
                      "afmf": 0}
        self.unsupported: set[str] = {"afmf"}    # grupos que esta tarjeta no admite
        self.reject: set[str] = set()            # el controlador devuelve error
        self.silent: set[str] = set()            # dice que sí, pero no cambia nada
        self.dead = False                        # la pieza deja de responder
        self.runs: list[list[dict]] = []         # cada ejecución de la pieza, con sus peticiones
        self.sets: list[tuple[str, int]] = []
        self.on_set = None

    def _block(self, group):
        s = self.state
        if group in self.unsupported:
            return {"supported": False}
        return {
            "anti_lag": {"supported": True, "enabled": bool(s["anti_lag"])},
            "chill": {"supported": True, "enabled": bool(s["chill"]), "min_fps": s["chill_min_fps"],
                      "max_fps": s["chill_max_fps"], "range": [30, 300, 1]},
            "boost": {"supported": True, "enabled": bool(s["boost"])},
            "vsync": {"supported": True, "mode": s["vsync"]},
            "frame_limit": {"supported": True, "enabled": bool(s["frame_limit"]), "fps": s["frame_limit_fps"],
                            "range": [15, 500, 1]},
            "enhanced_sync": {"supported": True, "enabled": bool(s["enhanced_sync"])},
            "sharpening": {"supported": True, "enabled": bool(s["sharpening"])},
            "anisotropic": {"supported": True, "enabled": bool(s["anisotropic"]), "level": s["anisotropic_level"]},
            "tessellation": {"supported": True, "mode": s["tessellation_mode"], "level": s["tessellation_level"]},
            "afmf": {"supported": True, "enabled": bool(s["afmf"])},
        }[group]

    def __call__(self, requests):
        self.runs.append(list(requests))
        if self.dead:
            raise DriverError("El controlador de AMD dejó de responder, código 3221225477")
        replies = []
        for request in requests:
            op = request.get("op")
            if not self.available:
                replies.append({"ok": op != "set", "op": op, "available": False, "reason": self.reason, "code": 0,
                                **({"error": self.reason} if op == "set" else {})})
            elif op == "info":
                replies.append({"ok": True, "op": "info", "available": True, "adlx": "2.0.0.125", "gpus": [
                    {"index": 0, "selected": True, "name": "AMD Radeon RX 7800 XT", "type": "discrete", "vram_mb": 16384}]})
            elif op == "read":
                groups = ("anti_lag", "chill", "boost", "vsync", "frame_limit", "enhanced_sync", "sharpening",
                          "anisotropic", "tessellation", "afmf")
                replies.append({"ok": True, "op": "read", "available": True, "adlx": "2.0.0.125",
                                "gpu": "AMD Radeon RX 7800 XT", "settings": {g: self._block(g) for g in groups}})
            else:
                replies.append(self._set(request["key"], request["value"]))
        return replies

    def _set(self, key, value):
        self.sets.append((key, value))
        if self.on_set:
            self.on_set(key, value)
        base = {"op": "set", "key": key, "value": value}
        if key not in self.state:
            return {**base, "ok": False, "error": "unknown_key", "code": 0}
        group = key.split("_")[0] if key.startswith(("chill", "frame", "anisotropic", "tessellation")) else key
        group = {"frame": "frame_limit", "anti": "anti_lag"}.get(group, group)
        if group in self.unsupported:
            return {**base, "ok": False, "error": "not_supported", "code": 0}
        if key in self.reject:
            return {**base, "ok": False, "error": "adlx", "code": 3}
        if key in self.silent:
            return {**base, "ok": True, "code": 0}
        self.state[key] = value
        if value == 1:                           # lo que ADLX apaga solo al activar algo incompatible
            for other in self.EXCLUSIVE.get(key, ()):
                self.state[other] = 0
        return {**base, "ok": True, "code": 0}
