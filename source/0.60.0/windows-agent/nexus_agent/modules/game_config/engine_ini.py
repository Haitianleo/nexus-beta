"""Engine.ini de usuario de Unreal: variables del motor en [SystemSettings].

Unreal lo lee al arrancar, sin pasar por el menú del juego. Es un archivo de configuración
del jugador, no un archivo protegido. Que un juego lo obedezca hay que demostrarlo juego a
juego: aquí solo se lee, se escribe conservando lo demás y se devuelve a como estaba.

No es solo de NEXUS: el jugador puede editarlo a mano y muchos juegos guardan ahí sus propias
opciones (Mortal Shell II escribe su generación de fotogramas y Reflex en [ConsoleVariables]).
Por eso, al deshacer, NEXUS solo devuelve el archivo byte a byte si nadie lo tocó desde la
última vez que lo escribió; si alguien lo cambió, quita únicamente las líneas de NEXUS.
"""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

SECTION = "[SystemSettings]"       # la de siempre; `doors.py` explica las demás
MARK = '; Written by NEXUS (engine variables). "Restore everything" in NEXUS removes these lines.'
OLD_MARKS = ("; Escrito por NEXUS: variables del motor. Restaurar todo en NEXUS lo deshace.",)


def path_for(config_files: list[dict]) -> Path | None:
    """El Engine.ini va junto al GameUserSettings.ini del jugador."""
    for item in config_files:
        if str(item.get("name", "")).lower() == "gameusersettings.ini" and item.get("role") == "ajustes del jugador":
            return Path(item["path"]).with_name("Engine.ini")
    return None


def _text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8-sig", "replace")
    except OSError:
        return ""


def _section_values(text: str, section: str = SECTION) -> dict[str, str]:
    values, inside = {}, False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            inside = stripped.lower() == section.lower()
        elif inside and "=" in stripped and not stripped.startswith(";"):
            key, value = stripped.split("=", 1)
            values[key.strip().lower()] = value.strip()
    return values


def read(path: Path, section: str = SECTION) -> dict[str, str]:
    """Variables de esa sección, [SystemSettings] si no se dice otra (claves en minúsculas)."""
    return _section_values(_text(path), section)


def has(path: Path, cvars: dict[str, str], section: str = SECTION) -> bool:
    current = read(path, section)
    return all(current.get(key.lower()) == str(value) for key, value in cvars.items())


def merged(path: Path, cvars: dict[str, str], section: str = SECTION) -> str:
    """Texto nuevo del archivo: pone estas variables en [SystemSettings] y conserva todo lo demás."""
    wanted = {key.lower(): (key, str(value)) for key, value in cvars.items()}
    out: list[str] = []
    inside, found, placed = False, False, set()

    def flush() -> None:
        for low, (key, value) in wanted.items():
            if low not in placed:
                out.append(f"{key}={value}")
                placed.add(low)

    for line in _text(path).splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            if inside:
                flush()
            inside = stripped.lower() == section.lower()
            found = found or inside
        elif inside and "=" in stripped and not stripped.startswith(";"):
            low = stripped.split("=", 1)[0].strip().lower()
            if low in wanted:
                if low not in placed:
                    out.append(f"{wanted[low][0]}={wanted[low][1]}")
                    placed.add(low)
                continue
        out.append(line)
    if inside:
        flush()
    if not found:
        if out and out[-1].strip():
            out.append("")
        out += [MARK, section]
        flush()
    return "\r\n".join(out) + "\r\n"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshot(path: Path, section: str | None = None) -> dict:
    """Cómo estaba el archivo antes de tocarlo (o que no existía). `section`: dónde va a escribir NEXUS,
    si no es [SystemSettings]."""
    if path.is_file():
        saved = {"path": str(path), "existed": True, "original_b64": base64.b64encode(path.read_bytes()).decode()}
    else:
        saved = {"path": str(path), "existed": False, "original_b64": ""}
        if not path.parent.is_dir():
            saved["made_dir"] = True          # la carpeta la crea NEXUS: al deshacer, también se va
    if section and section.lower() != SECTION.lower():
        saved["section"] = section
    return saved


