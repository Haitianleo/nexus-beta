"""Visual limits are relative to the player's original value, per file and section."""
from . import scales
from .adaptive import VISUAL_BUDGET


def original(changes, ident, current):
    own = (changes.get("coach_files") or {}).get(ident)
    last = (changes.get("written") or {}).get(ident)
    if own and own.get("target") == current:
        return own.get("before")
    if last and last.get("value") == current:
        return last.get("original")
    if own or last:
        return None  # outside edit, never overwrite it
    return current


def next_value(scale, start, current, goal, *, recover=False, spare=False):
    if goal not in VISUAL_BUDGET or start is None or current is None:
        return None
    base, now = scales.position(scale, start), scales.position(scale, current)
    if base is None or now is None:
        return None
    floor = max(0, base - VISUAL_BUDGET[goal])
    if recover:
        if now < base and (now < floor or spare):
            return scales.step_up(scale, current)
    elif floor < now <= base:
        return scales.step_down(scale, current)
    return None


def headroom(rows, target):
    """Two non-overlapping windows. Unknown load cannot justify a quality increase."""
    from . import verifier
    if not target or target < 30 or len(rows) < 24:
        return False
    for part in (rows[-24:-12], rows[-12:]):
        stats = verifier.fps_stats(part)
        if (not stats["enough"] or not stats["comparable"] or not verifier.fluency.complete(stats)
                or stats["mean_raw"] < target * .98 or stats["fps_1pct_low_avg"] < target * .90
                or stats["slow_count"] or any(not 0 < (r.get("gpu_usage_percent") or 0) <= 80
                    or (r.get("cpu_max_core_percent") or 0) >= 90 for r in part)):
            return False
    return verifier.fluency.compatible(rows[-24:])
