"""Xbox app, PC Game Pass y Microsoft Store (juegos GDK).

- Qué juegos hay: los nombres de valor de HKLM\\SOFTWARE\\Microsoft\\GamingServices\\PackageRepository\\Package.
  Cada nombre es un PackageFullName (`Nombre_Versión_Arquitectura_IdRecurso_IdEditor`).
- Dónde están: el valor `Path` de …\\AppModel\\PackageRepository\\Packages\\<PackageFullName>.
- En la carpeta, `MicrosoftGame.config` (nombre, ejecutables, logotipos) o, si no, `AppxManifest.xml`.
- Se abren con `shell:AppsFolder\\<PackageFamilyName>!<IdApp>`.

Con la instalación de archivos planos (C:\\XboxGames) todo se lee sin permisos de administrador,
salvo los ejecutables, que siguen cifrados: NEXUS no los abre ni los descifra.
"""

from __future__ import annotations

import os
from pathlib import Path

from ..library import Game, safe_id
from ..registry import HKLM
from .common import LOG, attribute, existing_dir, find_all, read_xml

REPOSITORY = r"SOFTWARE\Microsoft\GamingServices\PackageRepository\Package"
PACKAGES = (r"SOFTWARE\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel"
            r"\PackageRepository\Packages")
# Carpetas de datos del juego en %LOCALAPPDATA%\Packages\<PackageFamilyName>. «SystemAppData\wgs»
# (partidas en la nube, binario) no está en la lista a propósito: nunca se toca.
DATA_FOLDERS = ("LocalState", "LocalCache\\Local", "LocalCache\\Roaming", "RoamingState")
LOGOS = ("Square480x480Logo", "Square150x150Logo", "StoreLogo", "SplashScreenImage")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


def family_name(full_name: str) -> str | None:
    """PackageFamilyName = `Nombre_IdEditor`: el primer y el último trozo del PackageFullName."""
    parts = str(full_name).split("_")
    if len(parts) < 5 or not parts[0] or not parts[-1]:
        return None
    return f"{parts[0]}_{parts[-1]}"


def find_logo(base: Path, declared: str) -> Path | None:
    """La imagen que nombra el manifiesto. En disco puede llevar calificadores de escala
    (`Logo.png` → `Logo.scale-200.png`): se busca `<nombre>*.<ext>` en su carpeta, la mayor."""
    if not declared:
        return None
    target = Path(os.path.normpath(os.path.join(str(base), declared)))
    if not str(target).lower().startswith(str(base).lower()) or target.suffix.lower() not in IMAGE_SUFFIXES:
        return None
    try:
        if target.is_file():
            return target
        options = [p for p in target.parent.glob(f"{target.stem}*{target.suffix}") if p.is_file()]
        return max(options, key=lambda p: p.stat().st_size) if options else None
    except OSError:
        return None


class XboxScanner:
    launcher = "xbox"

    def __init__(self, registry, local_appdata: Path | None = None) -> None:
        self.registry = registry
        self.local_appdata = Path(local_appdata or os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        self._covers: dict[str, Path | None] = {}

    def where(self) -> tuple[bool, str | None]:
        return self.registry.exists(HKLM, REPOSITORY, 64), None

    def _package_names(self) -> list[str]:
        names = list(self.registry.values(HKLM, REPOSITORY, 64))
        return names or list(self.registry.values(HKLM, REPOSITORY))

    def _package_path(self, full_name: str) -> Path | None:
        key = f"{PACKAGES}\\{full_name}"
        return existing_dir(self.registry.value(HKLM, key, "Path", 64) or self.registry.value(HKLM, key, "Path"))

    def _describe(self, base: Path) -> dict | None:
        """{name, exes: [(ruta, id)], logos: [rutas]} del juego que hay en `base`, o None si no hay manifiesto."""
        config = read_xml(base / "MicrosoftGame.config")
        if config is not None:
            visuals = next(iter(find_all(config, "ShellVisuals")), None)
            exes = [(attribute(node, "Name"), attribute(node, "Id")) for node in find_all(config, "Executable")]
            return {"name": attribute(visuals, "DefaultDisplayName"),
                    "exes": [(name, app_id) for name, app_id in exes if name or app_id],
                    "logos": [attribute(visuals, key) for key in LOGOS]}
        manifest = read_xml(base / "AppxManifest.xml")
        if manifest is None:
            return None
        display = next((node.text or "" for node in find_all(manifest, "DisplayName")), "").strip()
        apps = [(attribute(node, "Executable"), attribute(node, "Id")) for node in find_all(manifest, "Application")]
        logo = next((node.text or "" for node in find_all(manifest, "Logo")), "").strip()
        return {"name": display, "exes": [(exe, app_id) for exe, app_id in apps if exe or app_id], "logos": [logo]}

    def _data_dirs(self, family: str) -> tuple[Path, ...]:
        root = self.local_appdata / "Packages" / family
        return tuple(folder for folder in (root / name for name in DATA_FOLDERS) if folder.is_dir())

    def games(self) -> list[Game]:
        found: list[Game] = []
        covers: dict[str, Path | None] = {}
        for full_name in self._package_names():
            family = family_name(full_name)
            path = self._package_path(full_name) if family else None
            if not family or path is None:
                continue
            base, info = None, None
            try:
                for folder in (path, path / "Content"):       # el manifiesto, junto al juego o en Content\
                    described = self._describe(folder) if folder.is_dir() else None
                    if described is not None:
                        base, info = folder, described
                        break
            except OSError as exc:                    # p. ej. WindowsApps sin permiso de lectura
                LOG.info("[capa 1] Xbox: no se pudo leer %s: %s", path, exc)
                continue
            if base is None or info is None:
                continue
            exe_name, app_id = next(iter(info["exes"]), ("", ""))
            install = base
            # Si el ejecutable no está junto al manifiesto sino en Content\, la carpeta del juego es esa.
            if exe_name and not (base / exe_name).is_file() and (base / "Content" / exe_name).is_file():
                install = base / "Content"
            name = info["name"]
            if not name or name.lower().startswith("ms-resource:"):
                # sin nombre legible en el manifiesto: el de la carpeta (C:\XboxGames\<Juego>\Content)
                name = path.parent.name if path.name.lower() == "content" else path.name
            covers[family] = next((logo for logo in (find_logo(base, item) for item in info["logos"]) if logo), None)
            found.append(Game(
                f"xbox-{safe_id(family)}", name, self.launcher, family, install,
                f"shell:AppsFolder\\{family}!{app_id}" if app_id else "",
                exe_hints=tuple(name for name, _ in info["exes"] if name),
                package_family=family, data_dirs=self._data_dirs(family)))
        self._covers = covers
        return found

    def has_cover(self, app_id: str) -> bool:
        return bool(self.cover(app_id))

    def cover(self, app_id: str) -> Path | None:
        """El logotipo que trae el propio juego (no se descarga nada)."""
        if app_id not in self._covers:
            self.games()
        return self._covers.get(app_id)
