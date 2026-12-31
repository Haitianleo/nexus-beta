"""Verificador (fase 2): cambiar UN ajuste y comprobar qué hace el juego con él.

Es el procedimiento que se hizo a mano con Phantom Blade, convertido en reglas:

1. Con el juego cerrado: copia de seguridad, se escribe una sola línea y se
   comprueba que el archivo cambió solo en esa línea.
2. La persona abre el juego, juega un poco y lo cierra. NEXUS no puede hacerlo.
3. Al cerrarse: si el archivo conserva el valor, el ajuste queda VERIFICADO en
   este juego; si el juego lo devolvió a otro valor, queda SOLO_MENU.
4. Aparte, se comparan los FPS medidos antes y después. Que el valor se conserve
   no demuestra que cambie el rendimiento: son dos resultados distintos.

Un experimento por juego cada vez; nunca varios ajustes a la vez.
"""

from __future__ import annotations

import os
import math
import statistics
from decimal import Decimal
import re
from datetime import datetime, timezone
from pathlib import Path

from nexus_agent.modules.smart_graphics.ue_config import UEConfig

from nexus_agent.modules.game_center.gameplay import gameplay_rows, one_percent_low, why_not_gameplay

from . import fluency, formats, ue_save, writers

OTHER_FORMATS = ("kv", "cfg", "json", "yaml", "toml", "xml")      # los INI siguen por UEConfig, como siempre

MIN_SAMPLES = 12
PLAYING_GPU = 40


class VerifyError(Exception):
    pass


def exclusion(row):
    why = why_not_gameplay(row)
    if why:
        return why
    fps = row.get("fps")
    if not isinstance(fps, (float, int)) or not math.isfinite(fps) or fps <= 0:
        return "sin FPS"
    # Una GPU ociosa no basta para descartar un juego ligero o limitado por CPU.
    if (row.get("gpu_usage_percent") or 0) < PLAYING_GPU:
        if not (row.get("foreground") is True and (row.get("session_seconds") or 0) >= 30
                and (row.get("_frames") or row.get("fps_1pct_low"))):
            return "actividad sin confirmar"
    return None


def _playing(rows: list[dict]) -> list[dict]:
    return [r for r in rows if not exclusion(r)]


def fps_stats(rows: list[dict], minimum: int = MIN_SAMPLES) -> dict:
    playing, skipped = [], {}
    for row in rows:
        why = exclusion(row)
        if why:
            skipped[why] = skipped.get(why, 0) + 1
        else:
            if len(playing) and (row.get("session_seconds") or 0) < (playing[-1].get("session_seconds") or 0):
                row = dict(row, _break=True)
            playing.append(row)
    return summarize_valid(playing, skipped, minimum)


def summarize_valid(playing, skipped, minimum=MIN_SAMPLES):
    """Aggregate intervals already filtered by the recorder or live adapter."""
    n = len(playing)
    result = {"enough": n >= minimum, "samples": n, "excluded": skipped,
              "fps_avg": None, "fps_1pct_low_avg": None, "fps_std": None}
    if n < minimum or not n:
        return result
    measured = fluency.frame_stats(playing)
    if not measured:
        lows = [r.get("fps_1pct_low") for r in playing]
        lows = [v for v in lows if type(v) in (float, int) and v > 0 and math.isfinite(v)]
        measured = {"low_samples": len(lows), "low_method": "typical",
                    "low_std": statistics.pstdev(lows) if lows else None,
                    "fps_1pct_low_avg": round(statistics.median(lows), 1) if lows else None}
    values = [r["fps"] for r in playing]
    return {**result, **measured, "fps_avg": round(statistics.mean(values), 1),
            "mean_raw": statistics.mean(values), "fps_std": statistics.pstdev(values),
            "comparable": fluency.compatible(playing), "segment": fluency.segment(playing)}


QUICK_SAMPLES = 6        # con datos muy claros basta medio minuto de juego
LONG_SAMPLES = 240       # tras unos 20 minutos sin diferencia clara, se da por «no sube»
RISES, FLAT, UNCLEAR = "sube", "no_sube", "dudoso"