def _replace(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".nexus-tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def write(path: Path, cvars: dict[str, str], saved: dict | None = None) -> None:
    """Escribe estas variables. Con `saved` (la copia de «Restaurar todo») apunta qué escribió NEXUS
    y cómo quedó el archivo, para poder deshacer solo lo suyo si luego lo cambia otro."""
    data = merged(path, cvars, (saved or {}).get("section") or SECTION).encode("utf-8")
    _replace(path, data)
    if saved is not None:
        keys = saved.setdefault("keys", [])
        for key in cvars:
            if key.lower() not in {k.lower() for k in keys}:
                keys.append(key)
        saved["written_sha"] = _sha(data)


def without(text: str, keys: list[str], original_text: str, section: str = SECTION) -> str:
    """El texto sin las líneas de NEXUS: sus variables vuelven al valor que tenían en el original o se
    quitan, y su comentario (y su sección, si la creó NEXUS y quedó vacía) desaparecen. Lo demás no se toca."""
    mine = {k.lower() for k in keys}
    originals: dict[str, str] = {}             # clave -> la línea tal cual estaba en el original
    inside_original = False
    for line in original_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            inside_original = stripped.lower() == section.lower()
        elif inside_original and "=" in stripped and not stripped.startswith(";"):
            originals.setdefault(stripped.split("=", 1)[0].strip().lower(), line)
    had_section = section.lower() in original_text.lower()
    out, inside = [], False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == MARK or stripped in OLD_MARKS:
            continue
        if stripped.startswith("["):
            inside = stripped.lower() == section.lower()
        elif inside and "=" in stripped and not stripped.startswith(";"):
            key = stripped.split("=", 1)[0].strip()
            if key.lower() in mine:
                if key.lower() in originals:
                    out.append(originals[key.lower()])          # la línea original, tal cual
                continue
        out.append(line)
    # La sección [SystemSettings] que quedó vacía y no estaba en el original, fuera.
    cleaned: list[str] = []
    for i, line in enumerate(out):
        if line.strip().lower() == section.lower() and not had_section:
            rest = out[i + 1:]
            nxt = next((r for r in rest if r.strip()), "")
            if not nxt or nxt.strip().startswith("["):
                continue
        cleaned.append(line)
    while cleaned and not cleaned[-1].strip():
        cleaned.pop()
    return ("\r\n".join(cleaned) + "\r\n") if cleaned else ""


def _changed_keys(current_text: str, original_text: str, section: str = SECTION) -> list[str]:
    """Variables de la sección que no están, o valen otra cosa, que en el original."""
    before, now = _section_values(original_text, section), _section_values(current_text, section)
    return [key for key, value in now.items() if before.get(key) != value]


def _same(a: str, b: str) -> bool:
    def norm(text: str) -> list[str]:
        lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
        while lines and not lines[-1]:
            lines.pop()
        return lines
    return norm(a) == norm(b)


def restore(saved: dict) -> str:
    """Deshace lo de NEXUS. Devuelve «exacto» o «conservado».

    - Si nadie tocó el archivo desde la última escritura de NEXUS: vuelve byte a byte a su original
      (o desaparece, si no existía).
    - Si lo cambió otro (la persona o el propio juego): se quitan solo las líneas de NEXUS y se queda
      todo lo demás. Ese resultado pasa a ser el nuevo original para las próximas veces.
    """
    path = Path(saved["path"])
    try:
        current = path.read_bytes() if path.is_file() else None
    except OSError:
        current = None
    written = saved.get("written_sha")
    original = base64.b64decode(saved.get("original_b64") or "") if saved.get("existed") else None
    original_text = original.decode("utf-8-sig", "replace") if original is not None else ""

    def exact() -> str:
        if saved.get("existed"):
            _replace(path, original)
        elif path.is_file():
            path.unlink()
        if saved.get("made_dir") and not saved.get("existed"):
            try:
                path.parent.rmdir()            # solo si quedó vacía
            except OSError:
                pass
        saved.update(written_sha=None, keys=[])
        return "exacto"

    if current is None or (written and _sha(current) == written):
        return exact()
    current_text = current.decode("utf-8-sig", "replace")
    # Una copia de una versión anterior no sabe qué escribió NEXUS: se toma lo que cambió en [SystemSettings].
    section = saved.get("section") or SECTION
    keys = (saved.get("keys") or []) if written else _changed_keys(current_text, original_text, section)
    text = without(current_text, keys, original_text, section)
    if _same(text, original_text):
        return exact()                       # quitando lo de NEXUS queda el original: vuelve byte a byte
    if text.strip() or saved.get("existed"):
        data = text.encode("utf-8")
        _replace(path, data)
        saved.update(existed=True, original_b64=base64.b64encode(data).decode())
    else:
        path.unlink(missing_ok=True)
        saved.update(existed=False, original_b64="")
    saved.update(written_sha=None, keys=[])
    return "conservado"
