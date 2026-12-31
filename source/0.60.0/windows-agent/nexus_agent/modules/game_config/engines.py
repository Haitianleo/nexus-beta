"""Identificación del motor de un juego por las huellas que deja en su carpeta.

Se miran nombres de archivos y carpetas y, como mucho, los primeros bytes de un archivo (su firma);
no se ejecuta nada.
Cada resultado lleva la evidencia en la que se basa, y «desconocido» es una
respuesta válida.
"""

from __future__ import annotations

import os
from pathlib import Path

SKIP_EXE = ("crash", "unins", "redist", "setup", "launcher", "easyanticheat", "battleye", "vc_redist",
            "dxsetup", "prereq", "bootstrap", "report", "helper", "cef", "overlay", "installer", "updater")


def _children(path: Path) -> list[Path]:
    try:
        return list(path.iterdir())
    except OSError:
        return []


def _starts_with(path: Path, magic: bytes) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(len(magic)) == magic
    except OSError:
        return False


def _shipping_exe(project_dir: Path) -> Path | None:
    """<Proyecto>/Binaries/Win64/*-Win64-Shipping.exe, el ejecutable de un juego Unreal empaquetado."""
    binaries = project_dir / "Binaries" / "Win64"
    return next((c for c in sorted(_children(binaries)) if c.name.lower().endswith("-win64-shipping.exe")), None)


def unreal_project(install_dir: Path) -> dict | None:
    """ProjectName de un juego Unreal: la carpeta padre de Binaries (o la que tiene Content/Paks).

    Se mira <instalación>/* y, para los lanzadores que anidan el juego, <instalación>/*/*.
    """
    levels = [[p for p in _children(install_dir) if p.is_dir()]]
    levels.append([c for p in levels[0][:40] if p.name.lower() != "engine" for c in _children(p) if c.is_dir()])
    for folders in levels:
        for folder in folders:
            if folder.name.lower() == "engine":
                continue
            exe = _shipping_exe(folder)
            if exe:
                return {"project": folder.name, "project_dir": str(folder), "shipping_exe": exe.name,
                        "evidence": f"{folder.name}\\Binaries\\Win64\\{exe.name}"}
        for folder in folders:
            if folder.name.lower() != "engine" and (folder / "Content" / "Paks").is_dir():
                return {"project": folder.name, "project_dir": str(folder),
                        "evidence": f"{folder.name}\\Content\\Paks"}
    return None


def unity_app_info(data_dir: Path) -> tuple[str, str] | None:
    """(Company, Product) de <juego>_Data/app.info: línea 1 la empresa, línea 2 el producto."""
    try:
        lines = (data_dir / "app.info").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    lines = [line.strip() for line in lines]
    if len(lines) >= 2 and lines[0] and lines[1]:
        return lines[0], lines[1]
    return None


def detect_engine(install_dir: Path) -> dict:
    """{'name', 'evidence', 'project'} y, si se conocen, 'company', 'project_dir' y 'shipping_exe'.

    name es None si no se reconoce.
    """
    top = {p.name.lower(): p for p in _children(install_dir)}

    def result(name, evidence, project=None, **extra):
        return {"name": name, "evidence": evidence, "project": project,
                **{k: v for k, v in extra.items() if v is not None}}

    unreal = unreal_project(install_dir)
    if unreal:
        return result("Unreal Engine", unreal["evidence"], unreal["project"], project_dir=unreal["project_dir"],
                      shipping_exe=unreal.get("shipping_exe"))
    if "engine" in top and top["engine"].is_dir():
        projects = [p for p in top.values()
                    if p.is_dir() and p.name.lower() != "engine" and (p / "Binaries").is_dir()]
        if projects:
            return result("Unreal Engine", f"carpetas Engine y {projects[0].name}\\Binaries", projects[0].name,
                          project_dir=str(projects[0]))
    data_dirs = [p for name, p in top.items() if name.endswith("_data") and p.is_dir()]
    if "unityplayer.dll" in top or any((d / "globalgamemanagers").exists() or (d / "data.unity3d").exists()
                                       for d in data_dirs):
        info = next((i for i in (unity_app_info(d) for d in data_dirs) if i), None)
        if info:
            return result("Unity", "UnityPlayer.dll o carpeta <juego>_Data, con app.info", info[1], company=info[0])
        product = data_dirs[0].name[:-5] if data_dirs else None
        return result("Unity", "UnityPlayer.dll o carpeta <juego>_Data", product)
    if any(name.startswith("re_chunk_") for name in top):
        return result("RE Engine", "paquetes re_chunk_*.pak")
    if (install_dir / "archive" / "pc" / "content").is_dir() or ("r6" in top and (install_dir / "bin" / "x64").is_dir()):
        return result("REDengine", "carpetas archive\\pc\\content o r6")
    if any(name.endswith(".resources") for name in top) or any(
            c.suffix.lower() == ".resources" for c in _children(install_dir / "base")):
        return result("id Tech", "archivos .resources")
    if any(name.endswith(".pck") for name in top):
        return result("Godot", "paquete .pck junto al ejecutable")
    if any(name in ("cryrenderd3d11.dll", "crysystem.dll") for name in top) or (install_dir / "Bin64" / "CrySystem.dll").exists():
        return result("CryEngine", "bibliotecas CrySystem")
    if "game" in top and (install_dir / "game" / "bin" / "win64").is_dir():
        return result("Source 2", "carpeta game\\bin\\win64")
    if any(name.endswith(".vpk") for name in top) or any(
            c.suffix.lower() == ".vpk" for sub in top.values() if sub.is_dir() for c in _children(sub)[:60]):
        return result("Source", "paquetes .vpk")
    if "data.win" in top and _starts_with(top["data.win"], b"FORM"):
        return result("GameMaker", "data.win con la cabecera FORM")
    if "renpy" in top and top["renpy"].is_dir():
        return result("Ren'Py", "carpeta renpy")
    # Lanzadores que anidan el juego un nivel más abajo
    for sub in list(top.values())[:40]:
        if sub.is_dir():
            nested = detect_engine_shallow(sub)
            if nested:
                return result(nested[0], f"{nested[1]} (en {sub.name})", nested[2], company=nested[3])
    return result(None, "sin huellas de un motor conocido")


