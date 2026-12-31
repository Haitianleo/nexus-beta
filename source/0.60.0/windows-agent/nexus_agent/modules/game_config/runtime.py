"""NEXUS Dev. Un único proyecto cooperativo y permiso limitado a su sesión."""
from __future__ import annotations

import threading
import time

from nexus_agent.core import readonly
from . import nexus_display
from .smooth import Session


class Monitor:
    def __init__(self):
        self._lock = threading.RLock()
        self._thread = None
        self._stop = threading.Event()
        self._state = {}
        self._seen_at = -100
        self._sources = []

    def _discover(self, refresh=False):
        if refresh or time.monotonic() - self._seen_at >= 1:
            self._sources = [item for item in nexus_display.sources()
                             if item["name"] == "NexusSample" and item["version"] == "5.9" and item["mask"] & 1]
            self._seen_at = time.monotonic()
        return self._sources

    def status(self):
        with self._lock:
            live = self._thread is not None and self._thread.is_alive()
            sources = [] if live else self._discover()
            return {**self._state, "connected": live, "available": len(sources) == 1,
                    "session": sources[0]["id"] if len(sources) == 1 else None}

    def start(self, key, target, confirmed):
        with self._lock:
            if confirmed is not True or readonly.active():
                raise PermissionError("Falta permiso")
            if self._thread and self._thread.is_alive():
                raise ValueError("Ya hay una prueba en curso.")
            sources = self._discover(True)
            if len(sources)!=1 or sources[0]["id"] != key:
                raise ValueError("Sesión distinta")
            policy = Session(target, authorize=True)
            channel = nexus_display.Live(sources[0], True)
            self._stop.clear()
            self._state = {"status":"sampling", "target":target, "events":[]}
            self._thread = threading.Thread(target=self._run, args=(channel,policy),
                                            name="nexus-display", daemon=True)
            try:
                self._thread.start()
            except Exception:
                channel.close()
                raise

    def stop(self):
        with self._lock:
            self._stop.set()
            worker = self._thread
        if worker and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=3)

    def _run(self, channel, policy):
        status = "stopped"
        try:
            while not self._stop.wait(.18):
                if readonly.active():
                    break
                sample = channel.poll()
                if sample.get("mode") != "live" or sample.get("tick") == policy.last:
                    continue
                metrics = sample.get("metrics") or {}
                if isinstance(metrics, dict) and metrics.get("zone")==-1 and metrics.get("pass")==-1 and not policy.first:
                    continue
                if not isinstance(metrics,dict) or metrics.get("zone") not in (0,1,2) or type(metrics.get("pass")) is not int:
                    status = "unsupported"
                    break
                state = policy.step(sample, channel)
                with self._lock:
                    self._state.update(status=state, level=sample["level"], active=policy.owned,
                                       front=bool(metrics.get("front")), resolution=metrics.get("res"),
                                       metrics=dict(policy.samples), events=list(policy.events[-6:]),
                                       evaluation=policy.evaluation)
                if policy.failed or policy.paused and policy.status=="recovered":
                    status = policy.status
                    break
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            status = "unconfirmed" if policy.owned or policy.status=="restoring" else "offline"
        finally:
            try:
                if policy.owned or policy.status=="restoring":
                    channel.restore()
                    status = "unconfirmed"
                    end = time.monotonic()+2.5
                    match = None
                    while time.monotonic()<end:
                        time.sleep(.12)
                        reply = channel.poll()
                        if reply.get("state")=="overridden":
                            status = "manual"
                            break
                        m=reply.get("metrics") or {}
                        if reply.get("state")=="restored" and (
                                reply.get("level"),m.get("res"),m.get("cascades")) == policy.initial:
                            if match is not None and reply.get("tick",0)>match:
                                status = "recovered"
                                break
                            match = reply.get("tick")
                        else:
                            match = None
            except (OSError, ValueError, TypeError, KeyError, OverflowError):
                status = "unconfirmed"
            finally:
                channel.close()
                with self._lock:
                    self._state.update(status=status, active=False)
                    if status=="recovered" and policy.initial:
                        self._state.update(level=policy.initial[0], resolution=policy.initial[1])
                    self._seen_at=-100

