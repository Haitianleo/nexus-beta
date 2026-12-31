"""Perfiles del controlador NVIDIA por aplicación (solo lectura en esta fase).

Usa NVAPI, la API pública de NVIDIA (github.com/NVIDIA/nvapi, licencia MIT):
los identificadores de función salen de `nvapi_interface.h`, las estructuras de
`nvapi.h` y los ajustes de `NvApiDriverSettings.h`. Son las mismas opciones del
Panel de control de NVIDIA; las aplica el controlador, no se toca el juego.

Escribir (fase 2) está limitado a una lista cerrada de ajustes y valores, solo
en perfiles de juego que ya existen, y siempre devuelve lo necesario para dejar
el ajuste exactamente como estaba.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading

from .base import GAME, NVIDIA, DriverError

UNICODE_MAX = 2048        # NVAPI_UNICODE_STRING_MAX
BINARY_MAX = 4096         # NVAPI_BINARY_DATA_MAX
NVAPI_OK = 0
EXECUTABLE_NOT_FOUND = -166
SETTING_NOT_FOUND = -160

_IDS = {
    "Initialize": 0x0150E828, "GetErrorMessage": 0x6C2D048C,
    "DRS_CreateSession": 0x0694D52E, "DRS_DestroySession": 0xDAD9CFF8,
    "DRS_LoadSettings": 0x375DBD6B, "DRS_FindApplicationByName": 0xEEE566B2,
    "DRS_GetProfileInfo": 0x61CD6FD6, "DRS_GetSetting": 0x73BF8338,
    "DRS_GetBaseProfile": 0xDA8466A0, "DRS_GetNumProfiles": 0x1DAE4FBC,
    "DRS_SetSetting": 0x577DD202, "DRS_SaveSettings": 0xFCBC7E14,
    "DRS_DeleteProfileSetting": 0xE4A26362,
}

# Lo único que NEXUS puede escribir en un perfil: ajuste -> valores admitidos.
# Son opciones del Panel de control de NVIDIA; nada de DLSS ni de claves internas.
#
# Los dos últimos (0.40) salen de NvApiDriverSettings.h del repositorio oficial NVIDIA/nvapi, commit
# 51e5aae4bc40c3ccd3fb7d4dfd94256e7bfc496e (10-11-2026):
#   OGL_THREAD_CONTROL_ID = 0x20C1221E («Threaded optimization»): OGL_THREAD_CONTROL_ENABLE = 1,
#     OGL_THREAD_CONTROL_DISABLE = 2, OGL_THREAD_CONTROL_DEFAULT = 0.
#   PS_SHADERDISKCACHE_MAX_SIZE_ID = 0x00AC8497 («Shader disk cache maximum size»):
#     PS_SHADERDISKCACHE_MAX_SIZE_DEFAULT = 0x4000, PS_SHADERDISKCACHE_MAX_SIZE_MAX = 0xffffffff.
#     El header no dice en qué unidad va el tamaño: NEXUS solo ofrece esos dos valores con nombre.
# Ese header no trae ni el «modo de latencia baja» ni el «límite de FPS en segundo plano» del Panel de
# control (solo «Maximum pre-rendered frames», que ya está, e «Idle Application Max FPS Limit», que es
# otra función): no se añaden, porque sus identificadores no están publicados ahí.
THREAD_AUTO, THREAD_ON, THREAD_OFF = 0, 1, 2
SHADER_CACHE_DEFAULT, SHADER_CACHE_UNLIMITED = 0x4000, 0xFFFFFFFF
WRITABLE = {
    "power_mode": {1, 5},                                   # máximo rendimiento / normal
    "vsync": {0x60925292, 0x08416747, 0x47814940, 0x18888888},
    "prerender_limit": {0, 1, 2, 3, 4},
    "texture_filtering": {0xFFFFFFF6, 0, 10, 20},
    "max_frame_rate": set(),                                # 0 (sin límite) o 20-1000, se valida aparte
    "threaded_optimization": {THREAD_AUTO, THREAD_ON, THREAD_OFF},
    "shader_cache_size": {SHADER_CACHE_DEFAULT, SHADER_CACHE_UNLIMITED},
}


class NvidiaError(DriverError):
    pass

UnicodeString = ctypes.c_uint16 * UNICODE_MAX


class _Binary(ctypes.Structure):
    _fields_ = [("valueLength", ctypes.c_uint32), ("valueData", ctypes.c_uint8 * BINARY_MAX)]


class _Value(ctypes.Union):
    _pack_ = 4
    _fields_ = [("u32", ctypes.c_uint32), ("binary", _Binary), ("wsz", UnicodeString),
                ("u64", ctypes.c_uint64), ("f32", ctypes.c_float)]


class Setting(ctypes.Structure):           # NVDRS_SETTING_V1, #pragma pack(4)
    _pack_ = 4
    _fields_ = [("version", ctypes.c_uint32), ("settingName", UnicodeString),
                ("settingId", ctypes.c_uint32), ("settingType", ctypes.c_uint32),
                ("settingLocation", ctypes.c_uint32), ("isCurrentPredefined", ctypes.c_uint32),
                ("isPredefinedValid", ctypes.c_uint32), ("predefined", _Value), ("current", _Value)]


class Application(ctypes.Structure):       # NVDRS_APPLICATION_V4
    _fields_ = [("version", ctypes.c_uint32), ("isPredefined", ctypes.c_uint32),
                ("appName", UnicodeString), ("userFriendlyName", UnicodeString),
                ("launcher", UnicodeString), ("fileInFolder", UnicodeString),
                ("flags", ctypes.c_uint32), ("commandLine", UnicodeString)]


class Profile(ctypes.Structure):           # NVDRS_PROFILE_V1
    _fields_ = [("version", ctypes.c_uint32), ("profileName", UnicodeString),
                ("gpuSupport", ctypes.c_uint32), ("isPredefined", ctypes.c_uint32),
                ("numOfApps", ctypes.c_uint32), ("numOfSettings", ctypes.c_uint32)]


def _version(struct, number: int) -> int:  # MAKE_NVAPI_VERSION
    return ctypes.sizeof(struct) | (number << 16)


LOCATIONS = {0: "perfil del juego", 1: "perfil global", 2: "perfil base", 3: "valor por defecto"}

# Ajustes que NEXUS consulta: los del Panel de control de NVIDIA que afectan al rendimiento.
SETTINGS = [
    {"id": 0x1057EB71, "key": "power_mode", "label": "Modo de control de energía", "category": "Energía",
     "values": {0: "Adaptable", 1: "Máximo rendimiento", 2: "Controlado por el controlador",
                3: "Rendimiento constante", 4: "Ahorro máximo", 5: "Normal (óptimo)"}},
    {"id": 0x10835002, "key": "max_frame_rate", "label": "Velocidad de fotogramas máxima", "category": "Límite de FPS",
     "values": {0: "Sin límite"}, "unit": "FPS"},
    {"id": 0x00A879CF, "key": "vsync", "label": "Sincronización vertical", "category": "Sincronización vertical",
     "values": {0x60925292: "La decide el juego", 0x08416747: "Desactivada", 0x47814940: "Activada",
                0x32610244: "Mitad de la frecuencia", 0x18888888: "Rápida"}},
    {"id": 0x007BA09E, "key": "prerender_limit", "label": "Fotogramas prerrenderizados máximos", "category": "Latencia",
     "values": {0: "Los decide el juego"}, "unit": "fotograma(s)"},
    {"id": 0x00CE2691, "key": "texture_filtering", "label": "Filtrado de texturas: calidad", "category": "Texturas",
     "values": {0xFFFFFFF6: "Alta calidad", 0: "Calidad", 10: "Rendimiento", 20: "Alto rendimiento"}},
    {"id": 0x10D2BB16, "key": "aniso_mode", "label": "Filtrado anisótropo: quién lo decide", "category": "Texturas",
     "values": {0: "El juego", 1: "El controlador", 2: "Mejorar el del juego"}},
    {"id": 0x101E61A9, "key": "aniso_level", "label": "Filtrado anisótropo: nivel", "category": "Texturas",
     "values": {0: "Sin filtrado", 1: "Lineal"}, "unit": "x"},
    {"id": 0x20C1221E, "key": "threaded_optimization", "label": "Optimización multihilo",
     "category": "Optimización multihilo",
     "values": {THREAD_AUTO: "Automática", THREAD_ON: "Activada", THREAD_OFF: "Desactivada"}},
    {"id": 0x00AC8497, "key": "shader_cache_size", "label": "Tamaño de la caché de sombreadores",
     "category": "Caché de sombreadores",
     "values": {SHADER_CACHE_DEFAULT: "Predeterminado del controlador", SHADER_CACHE_UNLIMITED: "Sin límite"}},
]


def _text(buffer) -> str:
    return ctypes.wstring_at(ctypes.addressof(buffer))


class NvidiaProfiles:
    """Sesión de lectura sobre los perfiles del controlador."""

    vendor = NVIDIA          # contrato común de gpu_driver/base.py
    scope = GAME             # el controlador guarda los ajustes en el perfil de cada juego

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._query = None
        self.error = ""

    def _load(self) -> bool:
        if self._query is not None:
            return True
        if sys.platform != "win32":
            self.error = "Solo disponible en Windows"
            return False
        path = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvapi64.dll")
        if not os.path.isfile(path):
            self.error = "No hay controlador NVIDIA en este equipo"
            return False
        try:
            dll = ctypes.WinDLL(path)
            query = dll.nvapi_QueryInterface
            query.restype = ctypes.c_void_p
            query.argtypes = [ctypes.c_uint32]
            self._query = query
            status = self._call("Initialize")
            if status != NVAPI_OK:
                self._query = None
                self.error = f"NVAPI no se inició: {self._message(status)}"
                return False
        except (OSError, AttributeError) as exc:
            self._query = None
            self.error = f"NVAPI no disponible: {exc}"
            return False
        return True

    def _call(self, name: str, *args, argtypes=()) -> int:
        address = self._query(_IDS[name])
        if not address:
            raise OSError(f"el controlador no ofrece {name}")
        return ctypes.CFUNCTYPE(ctypes.c_int, *argtypes)(address)(*args)

    def _message(self, code: int) -> str:
        try:
            buffer = ctypes.create_string_buffer(64)
            self._call("GetErrorMessage", code, buffer, argtypes=(ctypes.c_int, ctypes.c_char_p))
            return buffer.value.decode(errors="replace") or str(code)
        except OSError:
            return str(code)

    def read(self, executables: list[str]) -> dict:
        """Perfil que el controlador aplicaría a estos ejecutables y sus ajustes.

        Nunca escribe. Si ningún ejecutable tiene perfil propio, se informan los
        valores del perfil base, que es lo que el controlador usa para ese juego.
        """
        with self._lock:
            if not self._load():
                return {"available": False, "reason": self.error}
            session = ctypes.c_void_p()
            status = self._call("DRS_CreateSession", ctypes.byref(session),
                                argtypes=(ctypes.POINTER(ctypes.c_void_p),))
            if status != NVAPI_OK:
                return {"available": False, "reason": f"Sin sesión: {self._message(status)}"}
            try:
                status = self._call("DRS_LoadSettings", session, argtypes=(ctypes.c_void_p,))
                if status != NVAPI_OK:
                    return {"available": False, "reason": f"No se cargaron los perfiles: {self._message(status)}"}
                total = ctypes.c_uint32()
                self._call("DRS_GetNumProfiles", session, ctypes.byref(total),
                           argtypes=(ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)))
                profile, matched, app_info = ctypes.c_void_p(), None, None
                for exe in executables:
                    name = UnicodeString()
                    encoded = exe.encode("utf-16-le")[: (UNICODE_MAX - 1) * 2]
                    ctypes.memmove(name, encoded, len(encoded))
                    app = Application()
                    app.version = _version(Application, 4)
                    status = self._call(
                        "DRS_FindApplicationByName", session, name, ctypes.byref(profile), ctypes.byref(app),
                        argtypes=(ctypes.c_void_p, UnicodeString, ctypes.POINTER(ctypes.c_void_p),
                                  ctypes.POINTER(Application)))
                    if status == NVAPI_OK:
                        matched, app_info = exe, app
                        break
                has_own = matched is not None
                if not has_own:
                    status = self._call("DRS_GetBaseProfile", session, ctypes.byref(profile),
                                        argtypes=(ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)))
                    if status != NVAPI_OK:
                        return {"available": False, "reason": f"Sin perfil base: {self._message(status)}"}
                info = Profile()
                info.version = _version(Profile, 1)
                self._call("DRS_GetProfileInfo", session, profile, ctypes.byref(info),
                           argtypes=(ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(Profile)))
                settings = []
                for spec in SETTINGS:
                    setting = Setting()
                    setting.version = _version(Setting, 1)
                    status = self._call(
                        "DRS_GetSetting", session, profile, spec["id"], ctypes.byref(setting),
                        argtypes=(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(Setting)))
                    if status != NVAPI_OK:
                        settings.append({"key": spec["key"], "label": spec["label"], "category": spec["category"],
                                         "value": None,
                                         "text": ("Valor por defecto del controlador" if status == SETTING_NOT_FOUND
                                                  else "Sin dato"),
                                         "source": "valor por defecto" if status == SETTING_NOT_FOUND else None,
                                         "set_by_user": False,
                                         "detail": "" if status == SETTING_NOT_FOUND else self._message(status)})
                        continue
                    value = int(setting.current.u32)
                    text = spec["values"].get(value)
                    if text is None:
                        text = f"{value} {spec['unit']}" if spec.get("unit") else f"0x{value:08X}"
                    settings.append({
                        "key": spec["key"], "label": spec["label"], "category": spec["category"],
                        "value": value, "text": text,
                        "source": (LOCATIONS.get(int(setting.settingLocation), "desconocido") if has_own
                                   else "perfil global"),
                        "set_by_user": not bool(setting.isCurrentPredefined),
                    })
                return {
                    "available": True,
                    "profiles_in_driver": int(total.value),
                    "has_own_profile": has_own,
                    "matched_executable": matched,
                    "profile_name": _text(info.profileName),
                    "predefined_by_nvidia": bool(info.isPredefined) if has_own else None,
                    "application_name": _text(app_info.userFriendlyName) if app_info else None,
                    "settings_in_profile": int(info.numOfSettings),
                    "settings": settings,
                }
            finally:
                self._call("DRS_DestroySession", session, argtypes=(ctypes.c_void_p,))

    # ---- escritura (fase 2)

    def _open(self, executables: list[str]):
        """(sesión, perfil, ejecutable) del perfil PROPIO del juego; error si no lo tiene."""
        if not self._load():
            raise NvidiaError(self.error)
        session = ctypes.c_void_p()
        status = self._call("DRS_CreateSession", ctypes.byref(session), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
        if status != NVAPI_OK:
            raise NvidiaError(f"Sin sesión: {self._message(status)}")
        try:
            status = self._call("DRS_LoadSettings", session, argtypes=(ctypes.c_void_p,))
            if status != NVAPI_OK:
                raise NvidiaError(f"No se cargaron los perfiles: {self._message(status)}")
            profile = ctypes.c_void_p()
            for exe in executables:
                name = UnicodeString()
                encoded = exe.encode("utf-16-le")[: (UNICODE_MAX - 1) * 2]
                ctypes.memmove(name, encoded, len(encoded))
                app = Application()
                app.version = _version(Application, 4)
                status = self._call(
                    "DRS_FindApplicationByName", session, name, ctypes.byref(profile), ctypes.byref(app),
                    argtypes=(ctypes.c_void_p, UnicodeString, ctypes.POINTER(ctypes.c_void_p),
                              ctypes.POINTER(Application)))
                if status == NVAPI_OK:
                    return session, profile, exe
            raise NvidiaError("Este juego no tiene perfil propio en el controlador; "
                              "NEXUS todavía no crea perfiles nuevos")
        except Exception:
            self._call("DRS_DestroySession", session, argtypes=(ctypes.c_void_p,))
            raise

    def _get(self, session, profile, setting_id: int) -> dict:
        setting = Setting()
        setting.version = _version(Setting, 1)
        status = self._call("DRS_GetSetting", session, profile, setting_id, ctypes.byref(setting),
                            argtypes=(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(Setting)))
        if status == SETTING_NOT_FOUND:
            return {"found": False, "value": None, "in_profile": False}
        if status != NVAPI_OK:
            raise NvidiaError(f"No se pudo leer el ajuste: {self._message(status)}")
        return {"found": True, "value": int(setting.current.u32),
                "in_profile": int(setting.settingLocation) == 0}

    @staticmethod
    def allowed(key: str, value: int) -> bool:
        if key == "max_frame_rate":
            return value == 0 or 20 <= value <= 1000
        return key in WRITABLE and value in WRITABLE[key]

    def _set(self, session, profile, setting_id: int, value: int) -> int:
        setting = Setting()
        setting.version = _version(Setting, 1)
        setting.settingId = setting_id
        setting.settingType = 0  # NVDRS_DWORD_TYPE
        setting.current.u32 = value
        return self._call("DRS_SetSetting", session, profile, ctypes.byref(setting),
                          argtypes=(ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(Setting)))

    def write(self, executables: list[str], key: str, value: int) -> dict:
        """Cambia UN ajuste del perfil del juego y comprueba, releyendo, que quedó guardado.

        Devuelve `before` (cómo estaba) para poder restaurarlo con `restore`.
        """
        spec = next((s for s in SETTINGS if s["key"] == key), None)
        if spec is None or not self.allowed(key, value):
            raise NvidiaError("Ajuste o valor no admitido")
        with self._lock:
            session, profile, exe = self._open(executables)
            try:
                before = self._get(session, profile, spec["id"])
                status = self._set(session, profile, spec["id"], value)
                if status != NVAPI_OK:
                    raise NvidiaError(f"El controlador rechazó el cambio: {self._message(status)}")
                status = self._call("DRS_SaveSettings", session, argtypes=(ctypes.c_void_p,))
                if status != NVAPI_OK:
                    raise NvidiaError(f"El controlador no guardó el cambio: {self._message(status)}")
            finally:
                self._call("DRS_DestroySession", session, argtypes=(ctypes.c_void_p,))
            after = self._reread(executables, spec["id"])
        return {"key": key, "executable": exe, "before": before, "after": after,
                "confirmed": after["found"] and after["value"] == value and after["in_profile"]}

    def restore(self, executables: list[str], key: str, before: dict) -> dict:
        """Deja el ajuste como estaba: su valor anterior, o quitado del perfil si no estaba en él."""
        spec = next((s for s in SETTINGS if s["key"] == key), None)
        if spec is None:
            raise NvidiaError("Ajuste no admitido")
        with self._lock:
            session, profile, _ = self._open(executables)
            try:
                if before.get("in_profile") and before.get("value") is not None:
                    status = self._set(session, profile, spec["id"], int(before["value"]))
                else:
                    status = self._call("DRS_DeleteProfileSetting", session, profile, spec["id"],
                                        argtypes=(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32))
                if status != NVAPI_OK:
                    raise NvidiaError(f"El controlador rechazó la restauración: {self._message(status)}")
                status = self._call("DRS_SaveSettings", session, argtypes=(ctypes.c_void_p,))
                if status != NVAPI_OK:
                    raise NvidiaError(f"El controlador no guardó la restauración: {self._message(status)}")
            finally:
                self._call("DRS_DestroySession", session, argtypes=(ctypes.c_void_p,))
            after = self._reread(executables, spec["id"])
        same = (after["value"] == before.get("value") and after["in_profile"] == bool(before.get("in_profile"))
                and after["found"] == bool(before.get("found")))
        return {"key": key, "after": after, "restored": same}

    def _reread(self, executables: list[str], setting_id: int) -> dict:
        session, profile, _ = self._open(executables)   # sesión nueva: lee lo guardado, no lo pendiente
        try:
            return self._get(session, profile, setting_id)
        finally:
            self._call("DRS_DestroySession", session, argtypes=(ctypes.c_void_p,))
