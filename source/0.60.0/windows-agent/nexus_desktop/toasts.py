"""Avisos de Windows de verdad (notificaciones «toast») con el logo de NEXUS y botones.

Se muestran con la API de notificaciones de Windows a través de PowerShell (sin dependencias nuevas).
Windows solo enseña un aviso a nombre de NEXUS si existe el acceso directo del menú Inicio con su
AppUserModelID (lo crea el instalador). Los botones abren direcciones nexus-ai://…, que el instalador
registra para que las reciba la ventana de NEXUS ya abierta. Desde el código fuente (sin instalar) no
hay ni lo uno ni lo otro: se usa el aviso clásico del icono de la bandeja.
"""

from __future__ import annotations

import base64
import re
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

APP_ID = "Haitianleo.NEXUS"
SCHEME = "nexus-ai"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Lo que puede pedir un botón o un clic en el aviso (y nada más).
_ACTION = re.compile(r"^nexus-ai://(open|dashboard|update/now|update/later|game/[A-Za-z0-9._-]{1,80})/?$")


def parse_action(url) -> str | None:
    """«update/now», «game/steam-123»… o None si no es una dirección de NEXUS válida."""
    match = _ACTION.match(str(url or "").strip())
    return match.group(1) if match else None


def toast_xml(title: str, text: str, buttons=(), launch: str = "nexus-ai://open", logo: str | None = None) -> str:
    image = (f'<image placement="appLogoOverride" src={quoteattr(Path(logo).resolve().as_uri())}/>'
             if logo and Path(logo).is_file() else "")
    actions = "".join(
        f'<action content={quoteattr(label)} activationType="system" arguments="dismiss"/>' if url == "dismiss"
        else f'<action content={quoteattr(label)} activationType="protocol" arguments={quoteattr(url)}/>'
        for label, url in buttons)
    return (f'<toast launch={quoteattr(launch)} activationType="protocol">'
            f'<visual><binding template="ToastGeneric"><text>{escape(title)}</text><text>{escape(text)}</text>'
            f'{image}</binding></visual>' + (f"<actions>{actions}</actions>" if actions else "") + "</toast>")


def _script(xml: str) -> str:
    return (
        "$ErrorActionPreference = 'Stop'\n"
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null\n"
        "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
        f"$xml.LoadXml([System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{base64.b64encode(xml.encode('utf-8')).decode()}')))\n"
        "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml\n"
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{APP_ID}').Show($toast)\n"
    )


def available() -> bool:
    """Solo NEXUS instalado tiene el acceso directo con su AppUserModelID y las direcciones nexus-ai://."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def show(title: str, text: str, buttons=(), launch: str = "nexus-ai://open", logo: str | None = None,
         runner=None) -> bool:
    """Muestra el aviso. False si Windows no lo aceptó (entonces se usa el de la bandeja)."""
    script = _script(toast_xml(title[:120], text[:400], buttons, launch, logo))
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-EncodedCommand", encoded]
    if runner is not None:
        return bool(runner(command))
    try:
        done = subprocess.run(command, capture_output=True, timeout=20, creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0
