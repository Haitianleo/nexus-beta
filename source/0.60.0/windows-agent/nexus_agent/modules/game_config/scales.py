"""Qué valor se puede escribir en un ajuste: su escala, de lo más barato a lo más caro.

Una escala es la lista ordenada de valores (tal como van en el archivo) que NEXUS sabe que ese
ajuste admite. Sin escala, NEXUS no escribe ese ajuste. Se busca en este orden y gana la primera:

1. MOTOR     lo que NEXUS ya sabe del motor (p. ej. los grupos de calidad de Unreal, de 0 a 3).
2. ARCHIVO   el propio archivo: valores que se reconocen solos (Low / Medium / High / Ultra, con el
             prefijo o las mayúsculas que use el juego) o números seguidos que el archivo ya usa en
             otros ajustes del mismo tipo.
3. APRENDIDO lo que NEXUS vio cambiar en el archivo cuando la persona tocó el menú del juego.

Nunca sale de una lista de internet: solo de este PC.
"""

from __future__ import annotations

import re
from decimal import Decimal

from .schema import fold_label

ENGINE, FILE, LEARNED = "motor", "archivo", "aprendido"
DECLARED = "declarado"
PRESET = "perfil"
MENU = "menu"
SOURCE_TEXT = {MENU: "inferidos al comparar el menú con el archivo", PRESET: "inferidos al cambiar de perfil gráfico", DECLARED: "declarados por el juego", ENGINE: "conocido del motor", FILE: "reconocido en el propio archivo",
               LEARNED: "aprendido viendo qué cambia en el menú del juego"}

# Palabras de nivel, de menos a más. Cada grupo son formas de decir lo mismo.
_LADDER = (("off", "disabled", "disable", "none"), ("lowest", "verylow", "very_low", "minimum", "min"),
           ("low",), ("medium", "normal", "mid", "med"), ("high",), ("veryhigh", "very_high"),
           ("ultra", "epic"), ("max", "maximum", "extreme", "overkill"))
_RANK = {word: rank for rank, words in enumerate(_LADDER) for word in words}
_CORE = ("low", "medium", "high")                 # si un juego usa uno, los otros dos existen casi siempre
_BOOL_PAIRS = (("false", "true"), ("off", "on"), ("disable", "enable"), ("disabled", "enabled"), ("no", "yes"))
_QUALITY = re.compile(r"(?i)quality|detail|level|lod")
MAX_NUMBER = 6


def _plain(value) -> str:
    return str(value).strip().strip('"').strip()


def _word(value: str) -> tuple[str, str] | None:
    """(prefijo, palabra de nivel) de un valor como «High», «LOW» o «kSettingLevel_Ultra»."""
    if value.lower() in _RANK:
        return "", value
    for match in re.finditer(r"[_.:\-]", value):
        if value[match.end():].lower() in _RANK:
            return value[:match.end()], value[match.end():]
    return None


def _like(sample: str, word: str) -> str:
    """La palabra escrita con las mayúsculas del valor de muestra."""
    if sample.isupper():
        return word.upper()
    if sample.islower():
        return word.lower()
    return word[:1].upper() + word[1:].lower() if sample[:1].isupper() else word


def _requote(original, value: str) -> str:
    text = str(original).strip()
    return f'"{value}"' if len(text) >= 2 and text.startswith('"') and text.endswith('"') else value


def _from_words(setting: dict, siblings: list[dict]) -> list[str] | None:
    current = _plain(setting["value"])
    mine = _word(current)
    if mine is None or _RANK[mine[1].lower()] == 0:
        return None                               # «Off» solo no dice qué niveles hay por encima
    prefix, sample = mine
    words = {sample.lower(): sample}              # palabra en minúsculas -> tal como la escribe el archivo
    for other in siblings:                        # niveles que el archivo ya usa en otros ajustes de calidad
        word = _word(_plain(other.get("value", "")))
        if word and word[0] == prefix and _RANK[word[1].lower()] and _QUALITY.search(other.get("key", "")):
            words.setdefault(word[1].lower(), word[1])
    for core in _CORE:                            # un juego con niveles tiene Low / Medium / High casi siempre;
        words.setdefault(core, _like(sample, core))   # se escriben con las mayúsculas que usa el juego
    by_rank = {_RANK[sample.lower()]: sample}
    for lower, written in words.items():
        by_rank.setdefault(_RANK[lower], written)  # dos formas de decir el mismo nivel: se queda una
    scale = [_requote(setting["value"], prefix + word) for _, word in sorted(by_rank.items())]
    return scale if len(scale) >= 2 else None


def boolean_values(setting: dict) -> list[str] | None:
    current = _plain(setting["value"])
    for off, on in _BOOL_PAIRS:
        if current.lower() == on or (current.lower() == off and off in ("false", "no")):
            return [_requote(setting["value"], _like(current, off)), _requote(setting["value"], _like(current, on))]
    return None                                   # «Off» o «Disable» a secas: puede haber más niveles que «On»


def _decimal_levels(setting, siblings):
    """Enteros con decimales fijos. Exige niveles contiguos en otros controles del grupo."""
    key = setting["key"]
    match = re.fullmatch(r"([0-6])(\.0{1,6})", _plain(setting["value"]))
    if not match or not re.search(r"(?i)(?:shadow|texture|shader|reflection|lighting|effects|mesh|terrain)quality$", key):
        return None
    prefix = key.rpartition(".")[0].casefold()
    used = set()
    for row in siblings:
        other = row.get("key", "")
        if (other.casefold() == key.casefold() or other.rpartition(".")[0].casefold() != prefix
                or row.get("section", "") != setting.get("section", "")
                or not re.search(r"(?i)(?:shadow|texture|shader|reflection|lighting|effects|mesh|terrain|postprocess)quality$", other)):
            continue
        found = re.fullmatch(r"([0-6])(?:\.0{1,6})?", _plain(row.get("value", "")))
        if found:
            used.add(int(found[1]))
    index = int(match[1])
    if index not in used or index < 2 or not set(range(index + 1)).issubset(used):
        return None
    return [_requote(setting["value"], str(n) + match[2]) for n in range(index + 1)]


