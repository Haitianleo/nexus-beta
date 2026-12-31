"""Frame-time evidence. Histograms contain milliseconds, not FPS or percentages."""
from __future__ import annotations

import math
import statistics
from collections import Counter
from ..game_center.gameplay import one_percent_low

SLOW_MS = 50.0
MIN_BLOCK = 100
MIN_BLOCKS = 6


def normalized(hist):
    if not isinstance(hist, dict) or not hist:
        return None
    out = Counter()
    for t, n in hist.items():
        try:
            ms = float(t)
        except (TypeError, ValueError, OverflowError):
            return None
        if isinstance(t, bool) or type(n) is not int or not 0 < n <= 100000 or not .01 <= ms < 1000:
            return None
        out[ms] += n
    return out


def frame_stats(rows):
    """Never guess frame order within a stored histogram or fill missing intervals."""
    blocks, pending = [], Counter()
    for row in rows:
        if row.get("_break"):
            if pending:
                return {}
        h = normalized(row.get("_frames"))
        if not h:
            return {}
        pending.update(h)
        if sum(pending.values()) >= MIN_BLOCK:
            blocks.append(pending)
            pending = Counter()
    if not blocks or not math.isfinite(sum(t*n for h in blocks for t,n in h.items())):
        return {}
    blocks[-1].update(pending)
    lows = [one_percent_low([block]) for block in blocks]
    times = [math.fsum(t * n for t, n in h.items()) for h in blocks]
    counts = [sum(n for t, n in h.items() if t > SLOW_MS) for h in blocks]
    rates = [60000 * n / ms for n, ms in zip(counts, times)]
    return {"low_method": "1pct", "low_samples": len(blocks),
            "fps_1pct_low_avg": one_percent_low(blocks),
            "low_std": statistics.pstdev(lows), "slow_std": statistics.pstdev(rates),
            "slow_ms": SLOW_MS, "slow_count": sum(counts), "frame_ms": math.fsum(times),
            "slow_per_min": 60000 * sum(counts) / math.fsum(times),
            "frames": sum(sum(h.values()) for h in blocks)}


def complete(stats):
    return (stats.get("low_method") == "1pct" and stats.get("slow_ms") == SLOW_MS
            and (stats.get("low_samples") or 0) >= MIN_BLOCKS
            and all(type(stats.get(k)) in (int, float) and math.isfinite(stats[k]) and stats[k] >= 0
                    for k in ("fps_1pct_low_avg", "slow_per_min", "low_std", "slow_std"))
            and stats["fps_1pct_low_avg"] > 0)


def compatible(rows):
    for name in ("scene", "zone", "resolution", "game_version", "driver_version", "fps_limit"):
        if len({str(r.get(name)) for r in rows}) > 1:
            return False
    return True


def segment(rows):
    return {k: str(rows[0][k]) for k in ("scene", "zone", "resolution", "game_version",
            "driver_version", "fps_limit") if rows and rows[0].get(k) is not None}