def _margin(before, after, std="fps_std", count="samples"):
    return 3 * sum(row[std] ** 2 / row[count] for row in (before, after)) ** .5


def reliable_lows(stats):
    if stats.get("low_method") == "1pct":
        return stats.get("low_samples", 0) >= QUICK_SAMPLES
    # Legacy measurements did not store the number of valid low readings.
    return "low_samples" not in stats or stats["low_samples"] >= max(QUICK_SAMPLES, stats["samples"] / 2)


def protects_lows(before, after):
    low = before.get("fps_1pct_low_avg")
    if not low:
        return False
    return (reliable_lows(before) and reliable_lows(after)
            and (after.get("fps_1pct_low_avg") or 0) >= low)


def clear_low_gain(before, after):
    if not protects_lows(before, after):
        return False
    gain = after["fps_1pct_low_avg"] - before["fps_1pct_low_avg"]
    if before.get("low_std") is not None and after.get("low_std") is not None:
        if gain <= _margin(before, after, "low_std", "low_samples"):
            return False
    return (Decimal(str(after["fps_1pct_low_avg"])) - Decimal(str(before["fps_1pct_low_avg"]))
            >= max(Decimal("3"), Decimal(str(before["fps_1pct_low_avg"])) * Decimal("0.10")))


def compare(before: dict, after: dict) -> str:
    """¿Suben los FPS de forma clara? No hay tiempo fijo: decide en cuanto los datos lo permiten.

    Compara la diferencia de medias con lo que varían los FPS dentro de cada tramo. Si la
    diferencia se pierde en ese ruido, la respuesta es «dudoso» y hay que seguir midiendo.
    """
    if not (before.get("enough") and after.get("enough")):
        return UNCLEAR
    delta = after["fps_avg"] - before["fps_avg"]
    step = max(3.0, before["fps_avg"] * 0.05)
    if before.get("fps_std") is None or after.get("fps_std") is None:      # medición antigua, sin dispersión
        return RISES if delta >= step else FLAT
    # Las muestras seguidas se parecen entre sí, así que el margen se toma amplio (3 errores típicos).
    margin = _margin(before, after)
    if delta >= step and delta - margin > 0:
        return RISES
    if delta + margin < step or after["samples"] >= LONG_SAMPLES:
        return FLAT
    return UNCLEAR


IMPACT_GAIN, IMPACT_LOSS, IMPACT_NONE, IMPACT_UNCLEAR = "MEJORA", "EMPEORA", "SIN_EFECTO", "DUDOSO"


def impact(before: dict, after: dict) -> dict:
    """Cuánto cambian los FPS y los bajones respecto a una referencia, y si la diferencia es clara.

    Para la guía de ajustes: no busca solo «sube», también dice cuándo un cambio no se nota
    (SIN_EFECTO) y cuándo los datos no permiten saberlo (DUDOSO).
    """
    result = {"verdict": IMPACT_UNCLEAR, "fps_before": before.get("fps_avg"), "fps_after": after.get("fps_avg"),
              "fps_delta": None, "fps_pct": None, "low_before": before.get("fps_1pct_low_avg"),
              "low_after": after.get("fps_1pct_low_avg"), "low_delta": None, "samples": after.get("samples", 0)}
    if not (before.get("enough") and after.get("enough")):
        return result
    base = before["fps_avg"]
    delta = after["fps_avg"] - base
    if before.get("fps_std") is not None and after.get("fps_std") is not None:
        margin = _margin(before, after)
    else:                                                # medición antigua, sin dispersión
        margin = max(2.0, base * 0.03)
    noticeable = max(1.5, base * 0.02)                   # por debajo de esto no se nota jugando
    if delta >= noticeable and delta - margin > 0:
        verdict = IMPACT_GAIN
    elif -delta >= noticeable and -delta - margin > 0:
        verdict = IMPACT_LOSS
    elif abs(delta) + margin < max(3.0, base * 0.04):    # todo el margen cae dentro de «no se nota»
        verdict = IMPACT_NONE
    else:
        verdict = IMPACT_UNCLEAR
    low_delta = None
    if result["low_before"] is not None and result["low_after"] is not None:
        low_delta = round(result["low_after"] - result["low_before"], 1)
    result.update(verdict=verdict, fps_delta=round(delta, 1), fps_pct=round(delta / base * 100, 1) if base else None,
                  low_delta=low_delta, margin=round(margin, 1))
    return result


