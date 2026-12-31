"""Idiomas de NEXUS.

El código está escrito en español: ese es el idioma de origen y el que recibe quien no
pide otro (las apps del teléfono, las pruebas). Cada idioma adicional es UN archivo en
`locales/<código>.json` con esta forma:

    {"language": "en", "name": "English",
     "labels": {"OPTIMIZADO": "OPTIMIZED", ...},
     "text":   {"Texto en español": "English text",
                "Se cambiaron {} ajustes en {}": "Changed {0} settings in {1}", ...}}

- `text`: frases. La clave es la frase en español tal como está en el código; `{}` marca
  cada valor que el programa mete dentro (`{#}` si tiene que ser un número). En la
  traducción, `{0}`, `{1}`… son esos valores, en el orden de la clave.
- `labels`: identificadores de la API (DETECTADO, SE_APLICARA…). La API nunca los cambia:
  solo se traducen al mostrarlos (la interfaz) o cuando van dentro de una frase.

Añadir un idioma es añadir su archivo: aparece solo en el selector y en la API.
Este módulo solo usa la biblioteca estándar: lo cargan el agente y NEXUS Desktop.
"""

from __future__ import annotations

import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

SOURCE = "es"                     # idioma en el que está escrito el código
SOURCE_NAME = "Español"
FALLBACK = "en"                   # el que se usa cuando Windows no está en un idioma conocido
HEADER = "X-Nexus-Lang"           # cabecera con la que un cliente pide su idioma

_PLACE = re.compile(r"\{(#?)\}")
_SLOT = re.compile(r"\{(\d+)\}")
_SPACE = re.compile(r"\s+")
_LETTERS = re.compile(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]{2}")
_IDENT = re.compile(r"[A-Z0-9_]+")
# Dónde se puede partir un mensaje hecho de varias frases o de una lista.
_BREAK = re.compile(r"(\n+|(?:\s+|^)[·•→—✓]\s+|(?<=[.!?…:;»)])\s+|,\s+|\s+/\s+|\s{2,})")
_SENTENCE_END = re.compile(r"[.!?…]\s")
_WRAPPED = re.compile(r"(.*\S)(\s+\()([^()]+)(\))", re.DOTALL)      # «texto (aclaración)»
_OPEN, _CLOSE = "(«¿¡", ".:;,!?…)»"
_MAX_PIECES = 60        # trozos de un mensaje compuesto
_MAX_SPAN = 16          # trozos seguidos que pueden formar una frase conocida
_MAX_DEPTH = 4


