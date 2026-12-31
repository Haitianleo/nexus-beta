"""Optimización adaptativa (0.42): perfil de rendimiento por PC y juego, aprendizaje local y la regla única para
decidir si un cambio probado se conserva o se restaura.

- Perfil: `game_config/profiles/<huella del PC>/<juego>.json`. Guarda el hardware, la configuración y la medición
  de partida, y cada experimento (antes, después, cambio visual y resultado). Los resultados de un PC no se mezclan
  con los de otro: la huella del PC es parte de la ruta.
- Aprendizaje local: se puede apagar y borrar. Apagado, no se guarda nada nuevo ni se usa lo guardado.
- `judge`: lo mismo para AUTO AI y para la guía. Se conserva solo lo que mejora de forma clara SIN empeorar los
  bajones (1 % low), sin disparar el peor fotograma y sin bajar la calidad más de lo que permite el objetivo.

Todo es local: nada sale del PC.
"""

from __future__ import annotations

import json
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import verifier

KEEP, REVERT, UNCLEAR = "keep", "revert", "unclear"
MEASURED, ESTIMATED = "measured", "estimated"
# Cuántos niveles de calidad puede bajar un solo cambio sin que la persona lo autorice, según su objetivo.
VISUAL_BUDGET = {"max_fps": 3, "auto": 2, "balanced": 1, "ultra": 0}
MAX_EXPERIMENTS = 300
MAX_INITIAL_SETTINGS = 400
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(text))[:120]


# ---------------------------------------------------------------- cuánto baja la calidad un cambio

def _num(value):
    try:
        return float(str(value).split("·")[0].strip())
    except (TypeError, ValueError):
        return None


def visual_drop(before, after, visible: bool = True) -> tuple[int | None, str]:
    """Niveles de calidad que baja un cambio y de dónde sale el número.
    - Con los dos valores conocidos: la diferencia (medida).
    - Sin el valor de antes (variable del motor nunca escrita): se supone el nivel alto habitual, 3 (estimado).
    - Apagar algo visible (valor 0): cuenta como 2 niveles."""
    a, b = _num(before), _num(after)
    if b is None:
        return None, "no se sabe"
    if b > 4 or (a is not None and a > 4):
        return None, "no es un nivel de calidad: no se cuenta en niveles"   # p. ej. una resolución de sombras
    if a is None:
        if not visible:
            return 0, "no cambia lo que se ve"
        return (2 if b == 0 else max(0, int(round(3 - b)))), "estimado: no se sabía el valor de antes"
    drop = int(round(a - b))
    if drop <= 0:
        return 0, "no baja la calidad"
    return drop, "medido: valor de antes y después"


# ---------------------------------------------------------------- la decisión

def judge(impact: dict, before: dict | None, after: dict | None, drop: int | None, goal: str) -> dict:
    """¿Conservar o restaurar? impact = verifier.impact (FPS y 1 % low); before/after = pcfit.measure
    (frametime, peor fotograma, CPU, GPU, VRAM, RAM). Nada se conserva sin una mejora clara."""
    before, after = before or {}, after or {}
    reasons, warnings = [], []
    verdict = impact.get("verdict")
    fps_before, fps_delta = impact.get("fps_before"), impact.get("fps_delta")
    low_before, low_after = impact.get("low_before"), impact.get("low_after")
    low_delta = None if low_before is None or low_after is None else round(low_after - low_before, 1)
    low_worse = low_delta is not None and -low_delta >= max(2.0, (low_before or 0) * 0.08)
    low_better = low_delta is not None and low_delta >= max(3.0, (low_before or 0) * 0.10)
    wb, wa = before.get("worst_frame_ms"), after.get("worst_frame_ms")
    spikes = wb is not None and wa is not None and wa - wb >= max(5.0, wb * 0.25)
    budget = VISUAL_BUDGET.get(goal, 1)
    too_ugly = drop is not None and drop > budget
    if low_worse:
        warnings.append(f"Empeora los bajones: el 1 % más lento pasa de {low_before} a {low_after} FPS.")
    if spikes:
        warnings.append(f"Aparecen tirones: el peor fotograma pasa de {wb} a {wa} ms.")
    if too_ugly:
        warnings.append(f"Baja la calidad {drop} niveles y el objetivo elegido permite {budget}.")
    if verdict == verifier.IMPACT_UNCLEAR or verdict is None:
        decision = UNCLEAR
        reasons.append("Todavía no hay mediciones suficientes para saber si mejora.")
    elif warnings:
        decision = REVERT
        reasons.append("Se restaura: solo se conservaría con tu autorización expresa.")
    elif verdict == verifier.IMPACT_GAIN:
        decision = KEEP
        reasons.append(f"Mejora clara: {fps_delta:+} FPS de media sobre {fps_before}.")
    elif low_better and verdict != verifier.IMPACT_LOSS:
        decision = KEEP
        reasons.append(f"Menos bajones: el 1 % más lento pasa de {low_before} a {low_after} FPS sin perder media.")
    elif verdict == verifier.IMPACT_LOSS:
        decision = REVERT
        reasons.append(f"Empeora: {fps_delta:+} FPS de media.")
    else:
        decision = REVERT
        reasons.append("Sin una diferencia medible: no merece perder calidad.")
    evaluation = impact.get("evaluation")
    if evaluation and not warnings:
        decision = KEEP if evaluation["positive"] else (
            UNCLEAR if evaluation["state"] in ("pending", "baseline") else REVERT)
        reasons = [evaluation["message"]]
    resources = {}
    for key, label in (("gpu_percent", "GPU"), ("cpu_percent", "CPU"), ("cpu_max_core_percent", "Núcleo"),
                       ("vram_used_gb", "VRAM"), ("ram_percent", "RAM"), ("frametime_ms", "Frametime")):
        if before.get(key) is not None and after.get(key) is not None:
            resources[label] = {"before": before[key], "after": after[key], "delta": round(after[key] - before[key], 2)}
    return {"decision": decision, "reasons": reasons, "warnings": warnings, "needs_authorization": bool(warnings),
            "fps_delta": fps_delta, "low_delta": low_delta, "visual_drop": drop, "visual_budget": budget,
            "resources": resources, "basis": MEASURED}


