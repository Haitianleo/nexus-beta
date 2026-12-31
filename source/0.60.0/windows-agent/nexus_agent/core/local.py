"""Defensa del canal local: que una página web abierta en este PC no pueda dar órdenes al agente.

Tres comprobaciones, en `modules/security_core/auth.py`:

- Cabecera `Origin`: la ponen los navegadores. Ningún cliente de NEXUS (la ventana, la bandeja, nexus-cli,
  las apps del teléfono) la envía, así que toda petición que la traiga se rechaza.
- Cabecera `Host`: solo `127.0.0.1` o `localhost` y, con `serve --remote`, las direcciones de red en las que
  escucha el agente. Un nombre de dominio que apunte a este PC (DNS rebinding) no pasa.
- Token local: un archivo que solo puede leer el usuario de Windows. Quien quiera cambiar algo desde el
  propio PC tiene que enviarlo en la cabecera X-Nexus-Local-Token.
"""

from __future__ import annotations

import ctypes
import hmac
import os
import re
import secrets
import sys
from ctypes import wintypes
from pathlib import Path

HEADER = "X-Nexus-Local-Token"
FILE = "local-token"
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
SAFE_METHODS = frozenset({"GET", "HEAD"})          # lo demás cambia algo (o podría)
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")
_HOST = re.compile(r"^([a-z0-9.-]+)(?::(\d{1,5}))?$")


def token_path(data_dir: Path) -> Path:
    return Path(data_dir) / "security" / FILE


# ---- cabecera Host

def host_name(header: str | None) -> str | None:
    """El nombre o la dirección de la cabecera Host, sin el puerto. None si no se entiende."""
    match = _HOST.match((header or "").strip().lower())
    return match.group(1) if match else None           # IPv6 entre corchetes no encaja: el agente no escucha ahí


def host_allowed(header: str | None, extra=()) -> bool:
    name = host_name(header)
    return name is not None and (name in LOCAL_HOSTS or name in extra)


# ---- archivo que solo puede leer el usuario

def _user_sid() -> str:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(handle)):   # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        needed = wintypes.DWORD()
        advapi32.GetTokenInformation(handle, 1, None, 0, ctypes.byref(needed))                      # TokenUser
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(handle, 1, buffer, needed, ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]       # TOKEN_USER empieza por el puntero al SID
        text = ctypes.c_void_p()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(text.value)
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.CloseHandle(handle)


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                ("bInheritHandle", wintypes.BOOL)]


def _create_private_windows(path: Path, data: bytes) -> None:
    """Crea el archivo ya con sus permisos: solo este usuario, sin heredar los de la carpeta."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD,
                                   ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            f"D:P(A;;FA;;;{_user_sid()})", 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
        handle = kernel32.CreateFileW(str(path), 0x40000000, 0, ctypes.byref(attributes), 1, 0x80, None)
        if handle in (None, wintypes.HANDLE(-1).value):                     # GENERIC_WRITE, CREATE_NEW
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            written = wintypes.DWORD()
            if not kernel32.WriteFile(handle, data, len(data), ctypes.byref(written), None) or written.value != len(data):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel32.CloseHandle(handle)
    finally:
        kernel32.LocalFree(descriptor)


def file_permissions(path: Path) -> str:
    """La lista de permisos del archivo tal como la da Windows (SDDL), p. ej. «D:P(A;;FA;;;S-1-5-21-…)»."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    error = advapi32.GetNamedSecurityInfoW(str(path), 1, 0x4, None, None, None, None, ctypes.byref(descriptor))
    if error:                                                               # SE_FILE_OBJECT, DACL
        raise ctypes.WinError(error)
    try:
        text = ctypes.c_void_p()
        if not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 0x4, ctypes.byref(text), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(text.value)
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.LocalFree(descriptor)


def is_private(path: Path) -> bool:
    """¿Solo puede abrirlo este usuario? (una sola entrada, la suya, y sin heredar de la carpeta)."""
    try:
        if sys.platform != "win32":
            return (os.stat(path).st_mode & 0o077) == 0
        match = re.fullmatch(r"D:([A-Z]*)\(A;;FA;;;(S-[0-9-]+)\)", file_permissions(path))
        return bool(match) and "P" in match.group(1) and match.group(2) == _user_sid()
    except OSError:
        return False


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.unlink(missing_ok=True)
    try:
        if sys.platform == "win32":
            _create_private_windows(temporary, text.encode())
        else:
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
                handle.write(text)
        os.replace(temporary, path)          # el archivo se mueve con sus permisos
    finally:
        temporary.unlink(missing_ok=True)


# ---- el token

def read(data_dir: Path) -> str | None:
    """El token guardado, para los clientes de este PC. None si no existe o no tiene la forma esperada."""
    try:
        text = token_path(data_dir).read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return None
    return text if _TOKEN.match(text) else None


def ensure(data_dir: Path) -> str:
    """El token local, creándolo si no existe. Uno que ya no sea privado (alguien le cambió los permisos, o se
    copió la carpeta de datos) no vale: se sustituye por otro nuevo."""
    path = token_path(data_dir)
    token = read(data_dir)
    if token and is_private(path):
        return token
    token = secrets.token_urlsafe(32)
    _write_private(path, token)
    return token


def matches(expected: str | None, given: str | None) -> bool:
    return bool(expected) and bool(given) and hmac.compare_digest(expected.encode(), given.encode("utf-8", "replace"))