def evaluate_change(before: dict, after: dict, original: dict | None = None) -> dict:
    """Una recomendación para la ficha, las pruebas y el aprendizaje. Sin efectos secundarios."""
    data = {"before": before, "after": after, "original": original or before, "positive": False}
    def result(state, message):
        return {**data, "state": state, "message": message, "positive": state == "keep"}
    if not before.get("enough") or not before.get("fps_avg"):
        return result("baseline", "Sin comparación previa")
    if not after.get("enough"):
        return result("pending", "Faltan mediciones")
    a, b = before.get("fps_1pct_low_avg"), after.get("fps_1pct_low_avg")
    if (not a or not b or not reliable_lows(before) or not reliable_lows(after)
            or before.get("low_method") != after.get("low_method")):
        return result("pending", "Falta comprobar la estabilidad")
    # Los registros antiguos sin desviación no permiten atribuir una variación al cambio.
    if any(x.get("fps_std") is None or not x.get("samples") for x in (before, after)):
        return result("pending", "Faltan mediciones comparables")
    previous = before.get("mean_raw", before["fps_avg"])
    initial = (original or {}).get("mean_raw") or (original or {}).get("fps_avg") or previous
    current = after.get("mean_raw", after["fps_avg"])
    floor = Decimal(str(max(initial, previous))) * Decimal("0.95")
    data.update(floor=float(floor), fps_delta=round(current - previous, 2), low_delta=round(b-a, 2))
    # Un tramo con oscilaciones extremas puede mezclar escenas incomparables.
    if _margin(before, after) > previous * .20:
        return result("pending", "Faltan mediciones comparables")
    if (not all(v.get("comparable", True) for v in (before, after, original or before))
            or before.get("segment", {}) != after.get("segment", {})
            or (original or before).get("segment", {}) != before.get("segment", {})):
        return result("pending", "Faltan mediciones comparables")
    if Decimal(str(current)) < floor:
        return result("review", "Pérdida superior al 5 %. Revisa el cambio.")
    if not all(fluency.complete(v) for v in (before, after)):
        return result("pending", "Faltan tiempos de fotograma comparables.")
    old, new = before["slow_per_min"], after["slow_per_min"]
    data.update(slow_delta=round(new-old, 3))
    low_noise = _margin(before, after, "low_std", "low_samples")
    slow_noise = _margin(before, after, "slow_std", "low_samples")
    if a-b > low_noise + 1e-8:
        return result("restore", "Empeoraron los bajones. Recomendamos restaurar.")
    if new-old > slow_noise + 1e-8:
        return result("restore", "Hay más fotogramas muy lentos. Recomendamos restaurar.")
    if b < a or new > old + 1e-8:
        return result("pending", "Falta comprobar la estabilidad")
    if clear_low_gain(before, after):
        return result("keep", "Menos bajones dentro del límite del 5 %.")
    if old > 0 and new <= old * .8 + 1e-8 and old-new > slow_noise:
        return result("keep", "Menos fotogramas muy lentos sin empeorar los bajones.")
    if (b-a + 1e-8 >= max(3, a*.10) or old > 0 and new <= old*.8 + 1e-8
            or impact(before, after)["verdict"] == IMPACT_UNCLEAR):
        return result("pending", "Faltan mediciones comparables")
    return result("flat", "Sin mejora apreciable")


