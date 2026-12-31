"""Ficha universal de un juego (0.41): qué es, con qué está hecho, dónde guarda sus ajustes, qué formatos y
protecciones tiene, qué escaladores trae y qué puede hacer NEXUS con él.

Vale para cualquier juego: si el motor es desconocido, la ficha dice qué se pudo averiguar y qué capacidades
de NEXUS quedan disponibles. Nada se da por compatible sin una prueba; cada dato lleva de dónde sale.
Solo lectura.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path

from . import binfo, catalog, ue_pak

MAX_FILES = 40_000
MAX_DEPTH = 11                    # los plugins de Unreal guardan sus DLL a 8-10 niveles
SKIP_DIRS = {"__pycache__", "$recycle.bin", "_commonredist", "directx", "redist", "redistributables", "prereqs"}

# Bibliotecas de escalado y generación de fotogramas que traen los juegos (nombre en minúsculas → qué es).
UPSCALER_DLLS = {
    "nvngx_dlss.dll": ("DLSS", "Superresolución DLSS (NVIDIA)"),
    "nvngx_dlssg.dll": ("DLSS", "Generación de fotogramas DLSS (NVIDIA)"),
    "nvngx_dlssd.dll": ("DLSS", "Reconstrucción de rayos DLSS (NVIDIA)"),
    "sl.interposer.dll": ("DLSS", "NVIDIA Streamline (DLSS y Reflex)"),
    "sl.reflex.dll": ("Reflex", "NVIDIA Reflex"),
    "nvlowlatencyvk.dll": ("Reflex", "NVIDIA Reflex (Vulkan)"),
    "amd_fidelityfx_upscaler_dx12.dll": ("FSR", "FSR (AMD)"),
    "amd_fidelityfx_framegeneration_dx12.dll": ("FSR", "Generación de fotogramas FSR (AMD)"),
    "amd_fidelityfx_dx12.dll": ("FSR", "FidelityFX (AMD)"),
    "amd_fidelityfx_vk.dll": ("FSR", "FidelityFX (AMD, Vulkan)"),
    "ffx_fsr2_api_x64.dll": ("FSR", "FSR 2 (AMD)"),
    "ffx_fsr2_api_dx12_x64.dll": ("FSR", "FSR 2 (AMD)"),
    "libxess.dll": ("XeSS", "XeSS (Intel)"),
    "libxess_dx11.dll": ("XeSS", "XeSS para DirectX 11 (Intel)"),
    "libxess_fg.dll": ("XeSS", "Generación de fotogramas XeSS (Intel)"),
    "igxess.dll": ("XeSS", "XeSS (Intel)"),
}
# Lo que la persona puede querer saber de un juego, en el orden del encargo.
CHECKLIST = ("Resolución", "Calidad general", "Sombras", "Texturas", "Antialiasing", "Iluminación", "Reflejos",
             "Distancia de dibujado", "Efectos", "Sincronización vertical", "Límite de FPS", "Cámara", "DLSS", "FSR",
             "XeSS", "Ray tracing", "Escala de resolución", "Generación de fotogramas", "Latencia", "HDR")
CONTAINER_SUFFIXES = {".pak", ".utoc", ".ucas", ".pck", ".vpk", ".archive", ".bundle", ".assets", ".unity3d", ".forge",
                      ".rpa", ".win", ".bnk", ".wem"}


def walk(root: Path) -> list[Path]:
    out: list[Path] = []
    base = len(Path(root).parts)
    for dirpath, dirnames, filenames in os.walk(root):
        if len(Path(dirpath).parts) - base >= MAX_DEPTH:
            dirnames[:] = []
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS]
        for name in filenames:
            out.append(Path(dirpath) / name)
            if len(out) >= MAX_FILES:
                return out
    return out


def steam_manifest(install_dir: Path) -> dict | None:
    """compilación y fecha de un juego de Steam (steamapps/appmanifest_<id>.acf)."""
    install_dir = Path(install_dir)
    steamapps = install_dir.parent.parent
    if steamapps.name.lower() != "steamapps":
        return None
    for acf in steamapps.glob("appmanifest_*.acf"):
        try:
            text = acf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        values = dict(re.findall(r'"(appid|name|installdir|buildid|LastUpdated)"\s+"([^"]*)"', text))
        if values.get("installdir", "").lower() == install_dir.name.lower():
            return values
    return None


def _engine_version(engine: dict, files: list[Path], main_exe: Path | None) -> dict:
    name = engine.get("name")
    out: dict = {"version": None, "source": None, "formats": {}}
    if name == "Unreal Engine":
        paks = [p for p in files if p.suffix.lower() == ".pak" and "paks" in (x.lower() for x in p.parts)]
        tocs = [p for p in files if p.suffix.lower() == ".utoc"]
        pak_versions = sorted({f["version"] for f in (ue_pak.footer(p) for p in paks[:60]) if f})
        toc_versions = sorted({h["version"] for h in (binfo.utoc_header(p) for p in tocs[:60]) if h})
        if pak_versions:
            out["formats"][".pak"] = pak_versions
        if toc_versions:
            out["formats"][".utoc"] = toc_versions
        shipping = engine.get("shipping_exe") and engine.get("project_dir") and             Path(engine["project_dir"]) / "Binaries" / "Win64" / engine["shipping_exe"]
        for exe in [x for x in (shipping, main_exe) if x and Path(x).is_file()][:1]:
            found = binfo.scan(Path(exe), binfo.UE_RELEASE)
            if found:
                out["version"] = found[0].replace("++", "").replace("+Release-", " ")
                out["source"] = f"cadena del motor en {Path(exe).name}"
        if not out["version"]:
            out["note"] = ("La versión exacta del motor no aparece en claro en el ejecutable (puede ir protegido); "
                           "los formatos de sus paquetes sí se leen.")
    elif name == "Unity":
        # Primero la cabecera de los datos del juego («2019.4.19f1»); la DLL da solo números.
        ggm = next((p for p in files if p.name.lower() in ("globalgamemanagers", "data.unity3d")), None)
        if ggm:
            with ggm.open("rb") as f:
                m = re.search(rb"(20[0-9]{2}|[56])\.[0-9]+\.[0-9]+[abfp][0-9]+", f.read(512))
            if m:
                out["version"], out["source"] = m.group(0).decode(), ggm.name
        player = next((p for p in files if p.name.lower() == "unityplayer.dll"), None)
        if not out["version"] and player:
            info = binfo.pe_version(player)
            text = info.get("ProductVersion") or info.get("FileVersion")
            if text:
                out["version"], out["source"] = text.split(" ")[0], "versión de UnityPlayer.dll"
        out["backend"] = ("IL2CPP (código compilado a nativo)" if any(p.name.lower() == "gameassembly.dll" for p in files)
                          else "Mono (.NET)" if any(p.name.lower() == "assembly-csharp.dll" for p in files) else None)
    elif name == "Godot" and main_exe:
        found = binfo.scan(main_exe, (binfo.GODOT_VERSION,))
        if found:
            out["version"], out["source"] = found[0], main_exe.name
    elif name == "Ren'Py":
        vc = next((p for p in files if p.name.lower() == "vc_version.py" and p.parent.name.lower() == "renpy"), None)
        try:
            text = vc.read_bytes()[:4096] if vc else b""
        except OSError:
            text = b""
        if text:
            m = re.search(rb"version\s*=\s*u?['\"]([0-9][0-9.]+)['\"]", text)
            if m:
                out["version"], out["source"] = m.group(1).decode(), "renpy/vc_version.py"
    if name and not out["version"] and "note" not in out:
        out["note"] = "NEXUS no ha podido leer la versión de este motor en sus archivos: no se supone ninguna."
    return out


def _head(path: Path) -> bytes:
    try:
        with path.open("rb") as f:
            return f.read(8)
    except OSError:
        return b""


def _containers(files: list[Path]) -> list[dict]:
    rows: dict[str, dict] = {}

    def add(kind: str, path: Path, **flags) -> None:
        row = rows.setdefault(kind, {"type": kind, "files": 0, "bytes": 0, "encrypted": 0, "compressed": 0, "signed": 0,
                                     "examples": []})
        row["files"] += 1
        try:
            row["bytes"] += path.stat().st_size
        except OSError:
            pass
        for key in ("encrypted", "compressed", "signed"):
            row[key] += 1 if flags.get(key) else 0
        if len(row["examples"]) < 3:
            row["examples"].append(path.name)

    for p in files:
        suffix = p.suffix.lower()
        if suffix not in CONTAINER_SUFFIXES:
            continue
        if suffix == ".pak":
            foot = ue_pak.footer(p)
            if foot:
                add("Unreal .pak", p, encrypted=foot["index_encrypted"],
                    compressed=any(n for n in foot["compression"] if n))
            elif p.name.lower().endswith(".pak") and "cef" in str(p).lower():
                add("Chromium/CEF .pak (navegador integrado)", p)
            else:
                add(".pak de otro motor", p)
        elif suffix == ".utoc":
            h = binfo.utoc_header(p)
            if h:
                add("Unreal IoStore (.utoc/.ucas)", p, **h)
        elif suffix == ".ucas":
            continue                      # van con su .utoc
        elif suffix in (".bundle", ".assets", ".unity3d"):
            add("Unity", p)
        elif suffix in (".archive", ".pck", ".vpk", ".win", ".bnk"):
            # La extensión sola no basta: cada uno se confirma por su firma.
            head = _head(p)
            kind = {b"RDAR": "REDengine .archive", b"GDPC": "Godot .pck", b"AKPK": "Wwise .pck (sonido)",
                    b"\x34\x12\xaa\x55": "Valve .vpk", b"FORM": "GameMaker data.win", b"BKHD": "Wwise (sonido)"}.get(head[:4])
            add(kind or f"{suffix} sin firma conocida", p)
        else:
            add({".pck": "Godot .pck / Wwise .pck", ".vpk": "Valve .vpk", ".archive": "REDengine .archive",
                 ".forge": "Anvil .forge", ".rpa": "Ren'Py .rpa", ".win": "GameMaker data.win",
                 ".bnk": "Wwise (sonido)", ".wem": "Wwise (sonido)"}[suffix], p)
    return sorted(rows.values(), key=lambda r: -r["bytes"])


def _upscalers(files: list[Path]) -> list[dict]:
    seen: dict[str, dict] = {}
    for p in files:
        info = UPSCALER_DLLS.get(p.name.lower())
        if not info or p.name.lower() in seen:
            continue
        version = binfo.pe_version(p).get("FileVersion", "").replace(",", ".").replace(" ", "")
        seen[p.name.lower()] = {"family": info[0], "name": info[1], "file": p.name, "version": version or None}
    return sorted(seen.values(), key=lambda r: (r["family"], r["name"]))


def _config_files(report: dict) -> list[dict]:
    out = []
    for item in report.get("config_files") or []:
        row = {k: item.get(k) for k in ("name", "path", "role", "format", "entries")}
        if item.get("opaque") or item.get("format") in ("binario", "gvas", None) or not item.get("entries"):
            try:
                row["content"] = binfo.content_kind(binfo.sample(Path(item["path"])))
            except OSError:
                row["content"] = "sin acceso"
        out.append(row)
    return out


def _settings(report: dict) -> dict:
    settings = report.get("settings") or []
    by_cat: dict[str, Counter] = {}
    for s in settings:
        by_cat.setdefault(s.get("category") or "Otros", Counter())[s.get("state")] += 1
    writable = (catalog.MODIFIABLE, catalog.ACCEPTED, catalog.VERIFIED)
    checklist = []
    for cat in CHECKLIST:
        counts = by_cat.get(cat, Counter())
        checklist.append({"category": cat, "found": sum(counts.values()), "modifiable": sum(counts[s] for s in writable),
                          "menu_only": counts[catalog.MENU_ONLY]})
    return {"total": len(settings), "modifiable": sum(1 for s in settings if s.get("state") in writable),
            "confirmed": sum(1 for s in settings if s.get("state") in (catalog.ACCEPTED, catalog.VERIFIED)),
            "by_category": {k: dict(v) for k, v in sorted(by_cat.items())}, "checklist": checklist}


YES, UNTESTED, NO = "confirmed", "untested", "no"   # códigos, no textos


def _engine_status(engine: dict, tests: list[dict]) -> tuple[str, str]:
    """Variables del motor: solo «sí» si una prueba midió un cambio claro de FPS. Que el archivo conserve el valor
    no basta (Phantom Blade Zero lo conservaba y no cambiaba nada)."""
    if engine.get("name") != "Unreal Engine":
        return NO, "No aplica a este motor"
    clear = [t for t in tests if t.get("fps_delta") is not None and t.get("fps_before")
             and abs(t["fps_delta"]) >= max(3.0, t["fps_before"] * 0.05)]
    if clear:
        return YES, f"{len(clear)} de {len(tests)} pruebas cambiaron los FPS de forma clara en este juego"
    if tests:
        return UNTESTED, (f"{len(tests)} pruebas sin un cambio claro de FPS: no está confirmado que el juego las obedezca")
    return UNTESTED, "Juego de Unreal, sin ninguna variable probada todavía; cada una se mide y lleva su aviso de riesgo"


def build(game, report: dict, *, modes: dict, risk_context: dict, assessments: list[dict], main_exe: Path | None,
          launcher_name: str, engine_tests: list[dict] | None = None) -> dict:
    install = Path(game.install_dir)
    files = walk(install) if install.is_dir() else []
    engine = report.get("engine") or {}
    version = binfo.pe_version(main_exe) if main_exe else {}
    steam = steam_manifest(install) if getattr(game, "launcher", "") == "steam" else None
    engine_info = _engine_version(engine, files, main_exe)
    settings = _settings(report)
    containers = _containers(files)
    upscalers = _upscalers(files)
    methods = report.get("methods") or {}
    configs = _config_files(report)
    encrypted_configs = [c for c in configs if c.get("content") == "cifrado (probable)"]
    capabilities = [
        {"name": "Leer los ajustes del juego", "ok": settings["total"] > 0,
         "detail": f"{settings['total']} ajustes en {len(configs)} archivos" if settings["total"] else
         "No se encontró ningún archivo de ajustes legible"},
        {"name": "Cambiar los ajustes del juego",
         "status": YES if settings["confirmed"] else UNTESTED if settings["modifiable"] else NO,
         "detail": f"{settings['confirmed']} comprobados en este juego (los conserva al abrirlo) y "
                   f"{settings['modifiable'] - settings['confirmed']} sin comprobar" if settings["confirmed"] else
         f"{settings['modifiable']} ajustes con un mecanismo de escritura seguro, sin comprobar todavía que el juego los "
         "respete" if settings["modifiable"] else
         ("Hay ajustes, pero el juego no los acepta desde fuera o no se pueden escribir con seguridad"
          if settings["total"] else "Sin ajustes que cambiar desde fuera")},
        dict(zip(("name", "status", "detail"), ("Variables del motor (Engine.ini)",
                                                *_engine_status(engine, engine_tests or [])))),
        {"name": "Controlador de la gráfica", "ok": bool((methods.get("gpu_driver") or {}).get("available")
                                                          or (methods.get("nvidia") or {}).get("available")),
         "detail": "Ajustes por juego del controlador, sin tocar el juego"},
        {"name": "Windows por juego", "ok": bool((methods.get("windows") or {}).get("available")),
         "detail": "Tarjeta gráfica preferida y presentación en ventana"},
        {"name": "Medir FPS", "ok": True, "detail": "Al jugar, con PresentMon (no toca el juego)"},
    ]
    for c in capabilities:                       # «ok» solo si está confirmado; «status» dice el matiz
        c.setdefault("status", YES if c.get("ok") else NO)
        c["ok"] = c["status"] == YES
    unknown = []
    if not engine.get("name"):
        unknown.append("Motor no reconocido: NEXUS solo usa lo genérico (archivos de ajustes, controlador y Windows).")
    if encrypted_configs:
        unknown.append("Algunos archivos de ajustes parecen cifrados: esos ajustes solo se cambian desde el menú del juego.")
    if any(c["encrypted"] for c in containers):
        unknown.append("Hay contenedores cifrados: no se abren (no se buscan claves ni se descifra).")
    if len(files) >= MAX_FILES:
        unknown.append(f"La carpeta del juego tiene más de {MAX_FILES} archivos y la ficha revisó solo esos: puede "
                       "faltar algún escalador o contenedor en la lista.")
    return {
        "game": {"id": game.id, "name": game.name, "launcher": launcher_name, "app_id": getattr(game, "app_id", None),
                 "install_dir": str(install)},
        "version": {"executable": version, "executable_file": main_exe.name if main_exe else None,
                    "steam_build": (steam or {}).get("buildid")},
        "engine": {"name": engine.get("name"), "project": engine.get("project"), "company": engine.get("company"),
                   "evidence": engine.get("evidence"), **engine_info},
        "play": {"modes": modes, "mode_text": risk_context["mode_text"], "anticheat": risk_context["anticheat"],
                 "policy_url": risk_context.get("policy_url"), "documentation": risk_context.get("documentation")},
        "config_files": configs,
        "encrypted_config_files": [c["name"] for c in encrypted_configs],
        "containers": containers,
        "upscalers": upscalers,
        "settings": settings,
        "capabilities": capabilities,
        "risks": assessments,
        "limits": unknown,
        "files_scanned": len(files),
    }
