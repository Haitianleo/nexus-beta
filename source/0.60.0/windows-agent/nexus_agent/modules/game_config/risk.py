"""Avisos preventivos de las modificaciones gráficas (0.41).

Cada cambio que NEXUS va a escribir se clasifica antes de aplicarlo:

- SAFE: opción del propio juego (lo que escribe su menú en su archivo de ajustes, con un valor que el juego
  admite) o algo que no toca el juego (controlador de la gráfica, Windows).
- UNKNOWN: variable del motor que el menú no ofrece (Engine.ini) y de la que no hay información suficiente.
- WARNING: además altera algo visible que puede importar en el juego competitivo (hierba, niebla,
  vegetación, sombras, partículas, distancia de dibujado, posprocesado…) y el juego es multijugador, o no
  consta que no lo sea.
- RESTRICTED: hay evidencia verificable (con su fuente) de que el desarrollador lo prohíbe. Solo sale de la
  lista de evidencias `risk_rules.json`; nunca de suposiciones.

Reglas: que un juego tenga antitrampas no basta para RESTRICTED; lo desconocido no se bloquea, se pide
consentimiento (por juego y por modificación), y ese consentimiento caduca si cambia la modificación, su
clasificación o la información que hay sobre ella. NEXUS no promete que nada esté libre de riesgo.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

SAFE, UNKNOWN, WARNING, RESTRICTED = "SAFE", "UNKNOWN", "WARNING", "RESTRICTED"
LEVELS = (SAFE, UNKNOWN, WARNING, RESTRICTED)
LEVEL_NAMES = {SAFE: "Seguro", UNKNOWN: "Desconocido", WARNING: "Aviso", RESTRICTED: "Restringido"}
NEEDS_CONSENT = (UNKNOWN, WARNING)
TEXT_VERSION = 1
WARNING_TEXT = ("Esta modificación altera elementos gráficos del videojuego. Algunos sistemas anticheat o políticas "
                "de juego pueden considerar determinadas modificaciones visuales como una ventaja competitiva.\n"
                "No existe confirmación de que esta modificación provoque una sanción. Sin embargo, NEXUS no puede "
                "garantizar que esté permitida ni que esté libre de riesgos.\n"
                "Utiliza esta función bajo tu propio criterio y consulta las reglas oficiales del juego.")
RESTRICTED_TEXT = ("Hay evidencia de que el desarrollador de este juego prohíbe esta modificación. NEXUS no la "
                   "aplica.")

# (identificador, nombre, patrón sobre el nombre de la variable). Todas cambian lo que se ve.
VISUAL_KINDS = (
    ("grass", "Quitar o reducir la hierba", r"grass"),
    ("foliage", "Reducir la vegetación o los arbustos", r"foliage|vegetation|bush|\btree"),
    ("fog", "Quitar o reducir la niebla", r"fog"),
    ("shadows", "Quitar o reducir sombras", r"shadow"),
    ("particles", "Desactivar o reducir partículas", r"particle|niagara|^fx\.|cascade"),
    ("effects", "Reducir efectos visuales", r"effect"),
    ("lod", "Cambiar el nivel de detalle (LOD)", r"lod|forcelod|skeletalmesh"),
    ("draw_distance", "Cambiar la distancia de dibujado", r"view.?distance|draw.?distance|cull|hlod|landscape"),
    ("post_process", "Desactivar o cambiar el posprocesado",
     r"post.?process|tonemapper|bloom|motion.?blur|depth.?of.?field|\bdof\b|lens.?flare|vignette|film.?grain|"
     r"chromatic|sharpen|eyeadaptation|exposure"),
    ("ambient_occlusion", "Cambiar la oclusión ambiental", r"ambient.?occlusion|\bssao\b|\bao\b|gtao"),
    ("reflections", "Cambiar los reflejos", r"reflect|\bssr\b"),
    ("lighting", "Cambiar la iluminación", r"lumen|global.?illum|\bgi\b|light"),
)
_COMPILED = [(kid, label, re.compile(pattern, re.I)) for kid, label, pattern in VISUAL_KINDS]
_SPLIT = re.compile(r"(?<=[a-z])(?=[A-Z])|[._]")

RULES_FILE = Path(__file__).with_name("risk_rules.json")


def visual_kinds(keys) -> list[tuple[str, str]]:
    """Tipos de cambio visible de unas variables («r.VolumetricFog» → niebla)."""
    found: dict[str, str] = {}
    for key in keys:
        spaced = _SPLIT.sub(" ", key)
        for kid, label, rx in _COMPILED:
            if rx.search(key) or rx.search(spaced):
                found.setdefault(kid, label)
                break
    return list(found.items())


def load_rules(path: Path = RULES_FILE) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": 0, "games": []}
    return data if isinstance(data, dict) else {"version": 0, "games": []}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def game_rules(rules: dict, game) -> dict | None:
    """La entrada de la lista de evidencias que corresponde a este juego, si hay."""
    for entry in rules.get("games") or []:
        match = entry.get("match") or {}
        appids = {str(a) for a in match.get("steam_appids", [])}
        if getattr(game, "launcher", "") == "steam" and appids:
            # En Steam manda el número del juego: otro juego con el mismo nombre no hereda sus reglas.
            if str(getattr(game, "app_id", "")) in appids:
                return entry
            continue
        if _norm(getattr(game, "name", "")) in {_norm(n) for n in match.get("names", [])}:
            return entry
    return None


def context(game, modes: dict, rules: dict | None = None) -> dict:
    """Lo que se sabe del juego para clasificar: antitrampas, modo de juego y evidencias."""
    rules = rules if rules is not None else load_rules()
    entry = game_rules(rules, game) or {}
    anticheat = game.anticheat() if hasattr(game, "anticheat") else None
    single_only = bool(modes.get("known") and modes.get("single") and not modes.get("multiplayer"))
    if modes.get("multiplayer"):
        mode_text = f"Multijugador según su ficha de Steam ({', '.join(modes.get('labels') or [])})"
    elif single_only:
        mode_text = "Un jugador según su ficha de Steam"
    elif anticheat:
        mode_text = f"Modo de juego sin confirmar; tiene antitrampas ({anticheat}), lo habitual en juegos en línea"
    else:
        mode_text = "Modo de juego sin confirmar"
    return {
        "game_key": f"{getattr(game, 'launcher', '')}:{getattr(game, 'app_id', None) or _norm(getattr(game, 'name', ''))}",
        "anticheat": anticheat, "modes": modes, "single_only": single_only, "mode_text": mode_text,
        "competitive_possible": not single_only,
        "policy_url": entry.get("policy_url"), "documentation": entry.get("documentation") or [],
        "rules": entry.get("rules") or [], "rules_version": rules.get("version", 0),
        # Lo que se sabe de ESTE juego: si cambia, sus avisos se vuelven a enseñar; los de otros juegos, no.
        "game_info": hashlib.sha256(json.dumps(entry, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
        if entry else "",
    }


def assess(mod: dict, ctx: dict) -> dict:
    """Clasifica una modificación. mod: {'id', 'name', 'method': menu|save|engine_ini|driver|windows|restore,
    'keys': {variable: valor}}."""
    method = mod.get("method")
    keys = mod.get("keys") or {}
    kinds = visual_kinds(keys) if method == "engine_ini" else []
    reasons: list[str] = []
    evidence = []
    if method in ("driver", "windows"):
        level = SAFE
        reasons.append("No toca el juego: lo aplica el controlador de la gráfica o Windows.")
    elif method in ("menu", "save"):
        level = SAFE
        reasons.append("Es una opción del propio menú del juego, con un valor que el juego admite.")
    elif method == "restore":
        level = SAFE
        reasons.append("Devuelve el valor que tenía el juego.")
    else:
        for rule in ctx.get("rules") or []:
            if rule.get("level") != RESTRICTED or not verifiable(rule):
                continue
            wanted = set(rule.get("kinds") or [])
            pattern = rule.get("cvar_pattern")
            try:
                by_pattern = bool(pattern) and any(re.search(pattern, k, re.I) for k in keys)
            except re.error:                                     # una regla mal escrita no cuenta
                by_pattern = False
            if (wanted & {k for k, _ in kinds}) or by_pattern:
                evidence.append({k: rule.get(k) for k in ("summary", "source", "date")})
        if evidence:
            level = RESTRICTED
            reasons.append(RESTRICTED_TEXT)
        elif kinds and ctx.get("competitive_possible"):
            level = WARNING
            reasons.append(f"Cambia elementos visibles: {', '.join(label.lower() for _, label in kinds)}.")
            reasons.append(f"{ctx['mode_text']}.")
        else:
            level = UNKNOWN
            reasons.append("Variable del motor que el menú del juego no ofrece: no consta que el desarrollador la "
                           "documente ni la permita.")
            if kinds:
                reasons.append(f"{ctx['mode_text']}: no hay ventaja competitiva posible, pero tampoco "
                               "confirmación de que esté permitida.")
        if ctx.get("anticheat"):
            reasons.append(f"El juego usa {ctx['anticheat']}. Eso por sí solo no significa que esté prohibido.")
        if not evidence:
            reasons.append("NEXUS no tiene constancia de sanciones por esta modificación ni de documentación "
                           "oficial sobre ella." if not ctx.get("documentation") else
                           "NEXUS no tiene constancia de sanciones por esta modificación.")
    fingerprint = hashlib.sha256(json.dumps({
        "id": mod.get("id"), "keys": sorted((str(k).lower(), str(v)) for k, v in keys.items()), "level": level,
        "kinds": [k for k, _ in kinds], "info": ctx.get("game_info", ""), "text": TEXT_VERSION,
        # El permiso es de ESTE juego (copiado a otro no vale) y con lo que se sabía de su antitrampas.
        "game": ctx.get("game_key", ""), "anticheat": ctx.get("anticheat") or "",
    }, sort_keys=True).encode()).hexdigest()[:20]
    return {"id": mod.get("id"), "name": mod.get("name", ""), "method": method, "keys": keys, "level": level,
            "level_name": LEVEL_NAMES[level], "kinds": [label for _, label in kinds], "reasons": reasons,
            "evidence": evidence, "needs_consent": level in NEEDS_CONSENT, "fingerprint": fingerprint,
            "policy_url": ctx.get("policy_url")}


def verifiable(rule: dict, today: str | None = None) -> bool:
    """Una evidencia solo cuenta con su fuente (enlace), su fecha, su alcance (qué tipos de cambio o qué
    variables) y sin haber caducado («expires»): sin eso, NEXUS no afirma nada."""
    from datetime import date
    day = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    if not (str(rule.get("source") or "").startswith(("https://", "http://")) and day.match(str(rule.get("date") or ""))):
        return False
    if not (rule.get("kinds") or rule.get("cvar_pattern")):
        return False
    expires = str(rule.get("expires") or "")
    if expires:
        if not day.match(expires):
            return False
        return expires >= (today or date.today().isoformat())
    return True


def cvar_id(cvar: str, value) -> str:
    """Identificador de una modificación concreta: la variable y su valor (otro valor es otra modificación)."""
    return f"cvar:{str(cvar).strip().lower()}={str(value).strip()}"


def consented(consents: dict, assessment: dict) -> bool:
    """¿Aceptó la persona el aviso de ESTA modificación tal como es ahora?"""
    mine = (consents or {}).get(assessment["id"])
    return bool(mine) and mine.get("fingerprint") == assessment["fingerprint"]


def may_apply(consents: dict, assessment: dict) -> bool:
    if assessment["level"] == RESTRICTED:
        return False
    return not assessment["needs_consent"] or consented(consents, assessment)
