"""Registro de operaciones (JSON Lines, solo anexar).

Todo cambio que NEXUS aplique al sistema (ajustes gráficos, modo de pantalla,
apagado...) debe pasar por aquí para poder explicarlo y revertirlo.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def record(self, actor: str, action: str, outcome: str = "ok", **detail) -> dict:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "actor": actor,
            "action": action,
            "outcome": outcome,
            "detail": detail,
        }
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def read(self, limit: int | None = None) -> list[dict]:
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as fh:
            entries = [json.loads(line) for line in fh if line.strip()]
        return entries[-limit:] if limit else entries
