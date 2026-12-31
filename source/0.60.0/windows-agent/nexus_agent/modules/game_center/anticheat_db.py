"""Antitrampas que no se ven en la carpeta del juego (Fase 4 de la 0.40).

Dos fuentes más, las dos solo para ser más prudente, nunca menos:

1. La lista pública de «Are We Anti-Cheat Yet?» (https://areweanticheatyet.com, licencia MIT):
   relaciona juegos con su antitrampas. Se busca por Steam AppID o por nombre. Formato real de
   `games.json` (mirado el 24-11-2026): una lista de juegos con `name`, `anticheats` (lista de
   nombres) y `storeIds` (`{"steam": "<appid>"}` o `{"epic": {"namespace", "slug"}}`).
   NEXUS la descarga a su carpeta de datos en segundo plano, como mucho una vez por semana, y sin
   red usa la última. No se envía nada: es una descarga de un archivo público.
2. Servicios y controladores del sistema que delatan un antitrampas de núcleo. Si están instalados
   y el juego es de ese editor, se marca (p. ej. `vgc` y `vgk`, de Riot Vanguard).

Lo que sale de aquí es el `anticheat_hint` de un juego: con él NEXUS solo toca controlador y Windows
salvo permiso expreso. Nunca borra el antitrampas que ya se sabía por el lanzador o por la carpeta.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.request
from pathlib import Path

from .registry import HKLM

LOG = logging.getLogger("nexus.config_detector")
LIST_URL = "https://raw.githubusercontent.com/AreWeAntiCheatYet/AreWeAntiCheatYet/master/games.json"
LIST_NAME = "Are We Anti-Cheat Yet?"
REFRESH_SECONDS = 7 * 24 * 3600          # como mucho una descarga por semana
RETRY_SECONDS = 6 * 3600                 # tras un fallo de red no se insiste enseguida
MAX_BYTES = 8_000_000
MAX_LABEL = 60
MIN_NAME = 4                             # nombres más cortos no se comparan: demasiado fácil coincidir por azar
SERVICES_KEY = r"SYSTEM\CurrentControlSet\Services"
SERVICES_TTL = 300.0                     # segundos que vale lo visto en el registro de servicios
# (servicios o controladores del sistema, antitrampas, lanzadores de ese editor)
KERNEL_ANTICHEATS = (
    (("vgc", "vgk"), "Riot Vanguard", ("riot",)),
)


def norm(text: str) -> str:
    """El nombre de un juego reducido a letras y números en minúsculas (como detector.norm)."""
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def label(names) -> str | None:
    """Los antitrampas de una entrada de la lista, en una etiqueta corta."""
    clean = [str(n).strip() for n in names if isinstance(n, str) and str(n).strip()] if isinstance(names, list) else []
    return " + ".join(dict.fromkeys(clean))[:MAX_LABEL] if clean else None


def build_index(games) -> dict:
    """Índice compacto de la lista: {"steam": {appid: antitrampas}, "names": {nombre normalizado: antitrampas}}."""
    steam: dict[str, str] = {}
    names: dict[str, str] = {}
    for entry in games if isinstance(games, list) else []:
        if not isinstance(entry, dict):
            continue
        found = label(entry.get("anticheats"))
        if not found:
            continue
        stores = entry.get("storeIds") if isinstance(entry.get("storeIds"), dict) else {}
        app_id = stores.get("steam")
        if isinstance(app_id, (str, int)) and str(app_id).isdigit():
            steam.setdefault(str(app_id), found)
        key = norm(entry.get("name"))
        if len(key) >= MIN_NAME:
            names.setdefault(key, found)
    return {"steam": steam, "names": names}


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "NEXUS"})      # sin datos de nadie
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read(MAX_BYTES + 1)


class AnticheatKnowledge:
    """La lista descargada y los servicios del sistema, consultables por juego."""

    def __init__(self, data_dir: Path | None, registry=None, fetch=None, clock=time.time) -> None:
        self.path = Path(data_dir) / "game_center" / "anticheat" / "index.json" if data_dir else None
        self._registry = registry
        self._fetch = fetch or _download
        self._clock = clock
        self._lock = threading.Lock()
        self._index: dict | None = None
        self._services: dict[str, tuple[float, bool]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error = ""

    # ---- la lista

    def _load(self) -> dict:
        with self._lock:
            if self._index is None:
                data = {}
                if self.path is not None:
                    try:
                        data = json.loads(self.path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        data = {}
                self._index = data if isinstance(data, dict) else {}
            return self._index

    def status(self) -> dict:
        index = self._load()
        return {"source": LIST_NAME, "games": len(index.get("names") or {}), "fetched_at": index.get("fetched_at"),
                "error": self.last_error}

    def due(self) -> bool:
        index = self._load()
        now = self._clock()
        if now - float(index.get("fetched_at") or 0) < REFRESH_SECONDS:
            return False
        return now - float(index.get("tried_at") or 0) >= RETRY_SECONDS

    def refresh(self, force: bool = False) -> bool:
        """Descarga la lista si toca y guarda su índice. False si no tocaba o si falló (queda la anterior)."""
        if not force and not self.due():
            return False
        now = self._clock()
        try:
            raw = self._fetch(LIST_URL)
            if len(raw) > MAX_BYTES:
                raise ValueError("la lista es demasiado grande")
            built = build_index(json.loads(raw.decode("utf-8")))
            if not built["names"]:
                raise ValueError("la lista no tiene la forma esperada")
        except Exception as exc:                    # sin red, GitHub no responde, formato nuevo…: vale la anterior
            self.last_error = f"{type(exc).__name__}: {exc}"
            LOG.info("[antitrampas] no se pudo actualizar la lista de %s: %s", LIST_NAME, self.last_error)
            self._save({**self._load(), "tried_at": now})
            return False
        self.last_error = ""
        self._save({**built, "fetched_at": now, "tried_at": now, "source": LIST_URL})
        LOG.info("[antitrampas] lista de %s actualizada: %d juegos", LIST_NAME, len(built["names"]))
        return True

    def _save(self, index: dict) -> None:
        with self._lock:
            self._index = index
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            LOG.info("[antitrampas] no se pudo guardar la lista: %s", exc)

    def start(self) -> None:
        """Refresco en segundo plano: al arrancar y después cada pocas horas se mira si toca."""
        if self._thread is not None:
            return
        self._stop.clear()

        def loop() -> None:
            from nexus_agent.core import lifecycle
            while not self._stop.is_set():
                try:
                    if not lifecycle.current().blocked():   # cerrándose: no se descarga nada
                        self.refresh()
                except Exception as exc:            # nunca tumba al agente
                    LOG.info("[antitrampas] error al actualizar la lista: %s", exc)
                self._stop.wait(RETRY_SECONDS)

        self._thread = threading.Thread(target=loop, name="nexus-anticheat-list", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

    def from_list(self, game) -> str | None:
        index = self._load()
        if str(getattr(game, "launcher", "")).lower() == "steam":
            hit = (index.get("steam") or {}).get(str(getattr(game, "app_id", "") or ""))
            if hit:
                return str(hit)
        key = norm(getattr(game, "name", ""))
        hit = (index.get("names") or {}).get(key) if len(key) >= MIN_NAME else None
        return str(hit) if hit else None

    # ---- servicios y controladores del sistema

    def _installed(self, service: str) -> bool:
        if self._registry is None:
            return False
        now = self._clock()
        cached = self._services.get(service)
        if cached is None or now - cached[0] >= SERVICES_TTL:      # se puede instalar con NEXUS en marcha
            try:
                found = bool(self._registry.exists(HKLM, f"{SERVICES_KEY}\\{service}"))
            except Exception:
                found = False
            cached = (now, found)
            self._services[service] = cached
        return cached[1]

    def from_system(self, game) -> str | None:
        launcher = str(getattr(game, "launcher", "")).lower()
        for services, name, launchers in KERNEL_ANTICHEATS:
            if launcher in launchers and any(self._installed(service) for service in services):
                return name
        return None

    def lookup(self, game) -> str | None:
        """El antitrampas de un juego según la lista o el sistema, o None si no se sabe de ninguno."""
        return self.from_list(game) or self.from_system(game)