def detect_engine_shallow(folder: Path):
    names = {p.name.lower(): p for p in _children(folder)}
    if "unityplayer.dll" in names:
        data = next((p for n, p in names.items() if n.endswith("_data") and p.is_dir()), None)
        info = unity_app_info(data) if data else None
        return "Unity", "UnityPlayer.dll", info[1] if info else None, info[0] if info else None
    if "engine" in names and any((p / "Binaries").is_dir() for p in names.values()
                                 if p.is_dir() and p.name.lower() != "engine"):
        project = next(p.name for p in names.values()
                       if p.is_dir() and p.name.lower() != "engine" and (p / "Binaries").is_dir())
        return "Unreal Engine", "carpetas Engine y Binaries", project, None
    return None


SKIP_EXE_DIRS = {"engine", "easyanticheat", "battleye", "redist", "_commonredist", "directx", "prereqs",
                 "compiler", "tools", "support", "__installer", "bonusapp"}


# Una pista del lanzador tampoco vale si por su nombre es un auxiliar o el arranque del antitrampas.
HINT_SKIP = SKIP_EXE + ("start_protected_game",)


def hinted_executables(install_dir: Path, hints) -> list[Path]:
    """Los ejecutables que nombra el lanzador (rutas relativas a la instalación) que existen de verdad.

    Solo se acepta un .exe que esté dentro de la carpeta del juego: una pista que salga de ella
    (con «..» o con una ruta completa) se ignora. No se abre ni se ejecuta nada.
    """
    base = os.path.normcase(os.path.normpath(str(install_dir)))
    found: list[Path] = []
    for hint in hints or ():
        if not isinstance(hint, str) or not hint.strip().strip('"'):
            continue
        candidate = Path(os.path.normpath(os.path.join(str(install_dir), hint.strip().strip('"'))))
        lowered = candidate.name.lower()
        if (os.path.normcase(str(candidate)).startswith(base + os.sep) and lowered.endswith(".exe")
                and not any(word in lowered for word in HINT_SKIP) and candidate.is_file()):
            found.append(candidate)
    return found


def find_executables(install_dir: Path, engine: dict, limit: int = 3, max_depth: int = 5,
                     hints: tuple[str, ...] = ()) -> list[Path]:
    """Ejecutables del juego, el principal primero.

    El ejecutable real de un juego es, con mucha diferencia, el más grande de su
    carpeta; los auxiliares (informes de fallos, instaladores, herramientas) se
    descartan por nombre, por carpeta y por tamaño relativo.

    Las pistas del lanzador (`hints`) que existan van delante: el lanzador sabe qué abre, y «el
    más grande» falla cuando al lado hay un editor o una herramienta. La excepción es Unreal: lo
    que abre el lanzador suele ser un arranque pequeño en la raíz y el que dibuja el juego es
    <Proyecto>/Binaries/Win64/*-Win64-Shipping.exe, que sigue siendo el primero.
    """
    usual = _largest_executables(install_dir, max_depth)
    hinted = hinted_executables(install_dir, hints)
    if not hinted:
        return usual[:limit]
    shipping = str((engine or {}).get("shipping_exe") or "").lower()
    ordered: dict[str, Path] = {}
    for path in [p for p in usual if shipping and p.name.lower() == shipping] + hinted + usual:
        ordered.setdefault(path.name.lower(), path)
    return list(ordered.values())[:limit]


def _largest_executables(install_dir: Path, max_depth: int) -> list[Path]:
    """Los ejecutables que parecen del juego, de mayor a menor (ver find_executables)."""
    found: list[tuple[int, Path]] = []
    pending = [(install_dir, 0)]
    while pending:
        folder, depth = pending.pop()
        for item in _children(folder):
            lowered = item.name.lower()
            if item.is_dir():
                if depth < max_depth and lowered not in SKIP_EXE_DIRS and not lowered.startswith("."):
                    pending.append((item, depth + 1))
            elif lowered.endswith(".exe") and not any(word in lowered for word in SKIP_EXE):
                try:
                    found.append((item.stat().st_size, item))
                except OSError:
                    continue
    if not found:
        return []
    found.sort(key=lambda pair: pair[0], reverse=True)
    biggest = found[0][0]
    unique: dict[str, Path] = {}
    for size, path in found:
        if size >= biggest * 0.2 or path.parent == install_dir and size >= 200_000 and len(unique) < 2:
            unique.setdefault(path.name.lower(), path)
    return list(unique.values())
