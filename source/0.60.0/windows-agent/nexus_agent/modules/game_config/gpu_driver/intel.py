"""Ajustes del controlador Intel por juego, con IGCL (Intel Graphics Control Library, licencia MIT).

`ControlLib.dll` viene con el controlador de Intel (la guía de IGCL pide no incluirla en la
aplicación): NEXUS la carga de System32 si está. Funciona en las Arc y en los procesadores Alder
Lake-P y posteriores; en lo demás, `available: False` con el motivo.

Estructuras, enumeraciones y valores: de `igcl_api.h`, repositorio oficial
intel/drivers.gpu.control-library, commit 1db55c364b15649427a71a05d950ab9c1eaf9a07. El orden de las
llamadas (ctlInit → ctlEnumerateDevices → ctlGetSet3DFeature) y el tamaño y la versión de cada
estructura son los de sus ejemplos oficiales en ese mismo commit
(Samples/3D_Feature_Samples/3D_Feature_Sample_App.cpp y Samples/Telemetry_Samples/
Sample_TelemetryAPP.cpp). Nada está escrito de memoria.

NEXUS solo cambia los ajustes PROPIOS del juego (`ApplicationName` = el nombre del .exe, sin ruta) y
nunca los generales (`ApplicationName` vacío). Según ese ejemplo, los ajustes propios de una
aplicación solo valen si esa aplicación está en «ajustes por aplicación»
(`CTL_3D_FEATURE_GLOBAL_OR_PER_APP` = `PER_APP`): NEXUS lo pone así al escribir y lo devuelve a como
estaba al restaurar el último ajuste.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading

from .base import GAME, INTEL, DriverError, GpuDriver, setting_row

LIBRARY = "ControlLib.dll"
CTL_RESULT_SUCCESS = 0x00000000
# CTL_MAKE_VERSION(CTL_IMPL_MAJOR_VERSION = 1, CTL_IMPL_MINOR_VERSION = 1) = (mayor << 16) | menor
CTL_IMPL_VERSION = (1 << 16) | 1
INTEL_VENDOR_ID = 0x8086
DEVICE_TYPE_GRAPHICS = 1                       # CTL_DEVICE_TYPE_GRAPHICS
ADAPTER_INTEGRATED = 1                         # CTL_ADAPTER_PROPERTIES_FLAG_INTEGRATED = CTL_BIT(0)
PROPERTIES_VERSION = 2                         # como el ejemplo de telemetría (LUID, BDF)
MAX_APP_NAME = 127                             # ApplicationNameLength es int8_t

# ctl_property_value_type_t
VALUE_BOOL, VALUE_FLOAT, VALUE_INT32, VALUE_UINT32, VALUE_ENUM, VALUE_CUSTOM = 0, 1, 2, 3, 4, 5
# ctl_3d_feature_t (solo las que usa NEXUS)
FEATURE_ENDURANCE_GAMING = 1
FEATURE_FRAME_LIMIT = 2
FEATURE_ANISOTROPIC = 3
FEATURE_GAMING_FLIP_MODES = 9
FEATURE_GLOBAL_OR_PER_APP = 15
FEATURE_LOW_LATENCY = 16
# ctl_3d_global_or_per_app_types_t
APP_MODE_NONE, APP_MODE_PER_APP, APP_MODE_GLOBAL = 0, 1, 2
# ctl_3d_endurance_gaming_control_t / ctl_3d_endurance_gaming_mode_t
EG_OFF, EG_ON, EG_AUTO = 0, 1, 2
EG_MODE_BETTER_PERFORMANCE = 0
# ctl_3d_low_latency_types_t
LATENCY_OFF, LATENCY_ON, LATENCY_BOOST = 0, 1, 2
# ctl_gaming_flip_mode_flag_t (CTL_BIT(0)…CTL_BIT(5)); el bit 6, «sin filtrar por aplicación», no se ofrece
FLIP_APP_DEFAULT, FLIP_VSYNC_OFF, FLIP_VSYNC_ON, FLIP_SMOOTH_SYNC, FLIP_SPEED_FRAME, FLIP_CAPPED_FPS = 1, 2, 4, 8, 16, 32
# ctl_3d_anisotropic_types_t
ANISO_APP = 0

# ctl_result_t: los que pueden salir aquí, con un texto que se entienda.
RESULTS = {
    0x40000001: "resultado sin iniciar", 0x40000002: "ya estaba iniciada", 0x40000003: "el controlador se reinició",
    0x40000006: "permisos insuficientes", 0x40000007: "recurso no disponible", 0x40000008: "biblioteca sin iniciar",
    0x40000009: "versión no admitida", 0x4000000A: "esta gráfica no admite el ajuste", 0x4000000B: "valor no válido",
    0x40000014: "dato no encontrado", 0x40000015: "función sin implementar", 0x40000017: "fallo del controlador",
    0x40000020: "plataforma no admitida", 0x40000022: "valor de lista no válido", 0x40000026: "no se pudo cargar",
    0x40010002: "aplicación no admitida",
}
RESET_ON = (0x40000003, 0x40000008)            # tras esto hay que volver a iniciar la biblioteca

FPS_MIN, FPS_MAX = 20, 1000                    # si el controlador no dice su rango (como en NVIDIA)

# Lo único que NEXUS puede cambiar en el controlador de Intel: ajuste -> valores admitidos.
SETTINGS = {
    "frame_limit": {"label": "Límite de FPS", "category": "Límite de FPS", "feature": FEATURE_FRAME_LIMIT,
                    "type": VALUE_INT32},
    "low_latency": {"label": "Modo de baja latencia", "category": "Latencia", "feature": FEATURE_LOW_LATENCY,
                    "type": VALUE_ENUM,
                    "values": {LATENCY_OFF: "Desactivado", LATENCY_ON: "Activado",
                               LATENCY_BOOST: "Activado con refuerzo"}},
    "sync_mode": {"label": "Sincronización de la imagen", "category": "Sincronización vertical",
                  "feature": FEATURE_GAMING_FLIP_MODES, "type": VALUE_ENUM,
                  "values": {FLIP_APP_DEFAULT: "La decide el juego", FLIP_VSYNC_OFF: "Sincronización vertical desactivada",
                             FLIP_VSYNC_ON: "Sincronización vertical activada", FLIP_SMOOTH_SYNC: "Smooth Sync",
                             FLIP_SPEED_FRAME: "Speed Frame", FLIP_CAPPED_FPS: "Limitada a los Hz de la pantalla"}},
    # Es de ahorro de batería: NEXUS solo lo apaga o lo deja en automático; «Activado» se lee, no se pone.
    "endurance_gaming": {"label": "Endurance Gaming", "category": "Energía",
                         "feature": FEATURE_ENDURANCE_GAMING, "type": VALUE_CUSTOM,
                         "values": {EG_OFF: "Desactivado", EG_ON: "Activado", EG_AUTO: "Automático"},
                         "write_values": (EG_OFF, EG_AUTO)},
    "anisotropic": {"label": "Filtrado anisótropo", "category": "Texturas", "feature": FEATURE_ANISOTROPIC,
                    "type": VALUE_ENUM,
                    "values": {ANISO_APP: "Lo decide el juego", 2: "2x", 4: "4x", 8: "8x", 16: "16x"}},
}
APP_MODES = {APP_MODE_NONE: "sin elegir", APP_MODE_PER_APP: "ajustes propios del juego",
             APP_MODE_GLOBAL: "ajustes generales"}


# ---------------------------------------------------------------- estructuras (igcl_api.h)


class _ApplicationId(ctypes.Structure):            # ctl_application_id_t
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_uint8 * 8)]


class _InitArgs(ctypes.Structure):                 # ctl_init_args_t
    _fields_ = [("Size", ctypes.c_uint32), ("Version", ctypes.c_uint8), ("AppVersion", ctypes.c_uint32),
                ("flags", ctypes.c_uint32), ("SupportedVersion", ctypes.c_uint32),
                ("ApplicationUID", _ApplicationId)]


class _FirmwareVersion(ctypes.Structure):          # ctl_firmware_version_t
    _fields_ = [("major_version", ctypes.c_uint64), ("minor_version", ctypes.c_uint64),
                ("build_number", ctypes.c_uint64)]


class _AdapterBdf(ctypes.Structure):               # ctl_adapter_bdf_t
    _fields_ = [("bus", ctypes.c_uint8), ("device", ctypes.c_uint8), ("function", ctypes.c_uint8)]


class _DeviceProperties(ctypes.Structure):         # ctl_device_adapter_properties_t
    _fields_ = [("Size", ctypes.c_uint32), ("Version", ctypes.c_uint8), ("pDeviceID", ctypes.c_void_p),
                ("device_id_size", ctypes.c_uint32), ("device_type", ctypes.c_int),
                ("supported_subfunction_flags", ctypes.c_uint32), ("driver_version", ctypes.c_uint64),
                ("firmware_version", _FirmwareVersion), ("pci_vendor_id", ctypes.c_uint32),
                ("pci_device_id", ctypes.c_uint32), ("rev_id", ctypes.c_uint32),
                ("num_eus_per_sub_slice", ctypes.c_uint32), ("num_sub_slices_per_slice", ctypes.c_uint32),
                ("num_slices", ctypes.c_uint32), ("name", ctypes.c_char * 100),      # CTL_MAX_DEVICE_NAME_LEN
                ("graphics_adapter_properties", ctypes.c_uint32), ("Frequency", ctypes.c_uint32),
                ("pci_subsys_id", ctypes.c_uint16), ("pci_subsys_vendor_id", ctypes.c_uint16),
                ("adapter_bdf", _AdapterBdf), ("num_xe_cores", ctypes.c_uint32),
                ("reserved", ctypes.c_char * 108)]                                   # CTL_MAX_RESERVED_SIZE


class _PropBool(ctypes.Structure):                 # ctl_property_boolean_t
    _fields_ = [("Enable", ctypes.c_bool)]


class _PropFloat(ctypes.Structure):                # ctl_property_float_t
    _fields_ = [("Enable", ctypes.c_bool), ("Value", ctypes.c_float)]


class _PropInt(ctypes.Structure):                  # ctl_property_int_t
    _fields_ = [("Enable", ctypes.c_bool), ("Value", ctypes.c_int32)]


class _PropEnum(ctypes.Structure):                 # ctl_property_enum_t
    _fields_ = [("EnableType", ctypes.c_uint32)]


class _PropUint(ctypes.Structure):                 # ctl_property_uint_t
    _fields_ = [("Enable", ctypes.c_bool), ("Value", ctypes.c_uint32)]


class _Property(ctypes.Union):                     # ctl_property_t
    _fields_ = [("BoolType", _PropBool), ("FloatType", _PropFloat), ("IntType", _PropInt),
                ("EnumType", _PropEnum), ("UIntType", _PropUint)]


class _FeatureGetSet(ctypes.Structure):            # ctl_3d_feature_getset_t
    _fields_ = [("Size", ctypes.c_uint32), ("Version", ctypes.c_uint8), ("FeatureType", ctypes.c_int),
                ("ApplicationName", ctypes.c_char_p), ("ApplicationNameLength", ctypes.c_int8),
                ("bSet", ctypes.c_bool), ("ValueType", ctypes.c_int), ("Value", _Property),
                ("CustomValueSize", ctypes.c_int32), ("pCustomValue", ctypes.c_void_p)]


class _EnduranceGaming(ctypes.Structure):          # ctl_endurance_gaming_t
    _fields_ = [("EGControl", ctypes.c_int), ("EGMode", ctypes.c_int)]


class _RangeFloat(ctypes.Structure):               # ctl_property_range_info_t
    _fields_ = [("min_possible_value", ctypes.c_float), ("max_possible_value", ctypes.c_float),
                ("step_size", ctypes.c_float), ("default_value", ctypes.c_float)]


class _RangeInt(ctypes.Structure):                 # ctl_property_range_info_int_t
    _fields_ = [("min_possible_value", ctypes.c_int32), ("max_possible_value", ctypes.c_int32),
                ("step_size", ctypes.c_int32), ("default_value", ctypes.c_int32)]


class _RangeUint(ctypes.Structure):                # ctl_property_range_info_uint_t
    _fields_ = [("min_possible_value", ctypes.c_uint32), ("max_possible_value", ctypes.c_uint32),
                ("step_size", ctypes.c_uint32), ("default_value", ctypes.c_uint32)]


class _InfoBool(ctypes.Structure):                 # ctl_property_info_boolean_t
    _fields_ = [("DefaultState", ctypes.c_bool)]


class _InfoFloat(ctypes.Structure):                # ctl_property_info_float_t
    _fields_ = [("DefaultEnable", ctypes.c_bool), ("RangeInfo", _RangeFloat)]


class _InfoInt(ctypes.Structure):                  # ctl_property_info_int_t
    _fields_ = [("DefaultEnable", ctypes.c_bool), ("RangeInfo", _RangeInt)]


class _InfoEnum(ctypes.Structure):                 # ctl_property_info_enum_t
    _fields_ = [("SupportedTypes", ctypes.c_uint64), ("DefaultType", ctypes.c_uint32)]


class _InfoUint(ctypes.Structure):                 # ctl_property_info_uint_t
    _fields_ = [("DefaultEnable", ctypes.c_bool), ("RangeInfo", _RangeUint)]


class _PropertyInfo(ctypes.Union):                 # ctl_property_info_t
    _fields_ = [("BoolType", _InfoBool), ("FloatType", _InfoFloat), ("IntType", _InfoInt),
                ("EnumType", _InfoEnum), ("UIntType", _InfoUint)]


class _FeatureDetails(ctypes.Structure):           # ctl_3d_feature_details_t
    _fields_ = [("FeatureType", ctypes.c_int), ("ValueType", ctypes.c_int), ("Value", _PropertyInfo),
                ("CustomValueSize", ctypes.c_int32), ("pCustomValue", ctypes.c_void_p),
                ("PerAppSupport", ctypes.c_bool), ("ConflictingFeatures", ctypes.c_int64),
                ("FeatureMiscSupport", ctypes.c_int16), ("Reserved", ctypes.c_int16),
                ("Reserved1", ctypes.c_int16), ("Reserved2", ctypes.c_int16)]


class _FeatureCaps(ctypes.Structure):              # ctl_3d_feature_caps_t
    _fields_ = [("Size", ctypes.c_uint32), ("Version", ctypes.c_uint8), ("NumSupportedFeatures", ctypes.c_uint32),
                ("pFeatureDetails", ctypes.POINTER(_FeatureDetails))]


def result_text(code: int) -> str:
    code &= 0xFFFFFFFF
    return f"{RESULTS.get(code, 'error')}, código 0x{code:08X}"


def _prototypes(lib):
    """Firmas de las seis funciones que usa NEXUS (todas devuelven ctl_result_t)."""
    handle = ctypes.c_void_p
    lib.ctlInit.argtypes = [ctypes.POINTER(_InitArgs), ctypes.POINTER(handle)]
    lib.ctlClose.argtypes = [handle]
    lib.ctlEnumerateDevices.argtypes = [handle, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(handle)]
    lib.ctlGetDeviceProperties.argtypes = [handle, ctypes.POINTER(_DeviceProperties)]
    lib.ctlGetSupported3DCapabilities.argtypes = [handle, ctypes.POINTER(_FeatureCaps)]
    lib.ctlGetSet3DFeature.argtypes = [handle, ctypes.POINTER(_FeatureGetSet)]
    for name in ("ctlInit", "ctlClose", "ctlEnumerateDevices", "ctlGetDeviceProperties",
                 "ctlGetSupported3DCapabilities", "ctlGetSet3DFeature"):
        getattr(lib, name).restype = ctypes.c_uint32
    return lib


class IntelDriver(GpuDriver):
    """Ajustes 3D por aplicación del controlador de Intel."""

    vendor, scope = INTEL, GAME
    settings = SETTINGS

    def __init__(self, library=None) -> None:
        self._lock = threading.RLock()
        self._lib = library          # las pruebas inyectan una biblioteca de mentira
        self._injected = library is not None
        self._api = None             # ctl_api_handle_t
        self._device = None          # ctl_device_adapter_handle_t de la tarjeta elegida
        self._card: dict = {}
        self._fps_limits = (FPS_MIN, FPS_MAX)
        self.version: str | None = None
        self.error = ""

    # ---- biblioteca y tarjeta

    def _reset(self) -> None:
        if self._api is not None and self._lib is not None:
            try:
                self._lib.ctlClose(self._api)
            except Exception:
                pass
        self._api = self._device = None
        self._card = {}
        if not self._injected:
            self._lib = None

    def close(self) -> None:
        with self._lock:
            self._reset()

    def _load(self) -> bool:
        if self._device is not None:
            return True
        if self._lib is None:
            if sys.platform != "win32":
                self.error = "Solo disponible en Windows"
                return False
            path = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", LIBRARY)
            if not os.path.isfile(path):
                self.error = "No hay controlador de Intel con IGCL (ControlLib.dll) en este equipo"
                return False
            try:
                self._lib = _prototypes(ctypes.CDLL(path))
            except (OSError, AttributeError) as exc:
                self._lib = None
                self.error = f"IGCL no disponible: {exc}"
                return False
        try:
            return self._open()
        except (OSError, ValueError, ctypes.ArgumentError) as exc:
            self._reset()
            self.error = f"IGCL no disponible: {exc}"
            return False

    def _open(self) -> bool:
        args = _InitArgs()
        args.Size, args.Version = ctypes.sizeof(args), 0
        args.AppVersion, args.flags = CTL_IMPL_VERSION, 0          # ApplicationUID a cero: el identificador por defecto
        api = ctypes.c_void_p()
        status = self._lib.ctlInit(ctypes.byref(args), ctypes.byref(api))
        if status != CTL_RESULT_SUCCESS or not api.value:
            self.error = f"IGCL no se inició: {result_text(status)}"
            return False
        self._api = api
        self.version = f"{args.SupportedVersion >> 16}.{args.SupportedVersion & 0xFFFF}"
        count = ctypes.c_uint32(0)
        status = self._lib.ctlEnumerateDevices(api, ctypes.byref(count), None)
        if status != CTL_RESULT_SUCCESS or not count.value:
            self._reset()
            self.error = ("IGCL no encontró ninguna gráfica Intel" if status == CTL_RESULT_SUCCESS
                          else f"IGCL no pudo listar las gráficas: {result_text(status)}")
            return False
        devices = (ctypes.c_void_p * count.value)()
        status = self._lib.ctlEnumerateDevices(api, ctypes.byref(count), devices)
        if status != CTL_RESULT_SUCCESS:
            self._reset()
            self.error = f"IGCL no pudo listar las gráficas: {result_text(status)}"
            return False
        chosen = None
        for index in range(min(count.value, len(devices))):
            if not devices[index]:
                continue
            luid = (ctypes.c_ubyte * 8)()                           # sizeof(LUID), como en el ejemplo oficial
            props = _DeviceProperties()
            props.Size, props.Version = ctypes.sizeof(props), PROPERTIES_VERSION
            props.pDeviceID, props.device_id_size = ctypes.cast(luid, ctypes.c_void_p), ctypes.sizeof(luid)
            if self._lib.ctlGetDeviceProperties(ctypes.c_void_p(devices[index]), ctypes.byref(props)) != CTL_RESULT_SUCCESS:
                continue
            if props.device_type != DEVICE_TYPE_GRAPHICS or props.pci_vendor_id != INTEL_VENDOR_ID:
                continue
            card = {"name": props.name.decode("utf-8", errors="replace").strip(),
                    "integrated": bool(props.graphics_adapter_properties & ADAPTER_INTEGRATED),
                    "driver_version_raw": f"0x{int(props.driver_version):016X}"}
            if chosen is None or (chosen[1]["integrated"] and not card["integrated"]):   # la dedicada, si hay
                chosen = (devices[index], card)
        if chosen is None:
            self._reset()
            self.error = "IGCL no encontró ninguna gráfica Intel"
            return False
        self._device, self._card = ctypes.c_void_p(chosen[0]), chosen[1]
        self.error = ""
        return True

    def info(self) -> dict:
        with self._lock:
            available = self._load()
            return {"vendor": INTEL, "scope": GAME, "library": LIBRARY, "available": available,
                    "version": self.version if available else None, "error": None if available else self.error,
                    "gpu": self._card.get("name"), "integrated": self._card.get("integrated"),
                    "driver_version_raw": self._card.get("driver_version_raw")}

    # ---- una función 3D de una aplicación

    @staticmethod
    def _app(executables: list[str]) -> bytes:
        """El nombre del ejecutable, sin ruta. Nunca vacío: vacío serían los ajustes generales."""
        name = os.path.basename(str(executables[0]).replace("\\", "/")) if executables else ""
        if not name:
            raise DriverError("No se identificó el ejecutable del juego")
        try:
            encoded = name.encode("ascii")
        except UnicodeEncodeError:
            raise DriverError("El nombre del ejecutable tiene caracteres que el controlador de Intel no admite")
        if len(encoded) > MAX_APP_NAME:
            raise DriverError("El nombre del ejecutable es demasiado largo para el controlador de Intel")
        return encoded

    def _call(self, app: bytes, feature: int, value_type: int, fill=None, custom=None) -> tuple[int, _FeatureGetSet]:
        """Una llamada a ctlGetSet3DFeature para `app`. `fill` prepara una escritura; sin él, lee."""
        if not app:
            raise DriverError("NEXUS no cambia ni consulta aquí los ajustes generales de Intel")
        request = _FeatureGetSet()
        request.Size, request.Version = ctypes.sizeof(request), 0
        request.FeatureType, request.ValueType = feature, value_type
        request.ApplicationName, request.ApplicationNameLength = app, len(app)
        request.bSet = fill is not None
        if custom is not None:
            request.CustomValueSize = ctypes.sizeof(custom)
            request.pCustomValue = ctypes.cast(ctypes.pointer(custom), ctypes.c_void_p)
        if fill is not None:
            fill(request)
        status = self._lib.ctlGetSet3DFeature(self._device, ctypes.byref(request)) & 0xFFFFFFFF
        if status in RESET_ON:
            self._reset()
        return status, request

    def _get(self, app: bytes, key: str) -> dict:
        """Cómo está un ajuste para esa aplicación, con todo lo necesario para dejarlo igual."""
        spec = SETTINGS[key]
        if spec["type"] == VALUE_CUSTOM:                 # Endurance Gaming: estructura propia
            block = _EnduranceGaming()
            status, _ = self._call(app, spec["feature"], VALUE_CUSTOM, custom=block)
            if status != CTL_RESULT_SUCCESS:
                return {"found": False, "detail": result_text(status)}
            return {"found": True, "value": int(block.EGControl), "mode": int(block.EGMode)}
        status, reply = self._call(app, spec["feature"], spec["type"])
        if status != CTL_RESULT_SUCCESS:
            return {"found": False, "detail": result_text(status)}
        if spec["type"] == VALUE_INT32:                  # límite de FPS: apagado es 0 para NEXUS
            enabled, raw = bool(reply.Value.IntType.Enable), int(reply.Value.IntType.Value)
            return {"found": True, "value": raw if enabled else 0, "enabled": enabled, "raw": raw}
        return {"found": True, "value": int(reply.Value.EnumType.EnableType)}

    def _put(self, app: bytes, key: str, state: dict) -> int:
        """Escribe un estado completo (el nuevo o el anterior) en los ajustes propios de la aplicación."""
        spec = SETTINGS[key]
        if spec["type"] == VALUE_CUSTOM:
            block = _EnduranceGaming()
            block.EGControl, block.EGMode = int(state["value"]), int(state.get("mode", EG_MODE_BETTER_PERFORMANCE))
            return self._call(app, spec["feature"], VALUE_CUSTOM, fill=lambda request: None, custom=block)[0]
        if spec["type"] == VALUE_INT32:
            def fill(request):
                request.Value.IntType.Enable = bool(state["enabled"])
                request.Value.IntType.Value = int(state["raw"])
            return self._call(app, spec["feature"], VALUE_INT32, fill=fill)[0]

        def fill(request):
            request.Value.EnumType.EnableType = int(state["value"])
        return self._call(app, spec["feature"], VALUE_ENUM, fill=fill)[0]

    def _app_mode(self, app: bytes) -> int | None:
        status, reply = self._call(app, FEATURE_GLOBAL_OR_PER_APP, VALUE_ENUM)
        return int(reply.Value.EnumType.EnableType) if status == CTL_RESULT_SUCCESS else None

    def _set_app_mode(self, app: bytes, mode: int) -> int:
        def fill(request):
            request.Value.EnumType.EnableType = mode
        return self._call(app, FEATURE_GLOBAL_OR_PER_APP, VALUE_ENUM, fill=fill)[0]

    def _caps(self) -> dict | None:
        """Qué funciones 3D admite la tarjeta: {función: {"per_app", "range"}}. None si no se pudo preguntar."""
        caps = _FeatureCaps()
        caps.Size, caps.Version = ctypes.sizeof(caps), 0
        if self._lib.ctlGetSupported3DCapabilities(self._device, ctypes.byref(caps)) != CTL_RESULT_SUCCESS:
            return None
        count = int(caps.NumSupportedFeatures)
        if not 0 < count <= 256:
            return None
        details = (_FeatureDetails * count)()            # a cero, como el memset del ejemplo
        caps.pFeatureDetails = ctypes.cast(details, ctypes.POINTER(_FeatureDetails))
        if self._lib.ctlGetSupported3DCapabilities(self._device, ctypes.byref(caps)) != CTL_RESULT_SUCCESS:
            return None
        found = {}
        for item in details[: min(count, int(caps.NumSupportedFeatures))]:
            limits = None
            if item.ValueType == VALUE_INT32:
                info = item.Value.IntType.RangeInfo
                if info.max_possible_value > info.min_possible_value >= 0:
                    limits = (int(info.min_possible_value), int(info.max_possible_value))
            found[int(item.FeatureType)] = {"per_app": bool(item.PerAppSupport), "range": limits}
        return found

    # ---- contrato común

    @staticmethod
    def _text(key: str, value) -> str:
        if value is None:
            return "Sin dato"
        if key == "frame_limit":
            return "Sin límite" if value == 0 else f"{value} FPS"
        return SETTINGS[key]["values"].get(value, f"valor {value}")

    def describe(self, key: str, value) -> str:
        return self._text(key, value) if key in SETTINGS else str(value)

    def _limits(self, caps: dict | None) -> tuple[int, int]:
        limits = ((caps or {}).get(FEATURE_FRAME_LIMIT) or {}).get("range")
        return limits or (FPS_MIN, FPS_MAX)

    def allowed(self, key: str, value) -> bool:
        spec = SETTINGS.get(key)
        if spec is None or isinstance(value, bool) or not isinstance(value, int):
            return False
        if key == "frame_limit":
            low, high = self._fps_limits
            return value == 0 or low <= value <= high
        return value in spec.get("write_values", spec["values"])

    def _guarded(self, work):
        """Un fallo dentro de la biblioteca de Intel no tumba al agente: se cierra y se dice."""
        try:
            return work()
        except (OSError, ValueError, ctypes.ArgumentError) as exc:
            self._reset()
            self.error = f"IGCL falló: {exc}"
            raise DriverError(self.error)

    def read(self, executables: list[str]) -> dict:
        try:
            return self._guarded(lambda: self._read(executables))
        except DriverError as exc:
            return {"available": False, "reason": str(exc)}

    def _read(self, executables: list[str]) -> dict:
        with self._lock:
            if not self._load():
                return {"available": False, "reason": self.error}
            app = self._app(executables)
            caps = self._caps()
            self._fps_limits = self._limits(caps)
            mode = self._app_mode(app)
            own = mode == APP_MODE_PER_APP
            rows = []
            for key, spec in SETTINGS.items():
                cap = None if caps is None else caps.get(spec["feature"])
                offered = caps is None or cap is not None          # sin lista de capacidades se intenta leer
                state = self._get(app, key) if offered else {"found": False, "detail": ""}
                if not state["found"]:
                    rows.append(setting_row(key, spec, text="No lo admite esta gráfica",
                                            detail=state.get("detail", "")))
                    continue
                per_app = cap is None or cap["per_app"]
                row = setting_row(
                    key, spec, value=state["value"], text=self._text(key, state["value"]), supported=True,
                    writable=per_app, source=APP_MODES[APP_MODE_PER_APP] if own else APP_MODES[APP_MODE_GLOBAL],
                    set_by_user=own)
                if key == "frame_limit":
                    low, high = self._fps_limits
                    row["range"] = {"min": low, "max": high, "off": 0, "unit": "FPS"}
                else:
                    row["options"] = [[value, text] for value, text in spec["values"].items()
                                      if value in spec.get("write_values", spec["values"])]
                if not per_app:
                    row["detail"] = "El controlador solo lo ofrece para todos los juegos a la vez: NEXUS no lo cambia."
                rows.append(row)
            return {"available": True, "gpu": self._card.get("name"), "integrated": self._card.get("integrated"),
                    "library_version": self.version, "application": app.decode("ascii"),
                    "has_own_profile": own, "app_mode": mode,
                    "profile_name": APP_MODES.get(mode, "sin dato") if mode is not None else "sin dato",
                    "settings": rows}

    def _ready(self, executables: list[str]) -> bytes:
        if not self._load():
            raise DriverError(self.error)
        return self._app(executables)

    def snapshot(self, executables: list[str], key: str) -> dict:
        if key not in SETTINGS:
            raise DriverError("Ajuste no admitido")
        with self._lock:
            state = self._guarded(lambda: self._get(self._ready(executables), key))
        if not state["found"]:
            raise DriverError(f"El controlador de Intel no ofrece este ajuste en esta gráfica: {state.get('detail', '')}")
        return state

    def begin(self, executables: list[str]) -> dict | None:
        """Si el juego usa ajustes propios o los generales, para devolverlo a eso al restaurar. Solo lee."""
        def work():
            app = self._ready(executables)
            return {"application": app.decode("ascii"), "app_mode": self._app_mode(app)}
        with self._lock:
            return self._guarded(work)

    def write(self, executables: list[str], key: str, value) -> dict:
        """Cambia UN ajuste propio del juego y comprueba, releyendo, que el controlador lo guardó."""
        if key not in SETTINGS or not self.allowed(key, value):
            raise DriverError("Ajuste o valor no admitido")
        return self._guarded(lambda: self._write(executables, key, value))

    def _write(self, executables: list[str], key: str, value) -> dict:
        with self._lock:
            app = self._ready(executables)
            before = self._get(app, key)
            if not before["found"]:
                raise DriverError(f"El controlador de Intel no ofrece este ajuste en esta gráfica: {before.get('detail', '')}")
            mode = self._app_mode(app)
            if mode is not None and mode != APP_MODE_PER_APP:
                # Los ajustes propios de una aplicación solo valen si está en «por aplicación».
                status = self._set_app_mode(app, APP_MODE_PER_APP)
                if status != CTL_RESULT_SUCCESS:
                    raise DriverError(f"El controlador no dejó usar ajustes propios para este juego: {result_text(status)}")
            wanted = dict(before, value=value)
            if key == "frame_limit":                         # al apagarlo se conserva el número que había
                wanted.update(enabled=value != 0, raw=value if value else before.get("raw", 0))
            status = self._put(app, key, wanted)
            if status != CTL_RESULT_SUCCESS:
                raise DriverError(f"El controlador rechazó el cambio: {result_text(status)}")
            after = self._get(app, key)
        return {"key": key, "application": app.decode("ascii"), "before": before, "after": after,
                "confirmed": bool(after["found"]) and after["value"] == value}

    def restore(self, executables: list[str], key: str, before: dict) -> dict:
        """Deja el ajuste propio del juego exactamente como estaba antes de que NEXUS lo cambiara."""
        if key not in SETTINGS:
            raise DriverError("Ajuste no admitido")
        if not isinstance(before, dict) or not before.get("found"):
            raise DriverError("NEXUS no guardó cómo estaba este ajuste: no lo toca")
        return self._guarded(lambda: self._restore(executables, key, before))

    def _restore(self, executables: list[str], key: str, before: dict) -> dict:
        with self._lock:
            app = self._ready(executables)
            status = self._put(app, key, before)
            if status != CTL_RESULT_SUCCESS:
                raise DriverError(f"El controlador rechazó la restauración: {result_text(status)}")
            after = self._get(app, key)
        same = bool(after["found"]) and all(after.get(name) == before.get(name)
                                            for name in ("value", "enabled", "raw", "mode") if name in before)
        return {"key": key, "after": after, "restored": same}

    def end(self, executables: list[str], state: dict | None) -> list[str]:
        """Tras restaurar el último ajuste: el juego vuelve a usar lo que usaba (los ajustes generales)."""
        mode = (state or {}).get("app_mode")
        if mode is None or mode == APP_MODE_PER_APP:
            return []                                        # ya usaba ajustes propios, o no se pudo saber

        def work():
            app = self._ready(executables)
            for target in dict.fromkeys((mode, APP_MODE_GLOBAL)):   # «sin elegir» equivale a los generales
                if self._set_app_mode(app, target) == CTL_RESULT_SUCCESS and self._app_mode(app) == target:
                    return []
            return ["El controlador de Intel no dejó volver a los ajustes generales para este juego."]
        try:
            with self._lock:
                return self._guarded(work)
        except DriverError as exc:
            return [str(exc)]
