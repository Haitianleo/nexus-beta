"""Acceso a las APIs de pantalla documentadas de Windows (user32, vía ctypes).

- EnumDisplaySettingsExW / ChangeDisplaySettingsExW: modos y cambio de modo.
- QueryDisplayConfig / DisplayConfigGetDeviceInfo: nombre EDID del monitor,
  tipo de conexión, frecuencia exacta y estado HDR.

Todo lo que se devuelve procede de Windows; lo que Windows no informa es None.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from dataclasses import asdict, dataclass

# ------------------------------------------------------------------ tipos


@dataclass(frozen=True, order=True)
class Mode:
    width: int
    height: int
    refresh_hz: int

    def label(self) -> str:
        return f"{self.width}x{self.height} @ {self.refresh_hz} Hz"


@dataclass
class HdrInfo:
    supported: bool | None  # None = Windows no lo informa
    enabled: bool | None
    bits_per_channel: int | None
    color_encoding: str | None
    active_color_mode: str | None  # sdr / wcg / hdr (solo Windows 11 24H2+)


@dataclass
class Display:
    device: str  # nombre GDI, p. ej. \\.\DISPLAY1
    name: str | None  # nombre EDID del monitor
    manufacturer: str | None  # código PNP del fabricante (EDID), p. ej. TCL
    adapter: str | None
    connection: str | None
    primary: bool
    current: Mode
    exact_refresh_hz: float | None
    hdr: HdrInfo

    def to_dict(self) -> dict:
        data = asdict(self)
        data["current"]["label"] = self.current.label()
        return data


class DisplayError(Exception):
    pass


# ------------------------------------------------------------------ estructuras Win32

ENUM_CURRENT_SETTINGS = -1
DM_INTERLACED = 0x2
DM_BITSPERPEL, DM_PELSWIDTH, DM_PELSHEIGHT, DM_DISPLAYFREQUENCY = (
    0x40000, 0x80000, 0x100000, 0x400000,
)
CDS_TEST = 0x2
DISP_CHANGE = {
    0: "ok", 1: "requiere reinicio", -1: "fallo del controlador", -2: "modo no soportado",
    -3: "no se pudo actualizar el registro", -4: "indicadores no válidos",
    -5: "parámetro no válido", -6: "DualView",
}
DISPLAY_DEVICE_ATTACHED_TO_DESKTOP = 0x1
DISPLAY_DEVICE_PRIMARY_DEVICE = 0x4
QDC_ALL_PATHS = 0x1
QDC_ONLY_ACTIVE_PATHS = 0x2
DISPLAYCONFIG_PATH_ACTIVE = 0x1
SDC_TOPOLOGY_EXTEND = 0x4
SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x20
SDC_APPLY = 0x80
SDC_ALLOW_CHANGES = 0x400
_SNAPSHOT_MAGIC = b"NXTOPO1"

OUTPUT_TECHNOLOGY = {
    0: "VGA", 4: "DVI", 5: "HDMI", 6: "LVDS", 10: "DisplayPort",
    11: "DisplayPort (integrado)", 15: "Miracast", 0x80000000: "Interna",
}
COLOR_ENCODING = {0: "RGB", 1: "YCbCr 4:4:4", 2: "YCbCr 4:2:2", 3: "YCbCr 4:2:0"}
COLOR_MODE = {0: "sdr", 1: "wcg", 2: "hdr"}

# DISPLAYCONFIG_DEVICE_INFO_TYPE
_GET_SOURCE_NAME, _GET_TARGET_NAME = 1, 2
_GET_ADVANCED_COLOR_INFO, _SET_ADVANCED_COLOR_STATE = 9, 10
_GET_ADVANCED_COLOR_INFO_2, _SET_HDR_STATE = 15, 16


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPositionX", wintypes.LONG),
        ("dmPositionY", wintypes.LONG),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", ctypes.c_uint32), ("Denominator", ctypes.c_uint32)]


class PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", ctypes.c_uint32),
        ("modeInfoIdx", ctypes.c_uint32),
        ("statusFlags", ctypes.c_uint32),
    ]


class PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", ctypes.c_uint32),
        ("modeInfoIdx", ctypes.c_uint32),
        ("outputTechnology", ctypes.c_uint32),
        ("rotation", ctypes.c_uint32),
        ("scaling", ctypes.c_uint32),
        ("refreshRate", RATIONAL),
        ("scanLineOrdering", ctypes.c_uint32),
        ("targetAvailable", wintypes.BOOL),
        ("statusFlags", ctypes.c_uint32),
    ]


class PATH_INFO(ctypes.Structure):
    _fields_ = [
        ("sourceInfo", PATH_SOURCE_INFO),
        ("targetInfo", PATH_TARGET_INFO),
        ("flags", ctypes.c_uint32),
    ]


class MODE_INFO(ctypes.Structure):  # solo se necesita su tamaño (64 bytes)
    _fields_ = [
        ("infoType", ctypes.c_uint32),
        ("id", ctypes.c_uint32),
        ("adapterId", LUID),
        ("data", ctypes.c_byte * 48),
    ]


class DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("size", ctypes.c_uint32),
        ("adapterId", LUID),
        ("id", ctypes.c_uint32),
    ]


class SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [("header", DEVICE_INFO_HEADER), ("viewGdiDeviceName", wintypes.WCHAR * 32)]


class TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DEVICE_INFO_HEADER),
        ("flags", ctypes.c_uint32),
        ("outputTechnology", ctypes.c_uint32),
        ("edidManufactureId", ctypes.c_uint16),
        ("edidProductCodeId", ctypes.c_uint16),
        ("connectorInstance", ctypes.c_uint32),
        ("monitorFriendlyDeviceName", wintypes.WCHAR * 64),
        ("monitorDevicePath", wintypes.WCHAR * 128),
    ]


class ADVANCED_COLOR_INFO(ctypes.Structure):  # sirve para los tipos 9 y 15
    _fields_ = [
        ("header", DEVICE_INFO_HEADER),
        ("value", ctypes.c_uint32),
        ("colorEncoding", ctypes.c_uint32),
        ("bitsPerColorChannel", ctypes.c_uint32),
        ("activeColorMode", ctypes.c_uint32),  # solo lo rellena el tipo 15
    ]


class SET_COLOR_STATE(ctypes.Structure):  # sirve para los tipos 10 y 16
    _fields_ = [("header", DEVICE_INFO_HEADER), ("value", ctypes.c_uint32)]


assert ctypes.sizeof(DEVMODEW) == 220
assert ctypes.sizeof(PATH_INFO) == 72 and ctypes.sizeof(MODE_INFO) == 64


# ------------------------------------------------------------------ backend


def pnp_manufacturer(edid_id: int) -> str | None:
    """Decodifica el identificador de fabricante del EDID (3 letras de 5 bits)."""
    value = ((edid_id & 0xFF) << 8) | (edid_id >> 8)  # el EDID lo guarda en big-endian
    letters = [(value >> shift) & 0x1F for shift in (10, 5, 0)]
    if not all(1 <= x <= 26 for x in letters):
        return None
    return "".join(chr(ord("A") + x - 1) for x in letters)


class WinDisplayBackend:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise DisplayError("SMART DISPLAY solo funciona en Windows")
        self._u32 = ctypes.WinDLL("user32", use_last_error=True)

    # ---- modos (GDI)

    def _devmode(self) -> DEVMODEW:
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(DEVMODEW)
        return dm

    def current_mode(self, device: str) -> Mode:
        dm = self._devmode()
        if not self._u32.EnumDisplaySettingsExW(device, ENUM_CURRENT_SETTINGS, ctypes.byref(dm), 0):
            raise DisplayError(f"No se pudo leer el modo actual de {device}")
        return Mode(dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency)

    def list_modes(self, device: str) -> list[Mode]:
        """Modos progresivos de 32 bits que Windows enumera para esta salida."""
        modes: set[Mode] = set()
        index = 0
        dm = self._devmode()
        while self._u32.EnumDisplaySettingsExW(device, index, ctypes.byref(dm), 0):
            if dm.dmBitsPerPel == 32 and not dm.dmDisplayFlags & DM_INTERLACED:
                modes.add(Mode(dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency))
            index += 1
        return sorted(modes, reverse=True)

    def _change(self, device: str, mode: Mode, flags: int) -> int:
        dm = self._devmode()
        dm.dmPelsWidth, dm.dmPelsHeight = mode.width, mode.height
        dm.dmDisplayFrequency, dm.dmBitsPerPel = mode.refresh_hz, 32
        dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY | DM_BITSPERPEL
        return self._u32.ChangeDisplaySettingsExW(device, ctypes.byref(dm), None, flags, None)

    def test_mode(self, device: str, mode: Mode) -> tuple[bool, str]:
        """Pregunta al controlador si aceptaría el modo, sin aplicarlo (CDS_TEST)."""
        code = self._change(device, mode, CDS_TEST)
        return code == 0, DISP_CHANGE.get(code, f"código {code}")

    def set_mode(self, device: str, mode: Mode) -> None:
        """Cambio dinámico: no se escribe en el registro, un reinicio lo deshace."""
        code = self._change(device, mode, 0)
        if code != 0:
            raise DisplayError(
                f"Windows rechazó {mode.label()}: {DISP_CHANGE.get(code, f'código {code}')}"
            )

    # ---- pantallas (GDI + DisplayConfig)

    def _paths(self, flags: int = QDC_ONLY_ACTIVE_PATHS) -> list[PATH_INFO]:
        n_paths, n_modes = ctypes.c_uint32(), ctypes.c_uint32()
        if self._u32.GetDisplayConfigBufferSizes(
            flags, ctypes.byref(n_paths), ctypes.byref(n_modes)
        ):
            return []
        paths = (PATH_INFO * n_paths.value)()
        modes = (MODE_INFO * n_modes.value)()
        if self._u32.QueryDisplayConfig(
            flags, ctypes.byref(n_paths), paths,
            ctypes.byref(n_modes), modes, None,
        ):
            return []
        return list(paths[: n_paths.value])

    # ---- distribución de pantallas (qué pantallas están activas y dónde)

    def topology_snapshot(self) -> bytes:
        """Copia exacta de la distribución activa, para poder restaurarla."""
        n_paths, n_modes = ctypes.c_uint32(), ctypes.c_uint32()
        if self._u32.GetDisplayConfigBufferSizes(
            QDC_ONLY_ACTIVE_PATHS, ctypes.byref(n_paths), ctypes.byref(n_modes)
        ):
            raise DisplayError("No se pudo leer la distribución de pantallas")
        paths = (PATH_INFO * n_paths.value)()
        modes = (MODE_INFO * n_modes.value)()
        if self._u32.QueryDisplayConfig(
            QDC_ONLY_ACTIVE_PATHS, ctypes.byref(n_paths), paths, ctypes.byref(n_modes), modes, None
        ):
            raise DisplayError("No se pudo leer la distribución de pantallas")
        path_bytes = bytes(paths)[: n_paths.value * ctypes.sizeof(PATH_INFO)]
        mode_bytes = bytes(modes)[: n_modes.value * ctypes.sizeof(MODE_INFO)]
        return (_SNAPSHOT_MAGIC + n_paths.value.to_bytes(4, "little")
                + n_modes.value.to_bytes(4, "little") + path_bytes + mode_bytes)

    def extend_desktop(self) -> None:
        """Modo «extender» de Windows: activa las pantallas conectadas."""
        code = self._u32.SetDisplayConfig(0, None, 0, None, SDC_TOPOLOGY_EXTEND | SDC_APPLY)
        if code != 0:
            raise DisplayError(f"Windows no pudo extender el escritorio (código {code})")

    def restore_topology(self, snapshot: bytes) -> None:
        """Vuelve a la distribución guardada con topology_snapshot()."""
        header = len(_SNAPSHOT_MAGIC)
        if not snapshot.startswith(_SNAPSHOT_MAGIC) or len(snapshot) < header + 8:
            raise DisplayError("La copia de la distribución de pantallas no es válida")
        n_paths = int.from_bytes(snapshot[header:header + 4], "little")
        n_modes = int.from_bytes(snapshot[header + 4:header + 8], "little")
        path_size = n_paths * ctypes.sizeof(PATH_INFO)
        mode_size = n_modes * ctypes.sizeof(MODE_INFO)
        body = snapshot[header + 8:]
        if len(body) != path_size + mode_size or n_paths == 0:
            raise DisplayError("La copia de la distribución de pantallas no es válida")
        paths = (PATH_INFO * n_paths).from_buffer_copy(body[:path_size])
        modes = (MODE_INFO * n_modes).from_buffer_copy(body[path_size:])
        code = self._u32.SetDisplayConfig(
            n_paths, paths, n_modes, modes,
            SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_APPLY | SDC_ALLOW_CHANGES)
        if code != 0:
            raise DisplayError(f"Windows no pudo restaurar las pantallas (código {code})")

    def _get_info(self, struct, info_type: int, adapter: LUID, ident: int) -> bool:
        struct.header.type = info_type
        struct.header.size = ctypes.sizeof(struct)
        struct.header.adapterId = adapter
        struct.header.id = ident
        return self._u32.DisplayConfigGetDeviceInfo(ctypes.byref(struct)) == 0

    def _path_for(self, device: str) -> PATH_INFO | None:
        for path in self._paths():
            src = SOURCE_DEVICE_NAME()
            if (
                self._get_info(src, _GET_SOURCE_NAME, path.sourceInfo.adapterId, path.sourceInfo.id)
                and src.viewGdiDeviceName == device
            ):
                return path
        return None

    def _hdr(self, path: PATH_INFO | None) -> HdrInfo:
        if path is None:
            return HdrInfo(None, None, None, None, None)
        target = path.targetInfo
        info = ADVANCED_COLOR_INFO()
        # Windows 11 24H2+: distingue HDR de la gestión de color automática (WCG).
        if self._get_info(info, _GET_ADVANCED_COLOR_INFO_2, target.adapterId, target.id):
            mode = COLOR_MODE.get(info.activeColorMode)
            return HdrInfo(
                supported=bool(info.value & 0x10),
                enabled=mode == "hdr",
                bits_per_channel=info.bitsPerColorChannel or None,
                color_encoding=COLOR_ENCODING.get(info.colorEncoding),
                active_color_mode=mode,
            )
        info = ADVANCED_COLOR_INFO()
        info.header.size = ctypes.sizeof(ADVANCED_COLOR_INFO) - 4  # estructura antigua
        info.header.type = _GET_ADVANCED_COLOR_INFO
        info.header.adapterId, info.header.id = target.adapterId, target.id
        if self._u32.DisplayConfigGetDeviceInfo(ctypes.byref(info)) == 0:
            return HdrInfo(
                supported=bool(info.value & 0x1),
                enabled=bool(info.value & 0x2),
                bits_per_channel=info.bitsPerColorChannel or None,
                color_encoding=COLOR_ENCODING.get(info.colorEncoding),
                active_color_mode=None,
            )
        return HdrInfo(None, None, None, None, None)

    def list_displays(self) -> list[Display]:
        displays = []
        index = 0
        adapter = DISPLAY_DEVICEW()
        adapter.cb = ctypes.sizeof(DISPLAY_DEVICEW)
        while self._u32.EnumDisplayDevicesW(None, index, ctypes.byref(adapter), 0):
            index += 1
            if not adapter.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP:
                continue
            device = adapter.DeviceName
            path = self._path_for(device)
            name = manufacturer = connection = exact = None
            if path is not None:
                target = TARGET_DEVICE_NAME()
                if self._get_info(
                    target, _GET_TARGET_NAME, path.targetInfo.adapterId, path.targetInfo.id
                ):
                    name = target.monitorFriendlyDeviceName or None
                    manufacturer = pnp_manufacturer(target.edidManufactureId)
                    connection = OUTPUT_TECHNOLOGY.get(
                        target.outputTechnology, f"tipo {target.outputTechnology}"
                    )
                rate = path.targetInfo.refreshRate
                if rate.Denominator:
                    exact = round(rate.Numerator / rate.Denominator, 3)
            displays.append(
                Display(
                    device=device,
                    name=name,
                    manufacturer=manufacturer,
                    adapter=adapter.DeviceString or None,
                    connection=connection,
                    primary=bool(adapter.StateFlags & DISPLAY_DEVICE_PRIMARY_DEVICE),
                    current=self.current_mode(device),
                    exact_refresh_hz=exact,
                    hdr=self._hdr(path),
                )
            )
        return displays

    def list_inactive_monitors(self) -> list[dict]:
        """Monitores conectados que Windows no está usando como pantalla."""
        active: dict[tuple, bool] = {}
        info: dict[tuple, dict] = {}
        for path in self._paths(QDC_ALL_PATHS):
            t = path.targetInfo
            if not t.targetAvailable:
                continue
            key = (t.adapterId.LowPart, t.adapterId.HighPart, t.id)
            active[key] = active.get(key, False) or bool(path.flags & DISPLAYCONFIG_PATH_ACTIVE)
            if key not in info:
                target = TARGET_DEVICE_NAME()
                if self._get_info(target, _GET_TARGET_NAME, t.adapterId, t.id):
                    info[key] = {
                        "name": target.monitorFriendlyDeviceName or None,
                        "manufacturer": pnp_manufacturer(target.edidManufactureId),
                        "connection": OUTPUT_TECHNOLOGY.get(
                            target.outputTechnology, f"tipo {target.outputTechnology}"
                        ),
                    }
        return [info[k] for k, is_active in active.items() if not is_active and k in info]

    # ---- HDR

    def set_hdr(self, device: str, enabled: bool) -> None:
        path = self._path_for(device)
        if path is None:
            raise DisplayError(f"No se encontró la ruta de pantalla de {device}")
        for info_type in (_SET_HDR_STATE, _SET_ADVANCED_COLOR_STATE):
            state = SET_COLOR_STATE()
            state.header.type = info_type
            state.header.size = ctypes.sizeof(state)
            state.header.adapterId = path.targetInfo.adapterId
            state.header.id = path.targetInfo.id
            state.value = 1 if enabled else 0
            if self._u32.DisplayConfigSetDeviceInfo(ctypes.byref(state)) == 0:
                return
        raise DisplayError("Windows rechazó el cambio de HDR")


def windows_vrr_setting() -> bool | None:
    """Interruptor 'Frecuencia de actualización variable' de Windows (Gráficos).

    Es solo el ajuste de Windows: no indica si la TV o el controlador tienen
    VRR/G-SYNC activo. None = el ajuste no existe en este equipo.
    """
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\DirectX\UserGpuPreferences"
        ) as key:
            raw, _ = winreg.QueryValueEx(key, "DirectXUserGlobalSettings")
    except OSError:
        return None
    for part in str(raw).split(";"):
        if part.startswith("VRROptimizeEnable="):
            return part.split("=", 1)[1] == "1"
    return None