def _from_numbers(setting: dict, siblings: list[dict]) -> list[str] | None:
    """Números seguidos: solo si otros ajustes de calidad del mismo archivo usan ya esos números."""
    current = _plain(setting["value"])
    if not re.fullmatch(r"\d", current) or not _QUALITY.search(setting["key"]):
        return None
    used = set()
    for other in siblings:
        value = _plain(other.get("value", ""))
        if re.fullmatch(r"\d", value) and int(value) <= MAX_NUMBER and _QUALITY.search(other.get("key", "")):
            used.add(int(value))
    used.add(int(current))
    low = high = int(current)                     # el tramo de números seguidos donde está el valor actual
    while low - 1 in used:
        low -= 1
    while high + 1 in used:
        high += 1
    if high - low < 2:
        # Sin tres números seguidos a la vista: un índice de calidad de una cifra empieza en 0, así que de 0
        # al valor actual son valores que el ajuste admite. Por encima del actual no se sabe.
        low, high = 0, int(current)
        if high < 1:
            return None
    return [_requote(setting["value"], str(n)) for n in range(low, high + 1)]


def _from_learned(setting: dict, observed: list[str] | None) -> list[str] | None:
    values = list(dict.fromkeys([*(observed or []), str(setting["value"])]))
    if len(values) < 2:
        return None
    plain = [_plain(v) for v in values]
    if all(re.fullmatch(r"-?\d+(?:\.\d+)?", v) for v in plain):
        numbers = [Decimal(v) for v in plain]
        if len(set(numbers)) != len(numbers):
            return None
        return [v for _, v in sorted(zip(numbers, values))]
    for off, on in _BOOL_PAIRS:
        if {v.lower() for v in plain} == {off, on} and len(plain) == 2:
            return sorted(values, key=lambda v: _plain(v).lower() == on)
    words = [_word(p) for p in plain]
    if all(words) and len({w[0] for w in words}) == 1 and len({_RANK[w[1].lower()] for w in words}) == len(words):
        return [v for _, v in sorted(zip((_RANK[w[1].lower()] for w in words), values))]
    return None                                   # se vio cambiar, pero no se sabe cuál es más y cuál menos


def declared_scale(pairs, current):
    """Orden semántico de etiquetas, incluso si los índices internos están invertidos."""
    if not pairs or len({v.casefold() for v, _ in pairs}) != len(pairs):
        return None
    if current not in {v for v, _ in pairs}:
        return None
    ranks = {**_RANK, "bajo": 2, "baja": 2, "medio": 3, "media": 3, "alto": 4, "alta": 4,
             "muyalto": 5, "muyalta": 5, "basse": 2, "faible": 2, "moyen": 3, "moyenne": 3,
             "eleve": 4, "elevee": 4, "haut": 4, "haute": 4, "niedrig": 2, "mittel": 3, "hoch": 4,
             "低": 2, "中": 3, "高": 4, "超高": 6, "on": 1, "true": 1, "false": 0, "enabled": 1}
    ordered = []
    for v, label in pairs:
        rank = ranks.get(re.sub(r"[ _-]", "", fold_label(label).casefold()))
        if rank is None:
            if all(v == label and re.fullmatch(r"[0-9]{1,2}", v) for v, label in pairs):
                return sorted((v for v, _ in pairs), key=int)
            return None
        ordered.append((rank, v))
    if len({rank for rank, _ in ordered}) != len(ordered):
        return None
    return [v for _, v in sorted(ordered)]


def for_setting(setting: dict, siblings: list[dict], observed: list[str] | None = None) -> dict | None:
    """{'values': [...], 'source': motor|archivo|aprendido} o None si no se sabe qué escribir.

    `siblings`: las demás entradas del MISMO archivo. `observed`: valores vistos en esa clave.
    """
    if setting.get("slider"):
        return {"values": setting["slider"], "source": DECLARED}
    if setting.get("choices") is not None:
        declared = declared_scale(setting["choices"], setting["value"])
        return {"values": declared, "source": DECLARED} if declared else None
    known = setting.get("known_values")
    if known:
        values = list(known)
        if all(re.fullmatch(r"-?\d+", v) for v in values):
            values.sort(key=int)
        return {"values": values, "source": ENGINE}
    if observed and str(setting["value"]) in observed:
        values = _from_learned(setting, observed)
        if not boolean_values(setting):
            return {"values": values, "source": LEARNED} if values else None
    for values in (boolean_values(setting), _from_words(setting, siblings),
                   _decimal_levels(setting, siblings), _from_numbers(setting, siblings)):
        if values:
            return {"values": values, "source": FILE}
    return None


def position(scale: dict | None, value) -> int | None:
    if not scale:
        return None
    plain = [_plain(v).lower() for v in scale["values"]]
    current = _plain(value).lower()
    return plain.index(current) if current in plain else None


def step_down(scale: dict | None, value) -> str | None:
    """El valor un escalón por debajo del actual, o None (ya está al mínimo, o no se sabe)."""
    index = position(scale, value)
    return scale["values"][index - 1] if index else None


def step_up(scale, value):
    index = position(scale, value)
    if index is not None and index + 1 < len(scale["values"]):
        return scale["values"][index + 1]
    return None


def accepts(scale: dict | None, target) -> bool:
    return position(scale, target) is not None
