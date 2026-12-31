"""Diagnóstico del entorno: qué hay realmente instalado en este PC.

Solo sondeos de lectura. Si algo no se detecta se informa como no detectado;
nunca se rellena con valores supuestos.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


def _run(cmd: list[str]) -> str | None:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


def nvidia_smi() -> list[dict]:
    """Lo que el controlador NVIDIA dice de sus tarjetas (nombre, memoria y versión del controlador).
    Lista vacía si no hay controlador NVIDIA o no responde."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    out = _run(
        [exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"]
    )
    gpus = []
    for line in (out or "").strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 3:
            continue
        name, mem, driver = parts
        gpus.append(
            {
                "name": name,
                "vram_total_mib": int(mem) if mem.isdigit() else None,
                "driver_version": driver,
            }
        )
    return gpus


def probe_gpu(list_adapters=None, nvidia=None) -> dict:
    """Todas las tarjetas gráficas del PC, sean del fabricante que sean.

    La lista y el fabricante salen de Windows (DXGI). Las NVIDIA se completan con lo que dice su
    controlador (nvidia-smi); de AMD e Intel la versión del controlador queda en None: no se supone.
    """
    from nexus_agent.modules.pc_control import gpu_windows

    try:
        cards = (list_adapters or gpu_windows.adapters)()
    except Exception:                      # sin DXGI no se inventa nada: quedan las que diga NVIDIA
        cards = []
    try:
        from_driver = list((nvidia or nvidia_smi)())
    except Exception:
        from_driver = []
    gpus = []
    for card in sorted(cards, key=lambda a: a.get("dedicated_bytes") or 0, reverse=True):
        entry = {
            "name": card["name"],
            "vendor": gpu_windows.VENDORS.get(card.get("vendor_id")),
            "vram_total_mib": round(card["dedicated_bytes"] / 2**20) if card.get("dedicated_bytes") else None,
            "driver_version": None,
            "source": "windows",
        }
        if card.get("vendor_id") == gpu_windows.NVIDIA_VENDOR_ID and from_driver:
            match = next((g for g in from_driver if g["name"] == card["name"]), from_driver[0])
            from_driver.remove(match)
            entry.update(vram_total_mib=match["vram_total_mib"] or entry["vram_total_mib"],
                         driver_version=match["driver_version"], source="windows+nvidia-smi")
        gpus.append(entry)
    # Tarjetas que el controlador NVIDIA conoce y Windows no listó (p. ej. si DXGI no respondió).
    gpus += [{**g, "vendor": "NVIDIA", "source": "nvidia-smi"} for g in from_driver]
    if not gpus:
        return {"detected": False, "detail": "Windows no informa de ninguna tarjeta gráfica"}
    return {"detected": True, "gpus": gpus}


def probe_tool(name: str, extra_paths: tuple[str, ...] = ()) -> dict:
    found = shutil.which(name)
    if not found:
        for candidate in extra_paths:
            if Path(os.path.expandvars(candidate)).is_file():
                found = os.path.expandvars(candidate)
                break
    return {"detected": bool(found), "path": found}


def probe_steam() -> dict:
    if sys.platform != "win32":
        return {"detected": False, "detail": "solo Windows"}
    from nexus_agent.modules.game_center.library import _steam_path_from_registry

    path = _steam_path_from_registry()
    return {"detected": path is not None, "path": str(path) if path else None}


def probe_epic() -> dict:
    base = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    manifests = Path(base) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    if not manifests.is_dir():
        return {"detected": False, "path": None}
    return {
        "detected": True,
        "path": str(manifests),
        "installed_manifests": len(list(manifests.glob("*.item"))),
    }


def probe_launchers(scanners=None) -> dict:
    """Una sonda por lanzador: si está en este PC, dónde y cuántos juegos suyos ve NEXUS.

    Steam y Epic conservan lo que ya decían. Un lanzador que falla lo dice en `detail`; no tumba el resto.
    """
    from nexus_agent.modules.game_center.library import default_scanners

    found = {"steam": probe_steam(), "epic": probe_epic()}
    try:
        scanners = scanners if scanners is not None else default_scanners()
    except Exception as exc:
        return {**found, "error": {"detected": False, "detail": str(exc)}}
    for scanner in scanners:
        entry = found.setdefault(scanner.launcher, {})
        try:
            if hasattr(scanner, "where"):
                detected, path = scanner.where()
                entry.update(detected=bool(detected), path=path)
            entry["games"] = len(scanner.games())
        except Exception as exc:
            entry.setdefault("detected", False)
            entry.update(games=None, detail=f"{type(exc).__name__}: {exc}")
    return found


def run_doctor() -> dict:
    return {
        "os": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
        },
        "python": platform.python_version(),
        "cpu": platform.processor() or None,
        "gpu": probe_gpu(),
        "tools": {
            "tailscale": probe_tool(
                "tailscale", (r"%ProgramFiles%\Tailscale\tailscale.exe",)
            ),
            "sunshine": probe_tool(
                "sunshine", (r"%ProgramFiles%\Sunshine\sunshine.exe",)
            ),
            "git": probe_tool("git"),
        },
        "launchers": probe_launchers(),
    }