def valid_value(current: str, target: str, known_values: dict | None) -> bool:
    """El valor nuevo tiene que ser uno conocido o, si no se conocen, de la misma forma que el actual."""
    if not target or len(target) > 32 or re.search(r"[\r\n\[\];]", target):
        return False
    if known_values:
        return target in known_values
    if current in ("True", "False"):
        return target in ("True", "False")
    if re.fullmatch(r"-?\d+", current or ""):
        return bool(re.fullmatch(r"-?\d{1,6}", target))
    if re.fullmatch(r"-?\d+\.\d+", current or ""):
        return bool(re.fullmatch(r"-?\d{1,6}\.\d{1,6}", target))
    return False


def read_value(path: Path, section: str, key: str) -> str | None:
    """Valor actual de un ajuste, esté en un INI, en un guardado de Unreal o en el registro (Unity)."""
    from . import registry_store
    if registry_store.is_registry(path):
        return registry_store.read_value(path, section, key)
    raw = path.read_bytes()
    if raw.startswith(ue_save.MAGIC):
        return ue_save.get_value(raw, section, key)
    fmt = formats.sniff(path, raw)
    if fmt in OTHER_FORMATS or (fmt == "ini" and section and key.startswith(section + ".")):
        return writers.get_value(raw, fmt, section, key)
    if fmt == "binary":
        return None
    return UEConfig(raw).get(section, key)


def write_one(path: Path, section: str, key: str, target: str, backup: Path) -> dict:
    """Escribe una sola clave, con copia previa del original, y lo comprueba releyendo."""
    from . import registry_store
    if registry_store.is_registry(path):
        # Preferencias de Unity en el registro: mismo camino (copia de la clave, releer, dejar como estaba).
        try:
            return registry_store.write_one(path, section, key, target, backup)
        except registry_store.RegistryError as exc:
            raise VerifyError(str(exc))
    if not os.access(path, os.W_OK):
        raise VerifyError(f"El archivo es de solo lectura: {path}")
    original = path.read_bytes()
    if original.startswith(ue_save.MAGIC):
        # Guardado de ajustes del juego: se cambian solo los bytes de ese valor.
        try:
            changed, before = ue_save.set_value(original, section, key, target)
        except ue_save.WriteError as exc:
            raise VerifyError(str(exc))
        if not backup.is_file():
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(original)
        tmp = path.with_name(path.name + ".nexus-tmp")
        tmp.write_bytes(changed)
        os.replace(tmp, path)
        if ue_save.get_value(path.read_bytes(), section, key) != target:
            path.write_bytes(original)
            raise VerifyError("El guardado no quedó como se esperaba; se ha dejado como estaba")
        return {"before": before}
    fmt = formats.sniff(path, original)
    if fmt == "binary":
        raise VerifyError("El archivo ha cambiado de formato. No se ha modificado nada.")
    if fmt in OTHER_FORMATS or (fmt == "ini" and section and key.startswith(section + ".")):
        # CFG, JSON, TOML y XML: se cambia solo el trozo de texto de ese valor (writers.set_value).
        try:
            changed, before = writers.set_value(original, fmt, section, key, target)
            if formats.packed.kind(original) and backup.is_file():
                previous = backup.read_bytes()
                try:
                    if (formats.packed.kind(previous) == formats.packed.kind(original)
                            and formats.packed.header(previous) == formats.packed.header(original)
                            and formats.packed.unpack(previous) == formats.packed.unpack(changed)):
                        changed = previous
                except ValueError:
                    pass
        except writers.WriteError as exc:
            raise VerifyError(str(exc))
        if not backup.is_file():
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(original)
        tmp = path.with_name(path.name + ".nexus-tmp")
        tmp.write_bytes(changed)
        os.replace(tmp, path)
        if path.read_bytes() != changed or writers.get_value(changed, fmt, section, key) != target:
            path.write_bytes(original)
            raise VerifyError("El archivo no quedó como se esperaba; se ha dejado como estaba")
        return {"before": before}
    config = UEConfig(original)
    before = config.get(section, key)
    if before is None:
        raise VerifyError("El ajuste ya no está en el archivo")
    if not backup.is_file():   # solo el original: no se pisa con estados intermedios
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(original)
    config.set(section, key, target)
    config.save(path)
    after = UEConfig.load(path)
    original_lines = UEConfig(original).lines
    changed = [1 for a, b in zip(original_lines, after.lines) if a != b]
    if after.get(section, key) != target or len(changed) != 1 or len(after.lines) != len(original_lines):
        path.write_bytes(original)  # algo no cuadra: se deja como estaba
        raise VerifyError("El archivo no quedó como se esperaba; se ha dejado como estaba")
    return {"before": before}


