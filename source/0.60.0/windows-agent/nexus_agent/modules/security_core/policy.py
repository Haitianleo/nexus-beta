"""Política de acceso: qué redes pueden conectar y qué permiso exige cada ruta.

Denegar por defecto: una ruta que no encaje en ninguna regla exige `admin`.
"""

from __future__ import annotations

import ipaddress
import re

PUBLIC = "public"  # única ruta sin autenticar: completar el emparejamiento
API = "/api/v1"
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")  # rango CGNAT que usa Tailscale

# (método o *, patrón de ruta, permiso). Gana la primera regla que encaja.
RULES: list[tuple[str, str, str]] = [
    ("POST", rf"^{API}/security_core/pairing/complete$", PUBLIC),
    ("GET", rf"^{API}/security_core/(whoami|status)$", "monitor"),
    ("*", rf"^{API}/security_core/", "admin"),
    ("POST", rf"^{API}/pc_control/power/", "power"),
    ("POST", rf"^{API}/pc_control/apps/", "apps"),
    ("POST", rf"^{API}/smart_display/", "display"),
    ("POST", rf"^{API}/smart_graphics/", "graphics"),
    # volver a analizar un juego solo lee; no cambia nada
    ("POST", rf"^{API}/game_config/games/[^/]+/analyze$", "monitor"),
    # escanear todos los juegos con el detector de configuraciones solo lee; no cambia nada
    ("POST", rf"^{API}/game_config/detector/scan-all$", "monitor"),
    # investigar un juego solo lo lee y compara; no cambia nada en él
    ("POST", rf"^{API}/game_config/games/[^/]+/research/", "monitor"),
    # clasificar una variable antes de probarla solo lee (aceptar un aviso sí es «graphics»)
    ("POST", rf"^{API}/game_config/games/[^/]+/risk-check$", "monitor"),
    # cambiar ajustes de un juego (archivo, controlador NVIDIA, Windows) o deshacerlos
    ("POST", rf"^{API}/game_config/", "graphics"),
    # añadir o quitar un juego a mano es, en la práctica, poder abrir un programa: solo desde el PC
    ("*", rf"^{API}/game_center/games/manual(/|$)", "admin"),
    ("POST", rf"^{API}/game_center/", "games"),
    # encender o apagar la transmisión; emparejar y revocar clientes exige admin
    ("POST", rf"^{API}/game_streaming/(start|stop)$", "games"),
    # identidad para transmitir: da acceso a la pantalla y al control del PC
    ("POST", rf"^{API}/game_streaming/(client|diagnostics)$", "streaming"),
    ("GET", rf"^{API}/game_streaming/diagnostics$", "admin"),
    # preguntar a AI Brain solo lee; lo que proponga se ejecuta por su propia ruta
    ("POST", rf"^{API}/ai_brain/command$", "monitor"),
    # acceso remoto: encenderlo o cambiar de cuenta solo lo hace quien administra el PC
    ("POST", rf"^{API}/remote_access/", "admin"),
    ("PUT", rf"^{API}/gamepad/profiles/", "games"),
    ("DELETE", rf"^{API}/gamepad/profiles/", "games"),
    ("GET", rf"^{API}/", "monitor"),
]
_COMPILED = [(method, re.compile(pattern), scope) for method, pattern, scope in RULES]


def required_scope(method: str, path: str) -> str:
    for rule_method, pattern, scope in _COMPILED:
        if rule_method in ("*", method.upper()) and pattern.search(path):
            return scope
    return "admin"


def classify_address(host: str) -> str | None:
    """loopback / lan / tailscale, o None si la dirección no es de una red permitida."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return "loopback"
    if ip.version == 4 and ip in TAILSCALE_NET:
        return "tailscale"
    if ip.is_private and not ip.is_link_local and not ip.is_unspecified:
        return "lan"
    return None  # Internet pública u otra cosa: nunca se atiende
