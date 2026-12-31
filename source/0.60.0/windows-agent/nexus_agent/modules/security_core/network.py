"""Red: direcciones en las que puede escuchar el agente, Tailscale y Wake-on-LAN."""

from __future__ import annotations

import ipaddress
import json
import shutil
import socket
import subprocess

import psutil

from .policy import classify_address


def local_addresses() -> list[dict]:
    """Direcciones IPv4 de interfaces activas en redes permitidas (LAN o Tailscale)."""
    stats = psutil.net_if_stats()
    found = []
    for name, addresses in psutil.net_if_addrs().items():
        if not stats.get(name) or not stats[name].isup:
            continue
        mac = next((a.address for a in addresses if a.family == psutil.AF_LINK), None)
        for addr in addresses:
            if addr.family != socket.AF_INET:
                continue
            kind = classify_address(addr.address)
            if kind in ("lan", "tailscale"):
                found.append({"interface": name, "address": addr.address, "network": kind,
                              "mac": mac, "netmask": addr.netmask})
    return found


def bind_addresses() -> list[str]:
    """Nunca 0.0.0.0: solo loopback y direcciones concretas de LAN/Tailscale."""
    return ["127.0.0.1"] + [a["address"] for a in local_addresses()]


def tailscale_status() -> dict:
    cli = shutil.which("tailscale")
    addresses = [a["address"] for a in local_addresses() if a["network"] == "tailscale"]
    return {
        "installed": cli is not None,
        "connected": bool(addresses),
        "addresses": addresses,
        "note": "" if addresses else (
            "Sin Tailscale activo el agente solo es accesible desde la red local. "
            "Para acceso remoto instala Tailscale en el PC y en el iPhone con la misma cuenta."
        ),
    }


def wake_on_lan_status() -> list[dict]:
    """Estado de 'Wake on Magic Packet' del controlador de cada adaptador LAN.

    Es solo la parte que Windows conoce: la BIOS/UEFI y el router también deben
    permitirlo, y eso no se puede comprobar desde aquí.
    """
    result = []
    for entry in local_addresses():
        if entry["network"] != "lan":
            continue
        enabled = None
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-NetAdapterPowerManagement -Name $args[0] -ErrorAction Stop | "
                 "Select-Object WakeOnMagicPacket | ConvertTo-Json -Compress",
                 entry["interface"]],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                value = json.loads(proc.stdout)["WakeOnMagicPacket"]
                # PowerShell serializa el enum como número (1 = Disabled, 2 = Enabled) o texto
                enabled = {1: False, 2: True, "Disabled": False, "Enabled": True}.get(value)
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
            pass
        result.append({
            "interface": entry["interface"],
            "mac": entry["mac"],
            "address": entry["address"],
            "wake_on_magic_packet": enabled,
            "note": "Windows no informa de este ajuste" if enabled is None else "",
        })
    return result


def wake_targets() -> list[dict]:
    """Adaptadores LAN con lo necesario para enviarles un paquete mágico."""
    targets = []
    for entry in wake_on_lan_status():
        mask = next((a.get("netmask") for a in local_addresses()
                     if a["interface"] == entry["interface"] and a["address"] == entry["address"]), None)
        broadcast = None
        if mask:
            try:
                net = ipaddress.ip_network(f"{entry['address']}/{mask}", strict=False)
                broadcast = str(net.broadcast_address)
            except ValueError:
                pass
        if entry["mac"]:
            targets.append({**entry, "mac": entry["mac"].replace("-", ":").upper(),
                            "broadcast": broadcast})
    return targets
