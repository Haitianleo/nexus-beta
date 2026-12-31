"""Icono de NEXUS en la bandeja del sistema (API de Windows mediante pywin32)."""

from __future__ import annotations

import time

import win32api
import win32con
import win32gui

WINDOW_CLASS = "NexusTrayWindow"
# Un aviso pedido justo después de poner el icono, Windows lo acepta pero no lo enseña: se espera un poco.
SETTLE_SECONDS = 10.0
WM_TRAY = win32con.WM_APP + 1
WM_SHOW_REQUEST = win32con.WM_APP + 2  # lo envía una segunda instancia para mostrar la ventana
MENU_OPEN, MENU_QUIT, MENU_CLOSE, MENU_AUTOSTART = 1001, 1002, 1003, 1004
NIN_BALLOONUSERCLICK = win32con.WM_USER + 5   # la persona pulsó el aviso: se abre NEXUS


def ask_running_instance_to_show(action_pending: bool = False, wait_seconds: float = 20.0) -> bool:
    """Si NEXUS ya está abierto, le pide que muestre su ventana (o que haga lo que pidió un aviso).

    La otra copia puede estar arrancando todavía (p. ej. al terminar una actualización, el instalador la
    abre oculta y a la vez pide la ventana): se espera a que tenga su icono, en vez de rendirse."""
    deadline = time.monotonic() + wait_seconds
    hwnd = win32gui.FindWindow(WINDOW_CLASS, None)
    while not hwnd and time.monotonic() < deadline:
        time.sleep(0.5)
        hwnd = win32gui.FindWindow(WINDOW_CLASS, None)
    if not hwnd:
        return False
    win32gui.PostMessage(hwnd, WM_SHOW_REQUEST, 1 if action_pending else 0, 0)
    return True


class Tray:
    def __init__(self, icon_path: str, tooltip: str, on_open, on_quit, translate=None, on_action=None,
                 on_close=None, autostart=None, set_autostart=None) -> None:
        self.icon_path = icon_path
        self.on_close = on_close            # «Cerrar ventana de NEXUS»: solo la ventana; el icono y el agente siguen
        self.autostart = autostart          # () -> bool: «Iniciar NEXUS con Windows» marcado o no
        self.set_autostart = set_autostart  # (bool) -> None
        self.on_action = on_action      # un botón de un aviso de Windows dejó algo que hacer
        self.tooltip = tooltip
        self.on_open = on_open
        self.on_quit = on_quit
        self.translate = translate or (lambda text: text)   # idioma elegido en NEXUS Desktop
        self.hwnd = None
        self.icon = None
        self.added_at = None     # cuándo quedó puesto el icono en la bandeja

    def run(self) -> None:
        """Crea el icono y atiende sus mensajes. Bloquea hasta que se llama a stop()."""
        window_class = win32gui.WNDCLASS()
        window_class.hInstance = win32api.GetModuleHandle(None)
        window_class.lpszClassName = WINDOW_CLASS
        window_class.lpfnWndProc = {
            WM_TRAY: self._on_tray,
            WM_SHOW_REQUEST: self._on_show_request,
            win32con.WM_COMMAND: self._on_command,
            win32con.WM_DESTROY: self._on_destroy,
        }
        win32gui.RegisterClass(window_class)
        self.hwnd = win32gui.CreateWindow(
            WINDOW_CLASS, "NEXUS", 0, 0, 0, 0, 0, 0, 0, window_class.hInstance, None)
        try:
            icon = win32gui.LoadImage(
                0, self.icon_path, win32con.IMAGE_ICON, 0, 0,
                win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE)
        except win32gui.error:
            icon = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
        self.icon = icon
        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
        win32gui.Shell_NotifyIcon(
            win32gui.NIM_ADD, (self.hwnd, 0, flags, WM_TRAY, icon, self.tooltip))
        self.added_at = time.monotonic()
        win32gui.PumpMessages()

    def notify(self, title: str, text: str) -> bool:
        """Aviso de Windows desde el icono de NEXUS. Devuelve False si no se pudo mostrar."""
        if not self.hwnd or self.added_at is None:
            return False
        wait = SETTLE_SECONDS - (time.monotonic() - self.added_at)
        if wait > 0:
            time.sleep(wait)       # icono recién puesto: Windows aceptaría el aviso sin enseñarlo
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, (
                self.hwnd, 0, win32gui.NIF_INFO, WM_TRAY, self.icon, self.tooltip,
                text[:255], 10, title[:63], win32gui.NIIF_INFO))
            return True
        except win32gui.error:
            return False

    def stop(self) -> None:
        if self.hwnd:
            win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)

    # ---- mensajes

    def _on_tray(self, hwnd, message, wparam, lparam):
        if lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK, NIN_BALLOONUSERCLICK):
            self.on_open()
        elif lparam == win32con.WM_RBUTTONUP:
            menu = win32gui.CreatePopupMenu()
            win32gui.AppendMenu(menu, win32con.MF_STRING, MENU_OPEN, self.translate("Abrir NEXUS"))
            if self.on_close:
                win32gui.AppendMenu(menu, win32con.MF_STRING, MENU_CLOSE, self.translate("Cerrar ventana de NEXUS"))
            if self.autostart and self.set_autostart:
                checked = win32con.MF_CHECKED if self.autostart() else win32con.MF_UNCHECKED
                win32gui.AppendMenu(menu, win32con.MF_STRING | checked, MENU_AUTOSTART,
                                    self.translate("Iniciar NEXUS con Windows"))
            win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            win32gui.AppendMenu(menu, win32con.MF_STRING, MENU_QUIT, self.translate("Salir completamente de NEXUS"))
            position = win32gui.GetCursorPos()
            win32gui.SetForegroundWindow(hwnd)
            win32gui.TrackPopupMenu(menu, win32con.TPM_LEFTALIGN, position[0], position[1],
                                    0, hwnd, None)
            win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
        return 0

    def _on_show_request(self, hwnd, message, wparam, lparam):
        if wparam == 1 and self.on_action:
            self.on_action()
        else:
            self.on_open()
        return 0

    def _on_command(self, hwnd, message, wparam, lparam):
        command = win32api.LOWORD(wparam)
        if command == MENU_OPEN:
            self.on_open()
        elif command == MENU_QUIT:
            self.on_quit()
        elif command == MENU_CLOSE and self.on_close:
            self.on_close()
        elif command == MENU_AUTOSTART and self.autostart and self.set_autostart:
            self.set_autostart(not self.autostart())
        return 0

    def _on_destroy(self, hwnd, message, wparam, lparam):
        win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (hwnd, 0))
        win32gui.PostQuitMessage(0)
        return 0