def _norm(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


def locales_dir() -> Path:
    here = Path(__file__).resolve().parent / "locales"
    if here.is_dir():
        return here
    packed = getattr(sys, "_MEIPASS", None)          # empaquetado con PyInstaller
    return Path(packed) / "nexus_agent" / "i18n" / "locales" if packed else here


class Translator:
    """Traduce del español a un idioma, frase a frase, con su catálogo."""

    def __init__(self, language: str, name: str, text: dict[str, str], labels: dict[str, str]) -> None:
        self.language, self.name = language, name
        self.labels = dict(labels)
        self.exact: dict[str, str] = {}
        templates = []
        for key, value in text.items():
            key = _norm(key)
            if not _PLACE.search(key):
                self.exact[key] = value
                continue
            parts = _PLACE.split(key)            # literal, tipo, literal, tipo, …, literal
            literals = parts[0::2]
            if not any(_LETTERS.search(part) for part in literals):
                continue                         # sin texto fijo no hay forma segura de reconocerla
            pattern = ""
            for index, literal in enumerate(literals):
                pattern += r"\s+".join(re.escape(word) for word in literal.split(" "))
                if index < len(literals) - 1:
                    pattern += r"([-+]?\d[\d.,]*)" if parts[2 * index + 1] else r"(.+?)"
            anchor = max(literals, key=len)
            templates.append((-sum(map(len, literals)), anchor, re.compile(pattern, re.DOTALL), value))
        templates.sort(key=lambda item: item[0])     # primero la que más texto fijo tiene
        self.templates = [item[1:] for item in templates]
        self._cache: dict[tuple[str, bool], str] = {}

    # ---- uso

    def translate(self, text, labels: bool = False):
        """La frase en este idioma, o la misma si no hay traducción. `labels=True` traduce
        también los identificadores (solo para mostrarlos)."""
        if not isinstance(text, str) or not _LETTERS.search(text):
            return text
        key = (text, labels)
        cached = self._cache.get(key)
        if cached is None:
            cached = self._any(text, labels, 0)
            if len(self._cache) > 6000:
                self._cache.clear()
            self._cache[key] = cached
        return cached

    def localize(self, data):
        """Copia de una respuesta de la API con sus frases traducidas. Las claves y los
        identificadores no se tocan."""
        if isinstance(data, str):
            return self.translate(data)
        if isinstance(data, list):
            return [self.localize(item) for item in data]
        if isinstance(data, dict):
            return {key: self.localize(value) for key, value in data.items()}
        return data

    def catalog(self) -> dict:
        """Lo que necesita la interfaz para traducir en pantalla."""
        return {"language": self.language, "name": self.name, "labels": self.labels,
                "exact": self.exact,
                "templates": [[anchor, regex.pattern, value] for anchor, regex, value in self.templates]}

    # ---- interno

    def _any(self, text: str, labels: bool, depth: int) -> str:
        core = text.strip()
        if not core or not _LETTERS.search(core):
            return text
        # Primero como una sola frase; si no, frase a frase; y solo al final como una frase
        # cuyo valor trae varias frases dentro («No se pudo: {}»).
        done = self._whole(core, labels, depth)
        if done is None:
            done = self._pieces(core, depth)
        if done is None:
            done = self._whole(core, labels, depth, strict=False)
        if done is None:
            done = self._wrapped(core, depth)
        if done is None:
            return text
        start = text.index(core)
        return text[:start] + done + text[start + len(core):]

    def _whole(self, core: str, labels: bool, depth: int, strict: bool = True) -> str | None:
        flat = _norm(core)
        hit = self.exact.get(flat)
        if hit is not None:
            return hit
        if labels and core in self.labels:
            return self.labels[core]
        # La misma frase con puntuación alrededor: «Sombras:», «(sin dato)».
        bare = core.lstrip(_OPEN).rstrip(_CLOSE)
        if bare and bare != core:
            inner = self.exact.get(_norm(bare))
            if inner is None and labels:
                inner = self.labels.get(bare)
            if inner is not None:
                start = core.index(bare)
                return core[:start] + inner + core[start + len(bare):]
        if depth >= _MAX_DEPTH:
            return None
        for anchor, regex, value in self.templates:
            if anchor not in flat:
                continue
            match = regex.fullmatch(core)
            if match:
                groups = match.groups()
                if strict and any(_SENTENCE_END.search(group) for group in groups):
                    continue                     # el valor se llevaría otra frase: mejor frase a frase
                return _SLOT.sub(lambda slot: self._any(groups[int(slot.group(1))], True, depth + 1)
                                 if int(slot.group(1)) < len(groups) else slot.group(0), value)
        return None

    def _pieces(self, core: str, depth: int) -> str | None:
        """Un mensaje hecho de varias frases: traduce las que conoce, juntas o sueltas."""
        tokens = _BREAK.split(core)
        parts, seps = tokens[0::2], tokens[1::2]
        count = len(parts)
        if count < 2 or depth >= _MAX_DEPTH:
            return None
        span = _MAX_SPAN if count <= _MAX_PIECES else 1
        best: list[tuple[int, str]] = [(0, "")] * (count + 1)
        for start in range(count - 1, -1, -1):
            tail = seps[start] if start < count - 1 else ""
            score, out = best[start + 1]
            choice = (score, parts[start] + tail + out)
            for end in range(start + 1, min(count, start + span) + 1):
                if end - start == count:
                    continue                      # el mensaje entero ya se probó
                chunk = "".join(parts[i] + (seps[i] if i < end - 1 else "") for i in range(start, end))
                if not _LETTERS.search(chunk):
                    continue
                done = self._whole(chunk, True, depth + 1)
                if done is None:
                    continue
                rest_score, rest = best[end]
                gap = seps[end - 1] if end < count else ""
                total = len(chunk) + rest_score
                if total > choice[0]:
                    choice = (total, done + gap + rest)
            best[start] = choice
        return best[0][1] if best[0][0] else None

    def _wrapped(self, core: str, depth: int) -> str | None:
        """«Texto (aclaración)»: cada parte por su lado."""
        match = _WRAPPED.fullmatch(core)
        if not match or depth >= _MAX_DEPTH:
            return None
        outer, gap, inner, close = match.groups()
        new_outer, new_inner = self._any(outer, True, depth + 1), self._any(inner, True, depth + 1)
        if new_outer == outer and new_inner == inner:
            return None
        return new_outer + gap + new_inner + close


# ---- catálogos disponibles

@lru_cache(maxsize=None)
def _load(language: str) -> Translator | None:
    path = locales_dir() / f"{language}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return Translator(language, str(data.get("name") or language),
                      data.get("text") or {}, data.get("labels") or {})


@lru_cache(maxsize=1)
def languages() -> dict[str, str]:
    """Idiomas disponibles: {código: nombre en ese idioma}. El español siempre está."""
    found = {SOURCE: SOURCE_NAME}
    try:
        files = sorted(locales_dir().glob("*.json"))
    except OSError:
        files = []
    for path in files:
        translator = _load(path.stem)
        if translator is not None and path.stem != SOURCE:
            found[path.stem] = translator.name
    return found


def pick(value) -> str | None:
    """El código de idioma disponible que corresponde a lo que pide un cliente («en», «en-US»,
    «EN_us»…), o None si no lo hay."""
    if not isinstance(value, str):
        return None
    code = re.split(r"[-_,;]", value.strip().lower(), maxsplit=1)[0]
    return code if code in languages() else None


def translator(language: str | None) -> Translator | None:
    """El traductor de un idioma. None para el español (no hay nada que traducir)."""
    code = pick(language)
    if code is None or code == SOURCE:
        return None
    return _load(code)


def tr(text: str, language: str | None, *values) -> str:
    """Frase del propio programa (bandeja, avisos, puente) en el idioma pedido.
    `tr("Hay {} juegos", "en", 3)`."""
    filled = text
    for value in values:
        filled = filled.replace("{}", str(value), 1)
    chosen = translator(language)
    return chosen.translate(filled, labels=True) if chosen else filled


def system_language() -> str:
    """Idioma con el que arranca NEXUS: español si Windows está en español; inglés en
    cualquier otro caso. `NEXUS_LANG` lo fuerza."""
    forced = pick(os.environ.get("NEXUS_LANG"))
    if forced:
        return forced
    spanish = False
    try:
        import ctypes

        spanish = (ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF) == 0x0A
    except (AttributeError, OSError):
        import locale

        spanish = (locale.getlocale()[0] or os.environ.get("LANG") or "").lower().startswith(("es", "spanish"))
    if spanish:
        return SOURCE
    return FALLBACK if FALLBACK in languages() else SOURCE