# ---------------------------------------------------------------- perfiles y aprendizaje local

class ProfileStore:
    """Perfiles de rendimiento por PC y juego, en la carpeta de datos de NEXUS."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root) / "profiles"
        self.settings_file = Path(root) / "learning.json"

    # ---- interruptor
    def enabled(self) -> bool:
        try:
            return json.loads(self.settings_file.read_text(encoding="utf-8")).get("enabled", True) is not False
        except (OSError, ValueError):
            return True

    def set_enabled(self, on: bool) -> None:
        self.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.settings_file.write_text(json.dumps({"enabled": bool(on), "at": _now()}), encoding="utf-8")

    # ---- lectura y escritura
    def path(self, pc: str, game_id: str) -> Path:
        return self.root / _safe(pc) / (_safe(game_id) + ".json")

    def load(self, pc: str, game_id: str) -> dict | None:
        try:
            data = json.loads(self.path(pc, game_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and data.get("pc") == pc else None

    def _save(self, profile: dict) -> None:
        from nexus_agent.core import readonly
        if readonly.blocked("profiles.save"):
            return
        path = self.path(profile["pc"], profile["game"])
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def ensure(self, pc: str, game_id: str, *, hardware: dict, settings: list[dict], measure: dict,
               build: str | None) -> dict | None:
        """El perfil de este PC y juego; si no existe, lo crea con la configuración y la medición de partida."""
        if not self.enabled():
            return None
        with _lock:
            profile = self.load(pc, game_id)
            if profile is None:
                profile = {"pc": pc, "game": game_id, "created": _now(), "hardware": hardware,
                           "initial": {"at": _now(), "build": build,
                                       "settings": {f"{s.get('section', '')}/{s['key']}": s.get("value")
                                                    for s in settings[:MAX_INITIAL_SETTINGS] if s.get("key")},
                                       "measure": measure},
                           "experiments": []}
                self._save(profile)
            elif profile.get("hardware") != hardware:
                profile["hardware"] = hardware                # mismo PC (misma huella): datos de uso al día
                self._save(profile)
        return profile

    def add(self, pc: str, game_id: str, experiment: dict) -> bool:
        if not self.enabled():
            return False
        with _lock:
            profile = self.load(pc, game_id)
            if profile is None:
                return False
            experiment = {"at": _now(), "pc": pc, "basis": MEASURED, **experiment}
            profile["experiments"] = (profile.get("experiments") or [])[-(MAX_EXPERIMENTS - 1):] + [experiment]
            self._save(profile)
        return True

    def results(self, pc: str, game_id: str) -> list[dict]:
        """Experimentos MEDIDOS en este PC y este juego (vacío si el aprendizaje está apagado)."""
        if not self.enabled():
            return []
        profile = self.load(pc, game_id) or {}
        return [e for e in profile.get("experiments") or [] if e.get("pc") == pc and e.get("basis") == MEASURED]

    def summary(self) -> dict:
        pcs, games, experiments = set(), 0, 0
        if self.root.is_dir():
            for folder in self.root.iterdir():
                if folder.is_dir():
                    pcs.add(folder.name)
                    for f in folder.glob("*.json"):
                        games += 1
                        try:
                            experiments += len(json.loads(f.read_text(encoding="utf-8")).get("experiments") or [])
                        except (OSError, ValueError):
                            pass
        return {"enabled": self.enabled(), "pcs": len(pcs), "profiles": games, "experiments": experiments,
                "where": str(self.root),
                "note": "Se guarda solo en este PC. NEXUS no lo envía: no va en el contador anónimo de uso ni en el "
                        "diagnóstico que puedes exportar."}

    def erase(self, game_id: str | None = None) -> int:
        """Borra el aprendizaje (todo o de un juego, en todos los PC). Devuelve cuántos perfiles borró."""
        removed = 0
        with _lock:
            if not self.root.is_dir():
                return 0
            if game_id is None:
                removed = sum(1 for _ in self.root.rglob("*.json"))
                shutil.rmtree(self.root, ignore_errors=True)
                return removed
            for f in self.root.glob(f"*/{_safe(game_id)}.json"):
                f.unlink(missing_ok=True)
                removed += 1
        return removed


def learned_for(results: list[dict], keys: list[str], category: str | None) -> dict | None:
    """El experimento medido más reciente que corresponde a un ajuste: primero por su clave exacta, si no por su tipo
    de ajuste (dicho así: «mismo tipo de ajuste»)."""
    wanted = {k.lower() for k in keys if k}
    exact = [e for e in results if wanted & {k.lower() for k in e.get("keys") or []}]
    if exact:
        return {**exact[-1], "match": "exact"}
    same = [e for e in results if category and e.get("category") == category]
    return {**same[-1], "match": "category"} if same else None
