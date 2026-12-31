"""Una prueba temporal de sombras en un proyecto con NexusDisplay.

Nunca se da por bueno un cambio por el acuse de recibo del grupo. La activación y
la restauración requieren dos lecturas efectivas en intervalos distintos.
"""
from __future__ import annotations

from collections import Counter, deque
import math
from statistics import median
from ..game_center.gameplay import one_percent_low
from . import verifier


def measure(windows):
    frames = [t / 10 for w in windows for t in w["times"]]
    if not frames:
        return {}
    return {"fps": round(1000 * len(frames) / sum(frames), 2),
            "low": one_percent_low([Counter(frames)]),
            "gpu": round(median(w["gpu"] for w in windows), 3),
            "cpu": round(median(w["game"] for w in windows), 3),
            "render": round(median(w["render"] for w in windows), 3)}


def evidence(windows):
    rows = []
    for w in windows:
        t = w["times"]
        if t:
            rows.append({"fps": 10000 * len(t) / sum(t), "_frames": Counter(x / 10 for x in t)})
    result = verifier.summarize_valid(rows, {})
    # The live adapter retains frame order. Distribute the tail across complete
    # contiguous blocks without padding, duplication or losing short windows.
    times = [x / 10 for w in windows for x in w["times"]]
    n = len(times) // 100
    if result["enough"] and n:
        blocks = [{"_frames": Counter(times[i*len(times)//n:(i+1)*len(times)//n])} for i in range(n)]
        result.update(verifier.fluency.frame_stats(blocks))
        result["mean_raw"] = 1000 * len(times) / sum(times)
        result["fps_avg"] = round(result["mean_raw"], 1)
        result["segment"] = {"zone": str(windows[0]["zone"])}
    return result


def valid(m):
    if not isinstance(m, dict):
        return False
    for k in ("gpu", "game", "render"):
        if type(m.get(k)) not in (float, int) or not math.isfinite(m[k]) or not 0 < m[k] < 500:
            return False
    times = m.get("times")
    return (isinstance(times, list) and 2 <= len(times) <= 256
            and all(type(t) is int and 0 < t < 10000 for t in times)
            and 3500 <= sum(times) <= 9000
            and all(type(m.get(k)) is int and m[k] > 0 for k in ("res","cascades")))


class Session:
    """One adjacent level, renewable session permission and bounded retry."""
    def __init__(self, target, *, authorize, isolated_benchmark=False):
        if type(target) is not int or not 30 <= target <= 240:
            raise ValueError("Objetivo de FPS inválido")
        self.target = target
        self.authorize = authorize is True
        self.isolated = isolated_benchmark is True
        self.budget = 1000 / target
        self.history = deque(maxlen=12)
        self.measurement = deque(maxlen=60)
        self.events = []
        self.samples = {}
        self.status = "observe"
        self.last = self.sent = self.until = self.attempts = self.ok = 0
        self.initial = self.reduced = self.first = None
        self.baseline = self.accepted = self.evaluation = None
        self.cost = None
        self.owned = False
        self.failed = False
        self.paused = False
        self.zone = self.before_zone = self.invalid_since = None

    def _mark(self, state, tick, reason):
        self.status = state
        self.history.clear()
        self.measurement.clear()
        self.ok = 0
        self.sent = tick
        self.events.append({"at": tick, "state": state, "reason": reason, **self.samples})
        self.events = self.events[-48:]
        return state

    def _undo(self, channel, tick, reason):
        if reason in ("missing", "incomparable"):
            self.paused = True
        if not channel.restore():
            self.failed = True
            return self._mark("unconfirmed", tick, reason)
        self.owned = False
        return self._mark("restoring", tick, reason)

    def step(self, sample, channel):
        tick, m, state = sample["tick"], sample.get("metrics"), sample["state"]
        if self.failed or tick <= self.last:
            return self.status
        gap = tick - self.last
        self.last = tick
        level = sample.get("level")
        if self.first is None:
            self.first = tick
        if self.paused or not self.authorize or sample.get("locked"):
            self.paused = True
            if self.owned:
                return self._undo(channel, tick, "revoked")
            if self.status != "restoring":
                return "read_only"
        if state in ("overridden", "stale", "denied", "failed", "cancelled"):
            self.failed = True
            return self._mark("manual" if state in ("overridden","stale") else "unconfirmed", tick, state)
        if self.status in ("lowering", "restoring") and tick - self.sent > 4000:
            self.failed = True
            if self.owned:
                channel.restore()
            return self._mark("unconfirmed", tick, "timeout")
        if not isinstance(m, dict) or type(level) is not int:
            self.history.clear()
            self.measurement.clear()
            if self.owned and tick-self.sent > 10000:
                return self._undo(channel, tick, "missing")
            return "missing"
        signature = (level, m.get("res"), m.get("cascades"))
        if self.status == "restoring":
            self.ok = self.ok + 1 if state == "restored" and signature == self.initial else 0
            if self.ok >= 2:
                self.until = tick + min(60000, 3500 * 2**min(self.attempts-1, 4))
                return self._mark("recovered", tick, "verified")
            return "restoring"
        if self.status == "lowering":
            applied = (state == "active" and level == self.initial[0]-1
                       and all(type(x) is int and x > 0 for x in signature[1:])
                       and signature[1:] != self.initial[1:])
            self.ok = (self.ok + 1 if self.reduced == signature else 1) if applied else 0
            self.reduced = signature if applied else None
            if self.ok >= 2:
                return self._mark("reduced", tick, "verified")
            return "lowering"
        if self.initial and signature != (self.reduced if self.owned else self.initial):
            self.failed = True
            return self._mark("manual", tick, "external_change")
        # No automatic control outside the foreground. Only a lab process running
        # its own offscreen route may explicitly opt into a headless benchmark.
        focus_lost = not self.isolated and m.get("front") != 1
        if focus_lost or m.get("zone") not in (1, 2) or gap>1400 or not valid(m):
            self.history.clear()
            self.measurement.clear()
            self.invalid_since = self.invalid_since or tick
            if self.owned and tick-self.invalid_since >= 10000:
                return self._undo(channel, tick, "focus_lost" if focus_lost else "missing")
            return "waiting"
        self.invalid_since = None
        if self.zone != m["zone"]:
            self.zone = m["zone"]
            self.history.clear()
            self.measurement.clear()
            # Do not attribute a new scene's lower GPU cost to the setting.
            if self.owned and self.cost is None and self.before_zone != self.zone:
                self.evaluation = "pending"
                return self._undo(channel, tick, "incomparable")
            if self.initial:
                return "sampling"
        if not self.initial:
            self.initial = signature
        self.history.append(m)
        self.measurement.append(m)
        self.samples = measure(self.history)
        if len(self.history)<12 or not self.samples.get("low") or tick < self.until:
            return "sampling"
        budget = self.budget
        gpu = self.samples["gpu"]
        lows = self.samples["low"]
        fps = self.samples["fps"]
        if not self.owned:
            slow = sum(10000*len(w["times"])/sum(w["times"]) < self.target*.95 for w in self.history)
            limited = sum(w["gpu"] >= budget*.93 and w["gpu"] > w["game"]*1.15
                          and w["gpu"] >= w["render"]*.90 for w in self.history)
            if (level <= 0 or limited < 8 or slow < 8 or lows >= self.target*.93
                    or self.attempts >= 5 or state not in ("idle","restored")):
                return "observe"
            self.before = evidence(self.measurement)
            if self.baseline and self.baseline.get("segment") != self.before.get("segment"):
                self.baseline = self.accepted = None
            if not self.before.get("enough"):
                return "waiting"
            self.baseline = self.baseline or self.before
            self.high_gpu = gpu
            self.cost = None
            self.before_zone = self.zone
            self.evaluation = None
            self.attempts += 1
            channel.change(True,"ShadowGroup",level,level-1,"S")
            self.owned = True
            return self._mark("lowering",tick,"gpu_pressure")
        if self.cost is None or (self.evaluation == "pending" and self.before_zone == self.zone
                                 and len(self.measurement) > 12 and self.before.get("low_samples", 0) >= 6
                                 and not self.scored):
            first_check = self.cost is None
            if first_check:
                self.cost = max(0.5, self.high_gpu-gpu)
            # A transient change is never persisted as training data. The same
            # scoring rules are used for the paired benchmark and the agent.
            after = evidence(self.measurement)
            self.scored = after.get("low_samples", 0) >= 6
            decision = verifier.evaluate_change(self.accepted or self.before,after,self.baseline)
            self.evaluation = decision["state"]
            # Even short intervals can establish a gross regression. Never
            # accept one just because individual 1 % low readings are missing.
            reference = max(v["mean_raw"] for v in
                            (self.baseline, self.accepted or self.before, self.before))
            if after.get("enough") and after["mean_raw"] < .95 * reference:
                self.evaluation = "review"
            if self.evaluation in ("review","restore"):
                self.paused = True
                return self._undo(channel,tick,"regression")
            if self.evaluation == "keep":
                self.accepted = after
            if first_check:
                self.history.clear()
                return "measured"
        safe = budget - max(1, budget*.10) - self.cost
        spare = sum(max(w["gpu"],w["game"],w["render"]) < safe for w in self.history)
        if spare >= 11 and fps >= self.target*.98 and lows >= self.target*.85:
            return self._undo(channel,tick,"headroom")
        return "hold"

