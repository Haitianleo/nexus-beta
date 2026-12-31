"""Validate a small, coherent trial and replace its file once, after a full dry run."""
import os
import tempfile
from pathlib import Path

from . import discovery, formats, priority, scales, trial_history, verifier, writers


def choose(steps, limits, stats, goal, target, tests):
    if (not stats or stats.get("samples", 0) < 30 or not stats.get("fps_avg") or limits.get("capped")
            or stats.get("fps_std", 0) > stats["fps_avg"] * .15
            or not limits.get("confirmed") or goal == "ultra"):
        return []
    if goal != "max_fps" and stats["fps_avg"] > target * .80:
        return []
    size = 3 if goal == "max_fps" or stats["fps_avg"] < target * .65 else 2
    blocked = set(tests.get("separate", []))
    for resource in ("vram", "ram", "gpu", "cpu"):
        if resource not in limits["confirmed"]:
            continue
        candidates = []
        for step in steps:
            if (step["key"] in blocked or trial_history.location(step) in blocked
                    or step["scale_source"] in (scales.PRESET, scales.MENU, scales.LEARNED)
                    or not priority.relief(step["category"], limits, [resource])):
                continue
            if candidates and (step["file"] != candidates[0]["file"]
                               or any(s["category"] == step["category"] for s in candidates)):
                continue
            candidates.append(step)
            if len(candidates) == size:
                break
        if len(candidates) >= 2:
            return candidates
    return []


def replace(path, steps, backup, guard, undo=False):
    if discovery.linked(path) or not path.is_file() or path.stat().st_size > formats.MAX_BYTES:
        raise ValueError
    original = changed = path.read_bytes()
    fmt = formats.sniff(path, original)
    if fmt not in writers.FORMATS or formats.packed.kind(original):
        raise ValueError
    for s in steps:
        current = writers.get_value(changed, fmt, s["section"], s["key"])
        if current is None:
            raise ValueError
        if undo and current != s["target"]:
            continue  # leave user and game changes alone
        if not undo and current != s["before"]:
            raise ValueError
        changed, _ = writers.set_value(changed, fmt, s["section"], s["key"],
                                       s["before"] if undo else s["target"])
    if changed == original:
        return
    if not undo and any(writers.get_value(changed, fmt, s["section"], s["key"]) != s["target"] for s in steps):
        raise ValueError
    if not backup.is_file():
        if undo:
            raise ValueError
        backup.parent.mkdir(parents=True, exist_ok=True)
        with backup.open("xb") as stream:
            stream.write(original)
        if backup.read_bytes() != original:
            raise ValueError
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(changed)
            stream.flush()
            os.fsync(stream.fileno())
        except OSError:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        if tmp.read_bytes() != changed or not guard() or discovery.linked(path) or path.read_bytes() != original:
            raise ValueError
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def improved(trial, after, kept):
    before = trial["baseline"]
    if (not kept or not after.get("enough") or after["samples"] < 30
            or after["fps_std"] > after["fps_avg"] * .15):
        return False
    return verifier.evaluate_change(before, after, trial.get("original"))["positive"]
