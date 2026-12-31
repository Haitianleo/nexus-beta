"""Servidor de la tubería con nombre de NEXUS Service (pywin32).

Seguridad del canal:
- Tubería local: PIPE_REJECT_REMOTE_CLIENTS impide el acceso por red.
- FILE_FLAG_FIRST_PIPE_INSTANCE: si otro proceso ya hubiera creado una tubería
  con este nombre para suplantar al servicio, el arranque falla en vez de unirse.
- ACL: solo SYSTEM, la cuenta del servicio y los usuarios autorizados pueden abrirla.
- Además, en cada petición se identifica al cliente (suplantación del token) y
  se comprueba su SID contra la lista de autorizados.
"""

from __future__ import annotations

import threading

import pywintypes
import win32api
import win32con
import win32file
import win32pipe
import win32security

from .protocol import MAX_MESSAGE_BYTES, PIPE_NAME, encode

FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008


def current_user_sid() -> str:
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    return win32security.ConvertSidToStringSid(
        win32security.GetTokenInformation(token, win32security.TokenUser)[0])


def pipe_security(allowed_sids) -> win32security.SECURITY_ATTRIBUTES:
    """DACL protegida: control total para SYSTEM y la cuenta del servicio;
    lectura y escritura para los usuarios autorizados; nadie más."""
    aces = "(A;;GA;;;SY)" + f"(A;;GA;;;{current_user_sid()})"
    aces += "".join(f"(A;;GRGW;;;{sid})" for sid in sorted(set(allowed_sids)))
    descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        "D:P" + aces, win32security.SDDL_REVISION_1)
    attributes = win32security.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = descriptor
    attributes.bInheritHandle = False
    return attributes


def client_sid(handle) -> str | None:
    """SID del usuario al otro lado de la tubería (hay que haber leído antes)."""
    try:
        win32security.ImpersonateNamedPipeClient(handle)
        try:
            token = win32security.OpenThreadToken(
                win32api.GetCurrentThread(), win32con.TOKEN_QUERY, True)
            return win32security.ConvertSidToStringSid(
                win32security.GetTokenInformation(token, win32security.TokenUser)[0])
        finally:
            win32security.RevertToSelf()
    except pywintypes.error:
        return None


class PipeServer:
    def __init__(self, dispatcher, allowed_sids, pipe_name: str = PIPE_NAME, log=None) -> None:
        self.dispatcher = dispatcher
        self.pipe_name = pipe_name
        self._security = pipe_security(allowed_sids)
        self._stop = threading.Event()
        self._log = log or (lambda message: None)
        self.ready = threading.Event()

    def _create(self, first: bool):
        return win32pipe.CreateNamedPipe(
            self.pipe_name,
            win32pipe.PIPE_ACCESS_DUPLEX | (FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0),
            win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT
            | PIPE_REJECT_REMOTE_CLIENTS,
            win32pipe.PIPE_UNLIMITED_INSTANCES, 65536, 65536, 0, self._security)

    def serve_forever(self) -> None:
        # Siempre hay una instancia de la tubería abierta: la siguiente se crea ANTES de atender la
        # conectada. Si no, entre atender una conexión y crear la siguiente la tubería deja de existir
        # un instante y un cliente rápido oye «NEXUS Service no está en marcha» (le pasaba a una prueba).
        handle = self._create(first=True)
        self.ready.set()
        while not self._stop.is_set():
            try:
                win32pipe.ConnectNamedPipe(handle, None)
            except pywintypes.error:
                win32file.CloseHandle(handle)
                handle = self._create(first=False)
                continue
            if self._stop.is_set():
                win32file.CloseHandle(handle)
                break
            connected, handle = handle, self._create(first=False)
            threading.Thread(target=self._serve_client, args=(connected,), daemon=True).start()
        else:
            win32file.CloseHandle(handle)

    def _serve_client(self, handle) -> None:
        try:
            data = b""
            while not data.endswith(b"\n") and len(data) < MAX_MESSAGE_BYTES:
                _, chunk = win32file.ReadFile(handle, 65536)
                if not chunk:
                    break
                data += chunk
            reply = self.dispatcher.handle(client_sid(handle), data)
            win32file.WriteFile(handle, encode(reply))
            win32file.FlushFileBuffers(handle)
        except pywintypes.error as exc:
            self._log(f"Conexión interrumpida: {exc}")
        finally:
            try:
                win32pipe.DisconnectNamedPipe(handle)
            except pywintypes.error:
                pass
            win32file.CloseHandle(handle)

    def stop(self) -> None:
        self._stop.set()
        try:  # desbloquea ConnectNamedPipe conectándose una vez
            with open(self.pipe_name, "r+b", buffering=0):
                pass
        except OSError:
            pass