def start(setting: dict, target: str, backup: Path, baseline_rows: list[dict], now: datetime | None = None) -> dict:
    result = write_one(Path(setting["file"]), setting["section"], setting["key"], target, backup)
    return {
        "key": setting["key"], "section": setting["section"], "file": setting["file"],
        "name": setting["name"], "before": result["before"], "target": target,
        "written_at": (now or datetime.now(timezone.utc)).isoformat(),
        "baseline": fps_stats(baseline_rows[-120:]),
        "state": "ESPERANDO",
    }


def evaluate(experiment: dict, rows: list[dict], running: bool) -> dict:
    """Estado del experimento. Solo concluye cuando el juego se abrió y ya está cerrado."""
    after_rows = [r for r in rows if r.get("ts", "") > experiment["written_at"]]
    played = bool(after_rows)
    if not played:
        return {**experiment, "state": "ESPERANDO",
                "message": "Abre el juego, juega un par de minutos en la zona de siempre y ciérralo."}
    if running:
        return {**experiment, "state": "JUGANDO", "samples": len(_playing(after_rows)),
                "message": "Midiendo. Cierra el juego cuando termines para ver el resultado."}
    try:
        current = read_value(Path(experiment["file"]), experiment["section"], experiment["key"])
    except (OSError, ValueError) as exc:
        return {**experiment, "state": "ERROR", "message": f"No se pudo leer el archivo: {exc}"}
    kept = current == experiment["target"]
    after = fps_stats(after_rows)
    base = experiment["baseline"]
    effect, delta = "sin medición suficiente", None
    if after["enough"] and base.get("enough"):
        delta = round(after["fps_avg"] - base["fps_avg"], 1)
        threshold = max(3.0, base["fps_avg"] * 0.05)   # menos que esto es variación normal entre escenas
        measured = all(row.get("fps_std") is not None and row.get("samples") for row in (base, after))
        margin = _margin(base, after) if measured else 0
        if abs(delta) >= threshold and abs(delta) > margin:
            effect = "sube los FPS" if delta > 0 else "baja los FPS"
        elif abs(delta) + margin >= threshold:
            effect = "resultado incierto"
        else:
            effect = "sin efecto medible"
    return {
        **experiment, "state": "CONCLUIDO", "kept": kept, "value_after_game": current,
        # ACEPTADO: el juego conservó el valor. VERIFICADO: además se midió un efecto real.
        "result": ("VERIFICADO" if kept and effect in ("sube los FPS", "baja los FPS")
                   else "ACEPTADO" if kept else "SOLO_MENU"),
        "after": after, "fps_delta": delta, "effect": effect,
        "message": (
            f"El juego conservó el valor {experiment['target']}." if kept
            else f"El juego no conservó el cambio: dejó {current} en lugar de {experiment['target']}."),
    }


def evidence(result: dict) -> str:
    """Frase que queda en la base de conocimiento, con fecha y datos."""
    day = datetime.fromisoformat(result["written_at"]).strftime("%d-%m-%Y")
    base, after = result["baseline"], result.get("after", {})
    if result["kept"]:
        text = (f"Aceptado el {day}: NEXUS cambió {result['before']} → {result['target']}, se abrió y cerró "
                f"el juego y conservó el valor.")
    else:
        text = (f"Probado el {day}: NEXUS escribió {result['target']} y el juego lo devolvió a "
                f"{result['value_after_game']}; solo se cambia desde su menú.")
    if result.get("fps_delta") is not None:
        text += (f" FPS: {base['fps_avg']} antes, {after['fps_avg']} después "
                 f"({result['effect']}; {after['samples']} muestras).")
    else:
        text += " Efecto en los FPS: sin medición suficiente."
    return text
