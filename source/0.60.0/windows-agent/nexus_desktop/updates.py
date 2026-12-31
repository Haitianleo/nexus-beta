"""Aviso de versión nueva y contador de uso anónimo de NEXUS Desktop.

- Versión nueva: al abrir la ventana, y después cada 30 minutos como mucho, se mira en las
  publicaciones de la beta en GitHub si hay una versión más alta (0.40.1; antes, una vez al día).
  No se envía nada de la persona. Se puede apagar.
- Contador de uso: solo si la persona lo acepta. Mientras NEXUS está abierto, cada 5 minutos
  envía un número al azar que identifica este PC (sin relación con la persona) y la versión.
  Nada más. Sirve para saber cuántas personas usan NEXUS. Se puede apagar cuando se quiera, y
  al apagarlo se borra ese número.
"""

from __future__ import annotations

import re

RELEASES_API = "https://api.github.com/repos/Haitianleo/nexus-beta/releases?per_page=10"
RELEASES_PAGE = "https://github.com/Haitianleo/nexus-beta/releases"
CHECK_EVERY = 30 * 60            # como mucho una consulta cada 30 minutos (y siempre al abrir la ventana)
PING_EVERY = 5 * 60              # «sigo aquí», mientras NEXUS está abierto
# Formulario de Google del autor que recibe el aviso; sus respuestas van a una hoja que cuenta.
# Estadísticas anónimas (Cloudflare Worker «nexus-stats», plan gratuito): POST /ping.
STATS_URL = "https://nexus-stats.nexus-ai-stats.workers.dev"
USER_AGENT = "NEXUS-Desktop"     # sin datos de la persona ni del equipo

_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)")
_RELEASE_PAGE = re.compile(r"^https://github\.com/Haitianleo/nexus-beta/releases(/tag/[A-Za-z0-9._\-]{1,60})?$")


def parse(text) -> tuple[int, int, int] | None:
    match = _VERSION.match(str(text or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def is_newer(latest, current) -> bool:
    a, b = parse(latest), parse(current)
    return bool(a and b and a > b)


def newest(releases, prefix: str | None = None) -> dict | None:
    """La versión más alta publicada (los borradores no cuentan)."""
    best = None
    for release in releases if isinstance(releases, list) else []:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        version = parse(release.get("tag_name"))
        if version and (best is None or version > best[0]):
            best = (version, release)
    if best is None:
        return None
    url = str(best[1].get("html_url") or "")
    version = ".".join(str(n) for n in best[0])
    return {"version": version, "url": url if is_release_page(url) else RELEASES_PAGE,
            "body": str(best[1].get("body") or "")[:20000],
            **release_files(best[1], version, prefix or DOWNLOAD_PREFIX)}


def is_release_page(url) -> bool:
    return isinstance(url, str) and bool(_RELEASE_PAGE.match(url))


# ---- actualizar desde la app (etapa 4): notas en dos idiomas, instalador y su huella SHA-256

DOWNLOAD_PREFIX = "https://github.com/Haitianleo/nexus-beta/releases/download/"
LATER_SECONDS = 24 * 3600        # «Más tarde»: vuelve a avisar pasado un día
MAX_INSTALLER_BYTES = 600 * 2**20
_SECTION = re.compile(r"^##\s*(Español|Espanol|English|Inglés)\s*$", re.IGNORECASE | re.MULTILINE)
_SHA = re.compile(r"\b([0-9a-fA-F]{64})\b")


def installer_name(version: str) -> str:
    return f"NEXUS-Setup-{version}.exe"


def release_files(release: dict, version: str, prefix: str = DOWNLOAD_PREFIX) -> dict:
    """{"installer": url, "sha256": url} de una publicación; solo direcciones de la beta oficial."""
    wanted = {installer_name(version): "installer", installer_name(version) + ".sha256": "sha256"}
    found = {}
    for asset in release.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        kind, url = wanted.get(asset.get("name")), str(asset.get("browser_download_url") or "")
        if kind and url.startswith(prefix) and ".." not in url:
            found[kind] = url
    return found


def notes_for(body, language: str) -> str:
    """Las notas de la versión en el idioma de la ventana: secciones «## Español» y «## English».
    Sin secciones, el texto entero; sin la del idioma, la otra."""
    text = str(body or "").replace("\r\n", "\n").strip()
    marks = list(_SECTION.finditer(text))
    if not marks:
        return text[:6000]
    sections = {}
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        key = "en" if mark.group(1).lower() in ("english", "inglés") else "es"
        sections[key] = text[mark.end():end].strip()
    want = "en" if str(language or "").lower().startswith("en") else "es"
    return (sections.get(want) or sections.get("es") or sections.get("en") or "")[:6000]


def sha256_from(text, filename: str) -> str | None:
    """La huella de un archivo .sha256 («<huella>  NEXUS-Setup-x.exe» o solo la huella)."""
    for line in str(text or "").splitlines():
        match = _SHA.search(line)
        if match and (filename.lower() in line.lower() or len(line.split()) == 1):
            return match.group(1).lower()
    return None
