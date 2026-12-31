"""NEXUS Remote Access: jugar y controlar el PC desde fuera de casa.

NEXUS lleva dentro su propio nodo de Tailscale (tsnet, BSD-3): un proceso sin
ventana que une el PC a la red privada de la cuenta de Tailscale del usuario.
No se instala la aplicación de Tailscale ni ningún controlador, y no se abre
ningún puerto en el router.

Seguridad:
- Solo entran por la red privada los puertos del agente y de la transmisión; la
  interfaz de administración de Sunshine no.
- El nodo entrega las conexiones por la dirección LAN del propio PC, nunca por
  loopback: el agente sigue exigiendo el token del dispositivo emparejado.
- Encender, apagar e iniciar o cerrar sesión exigen permiso de administración
  (en la práctica, hacerlo desde el propio PC).
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException

from nexus_agent.core import phone
from nexus_agent.core.audit import AuditLog
from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleHealth, ModuleState, NexusModule

CREATE_NO_WINDOW = 0x08000000
EXE_NAME = "nexus-tailnet.exe"

STATE_TEXT = {
    "NoState": "Arrancando…",
    "Starting": "Conectando…",
    "NeedsLogin": "Falta iniciar sesión en Tailscale",
    "NeedsMachineAuth": "Falta aprobar este PC en la consola de Tailscale",
    "Running": "Conectado",
    "Stopped": "Detenido",
}


def find_tailnet(data_dir: Path) -> Path | None:
    """nexus-tailnet.exe incluido con NEXUS, o None si esta instalación no lo trae."""
    candidates = []
    override = os.environ.get("NEXUS_TAILNET_DIR")
    if override:
        candidates.append(Path(override))
    if getattr(sys, "frozen", False):  # instalado: <NEXUS>\agent\nexus-agent.exe
        candidates.append(Path(sys.executable).resolve().parent.parent / "tools" / "tailnet")
    candidates.append(Path(data_dir) / "tools" / "tailnet")
    for directory in candidates:
        exe = directory / EXE_NAME
        if exe.is_file():
            return exe
    return None


def node_name() -> str:
    """Nombre del PC en la red privada: nexus-<equipo>, solo letras, cifras y guiones."""
    host = re.sub(r"[^a-z0-9-]+", "-", socket.gethostname().lower()).strip("-")
    return ("nexus-" + host)[:60] if host else "nexus-pc"


class TailnetError(RuntimeError):
    pass


class TailnetHost:
    """El proceso del nodo: se arranca oculto y se le habla por su entrada estándar."""

    def __init__(self, exe: Path, work: Path, popen=subprocess.Popen) -> None:
        self.exe = Path(exe)
        self.work = Path(work)
        self._popen = popen
        self._process = None
        self._lock = threading.Lock()
        self._status: dict = {}
        self._status_at = 0.0
        self.target = ""

    def running(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None

    def start(self, target: str) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return
            self.work.mkdir(parents=True, exist_ok=True)
            self._status, self.target = {}, target
            try:
                self._process = self._popen(
                    [str(self.exe), "--dir", str(self.work / "node"),
                     "--hostname", node_name(), "--target", target],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW)
            except OSError as exc:
                self._process = None
                raise TailnetError(f"No se pudo iniciar el acceso remoto: {exc}") from exc
            threading.Thread(target=self._read, args=(self._process,), daemon=True).start()

    def _read(self, process) -> None:
        for line in process.stdout:
            try:
                status = json.loads(line)
            except ValueError:
                continue
            with self._lock:
                if self._process is process:
                    self._status, self._status_at = status, time.monotonic()

    def command(self, word: str) -> None:
        with self._lock:
            process = self._process
        if process is None or process.poll() is not None:
            raise TailnetError("El acceso remoto no está encendido")
        try:
            process.stdin.write((word + "\n").encode())
            process.stdin.flush()
        except OSError as exc:
            raise TailnetError(f"El acceso remoto no responde: {exc}") from exc

    def status(self) -> dict:
        with self._lock:
            return dict(self._status)

    def wait_for(self, predicate, seconds: float) -> dict:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            status = self.status()
            if predicate(status):
                return status
            if not self.running():
                break
            time.sleep(0.25)
        return self.status()

    def stop(self) -> None:
        with self._lock:
            process, self._process, self._status = self._process, None, {}
        if process is None or process.poll() is not None:
            return
        try:
            process.stdin.write(b"quit\n")
            process.stdin.flush()
            process.stdin.close()
            process.wait(6)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()


class RemoteAccessModule(NexusModule):
    id = "remote_access"
    name = "NEXUS Remote Access"
    stage = 11
    description = (
        "Acceso desde fuera de casa por una red privada de Tailscale integrada en NEXUS, "
        "sin instalar nada aparte y sin abrir puertos en el router."
    )

    def __init__(self, settings: Settings | None = None, host: TailnetHost | None = None,
                 lan_address=None) -> None:
        self._settings = settings
        self._host = host
        self._host_given = host is not None
        self._lan_address = lan_address

    @property
    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = Settings.from_env()
        return self._settings

    @property
    def work(self) -> Path:
        return self.settings.data_dir / "remote_access"

    @property
    def host(self) -> TailnetHost | None:
        if self._host is None and not self._host_given:
            exe = find_tailnet(self.settings.data_dir)
            if exe is not None:
                self._host = TailnetHost(exe, self.work)
        return self._host

    @property
    def audit(self) -> AuditLog:
        return AuditLog(self.settings.audit_log_path)

    def lan_address(self) -> str | None:
        if self._lan_address is not None:
            return self._lan_address()
        from nexus_agent.modules.security_core.network import local_addresses

        return next((a["address"] for a in local_addresses() if a["network"] == "lan"), None)

    # ---- preferencia: ¿arrancar el acceso remoto junto con el agente?
    def _prefs_path(self) -> Path:
        return self.work / "remote-access.json"

    def enabled(self) -> bool:
        try:
            return bool(json.loads(self._prefs_path().read_text(encoding="utf-8")).get("enabled"))
        except (OSError, ValueError):
            return False  # apagado mientras el usuario no lo encienda

    def _set_enabled(self, value: bool) -> None:
        self.work.mkdir(parents=True, exist_ok=True)
        self._prefs_path().write_text(json.dumps({"enabled": value}), encoding="utf-8")

    def _launch(self) -> None:
        target = self.lan_address()
        if target is None:
            raise TailnetError("El PC no tiene dirección de red local a la que entregar las conexiones")
        self.host.start(target)

    # ---- ciclo de vida
    def probe(self) -> ModuleHealth:
        host = self.host
        if host is None:
            return ModuleHealth(ModuleState.UNAVAILABLE, "Esta instalación no incluye el acceso remoto")
        if not host.running():
            return ModuleHealth(ModuleState.READY, "Acceso remoto apagado")
        return ModuleHealth(ModuleState.READY, STATE_TEXT.get(host.status().get("state", "NoState"), "Arrancando…"))

    def start(self) -> None:
        if phone.off():
            return                       # Beta: el acceso remoto llega en una versión próxima
        if self.host is not None and self.enabled():
            try:
                self._launch()
            except TailnetError:
                pass

    def stop(self) -> None:
        if self._host is not None:
            self._host.stop()

    def status(self) -> dict:
        host = self.host
        if host is None:
            return {"installed": False, "enabled": False, "running": False, "state": "Stopped",
                    "state_text": "Esta instalación no incluye el acceso remoto",
                    "needs_login": False, "addresses": [], "name": "", "tailnet": "",
                    "devices": [], "error": ""}
        running = host.running()
        raw = host.status() if running else {}
        state = raw.get("state", "NoState") if running else "Stopped"
        return {
            "installed": True,
            "enabled": self.enabled(),
            "running": running,
            "state": state,
            "state_text": STATE_TEXT.get(state, state) if running else "Apagado",
            "needs_login": state == "NeedsLogin",
            # dirección del PC en la red privada: el iPhone la guarda para encontrarlo fuera de casa
            "addresses": raw.get("ips", []),
            "name": raw.get("name", ""),
            "tailnet": raw.get("tailnet", ""),
            "devices": [
                {"name": p.get("name", ""), "online": bool(p.get("online")),
                 "direct": bool(p.get("direct")), "relay": p.get("relay", ""), "os": p.get("os", ""),
                 # direct / relay / idle (sin tráfico reciente no se sabe qué camino usará)
                 "route": p.get("route") or ("direct" if p.get("direct") else "idle")}
                for p in raw.get("peers", [])
            ],
            "error": raw.get("error", ""),
            "note": (
                "El PC tiene que estar encendido para entrar desde fuera: "
                "la red privada vive dentro de NEXUS y se apaga con él."
            ),
        }

    def router(self) -> APIRouter:
        r = APIRouter()

        def need_host() -> TailnetHost:
            if self.host is None:
                raise HTTPException(503, "Esta instalación no incluye el acceso remoto")
            return self.host

        @r.get("/status")
        def status() -> dict:
            return self.status()

        @r.post("/enable")
        def enable() -> dict:
            if phone.off():
                raise HTTPException(409, phone.OFF_TEXT)
            need_host()
            try:
                self._launch()
            except TailnetError as exc:
                raise HTTPException(503, str(exc))
            self._set_enabled(True)
            self.audit.record("remote_access", "enable")
            self.host.wait_for(lambda s: s.get("state") in ("NeedsLogin", "Running"), 20)
            return self.status()

        @r.post("/disable")
        def disable() -> dict:
            need_host().stop()
            self._set_enabled(False)
            self.audit.record("remote_access", "disable")
            return self.status()

        @r.post("/login")
        def login() -> dict:
            """Dirección web de Tailscale para iniciar sesión. Solo se entrega a
            quien administra el PC: quien la abra decide a qué cuenta se une."""
            host = need_host()
            try:
                if not host.status().get("auth_url"):
                    host.command("login")
            except TailnetError as exc:
                raise HTTPException(409, str(exc))
            found = host.wait_for(lambda s: bool(s.get("auth_url")) or s.get("state") == "Running", 20)
            self.audit.record("remote_access", "login.request")
            if found.get("state") == "Running":
                return {"already_connected": True, "url": ""}
            if not found.get("auth_url"):
                raise HTTPException(504, "Tailscale todavía no ha dado la dirección de inicio de sesión; prueba otra vez")
            return {"already_connected": False, "url": found["auth_url"]}

        @r.post("/logout")
        def logout() -> dict:
            try:
                need_host().command("logout")
            except TailnetError as exc:
                raise HTTPException(409, str(exc))
            self.audit.record("remote_access", "logout")
            self.host.wait_for(lambda s: s.get("state") == "NeedsLogin", 10)
            return self.status()

        return r


MODULE = RemoteAccessModule()
