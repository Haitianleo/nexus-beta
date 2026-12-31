"""Sunshine gestionado por NEXUS: sin ventana, sin icono y sin configuración manual.

Sunshine es un programa aparte (GPL-3.0) que NEXUS arranca y controla; no se
enlaza ni se modifica. NEXUS le da su propia carpeta de datos, le fija la
configuración y habla con su API local, que queda cerrada a este PC.

Comprobado con Sunshine 2026.914.233613 en este equipo: arranque oculto como
usuario normal, codificador NVENC, API local con contraseña y solicitudes de
emparejamiento.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import secrets
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000
WEB_PORT = 47990  # API y panel de Sunshine: solo se usa desde este PC
# Puertos que usa Moonlight para conectar (los abre el instalador de NEXUS en el
# firewall, solo para la red local y Tailscale).
STREAM_TCP_PORTS = (47984, 47989, 48010)
STREAM_UDP_PORTS = (47998, 47999, 48000)
FIREWALL_RULE = "NEXUS Streaming"
API_USER = "nexus"


def find_sunshine(data_dir: Path) -> Path | None:
    """sunshine.exe incluido con NEXUS, o None si esta instalación no lo trae."""
    candidates = []
    override = os.environ.get("NEXUS_SUNSHINE_DIR")
    if override:
        candidates.append(Path(override))
    if getattr(sys, "frozen", False):  # instalado: <NEXUS>\agent\nexus-agent.exe
        candidates.append(Path(sys.executable).resolve().parent.parent / "tools" / "sunshine")
    candidates.append(Path(data_dir) / "tools" / "sunshine")
    for directory in candidates:
        exe = directory / "sunshine.exe"
        if exe.is_file():
            return exe
    return None


def build_config(work: Path, name: str = "NEXUS") -> str:
    """Configuración que NEXUS impone a Sunshine en cada arranque."""
    def path(file: str) -> str:
        return (work / file).as_posix()

    lines = [
        f"sunshine_name = {name}",
        "system_tray = disabled",          # sin icono propio: el de NEXUS es el único
        "upnp = disabled",                 # nunca abrir puertos en el router
        "origin_web_ui_allowed = pc",      # el panel de Sunshine solo responde a este PC
        "address_family = ipv4",
        "notify_pre_releases = disabled",
        f"file_apps = {path('apps.json')}",
        f"credentials_file = {path('credentials.json')}",
        f"file_state = {path('state.json')}",
        f"log_path = {path('sunshine.log')}",
        f"pkey = {path('key.pem')}",
        f"cert = {path('cert.pem')}",
    ]
    return "\n".join(lines) + "\n"


DEFAULT_APPS = {"env": {}, "apps": [{"name": "Escritorio", "image-path": "desktop.png"}]}


class SunshineError(RuntimeError):
    pass


class SunshineApi:
    """Cliente de la API local de Sunshine (HTTPS en 127.0.0.1, con contraseña)."""

    def __init__(self, password: str, cert_file: Path, port: int = WEB_PORT) -> None:
        self._auth = "Basic " + base64.b64encode(f"{API_USER}:{password}".encode()).decode()
        self._cert_file = cert_file
        self._port = port

    def _context(self) -> ssl.SSLContext:
        # El certificado es el que Sunshine generó en la carpeta de NEXUS: solo se
        # acepta ese. El nombre no se comprueba porque no lleva "127.0.0.1".
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context

    def _pinned(self, connection: http.client.HTTPSConnection) -> bool:
        try:
            expected = ssl.PEM_cert_to_DER_cert(self._cert_file.read_text(encoding="ascii"))
        except (OSError, ValueError):
            return False
        return connection.sock.getpeercert(binary_form=True) == expected

    def request(self, method: str, path: str, body: dict | None = None, timeout: float = 4.0):
        connection = http.client.HTTPSConnection("127.0.0.1", self._port, timeout=timeout,
                                                 context=self._context())
        try:
            connection.connect()
            if not self._pinned(connection):
                raise SunshineError("El certificado no es el de Sunshine de NEXUS")
            headers = {"Authorization": self._auth}
            data = None
            if body is not None:
                data = json.dumps(body).encode()
                headers["Content-Type"] = "application/json"
            connection.request(method, path, body=data, headers=headers)
            response = connection.getresponse()
            raw = response.read()
        except (OSError, http.client.HTTPException) as exc:
            raise SunshineError(f"Sunshine no responde: {exc}") from exc
        finally:
            connection.close()
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {}
        if response.status >= 400:
            detail = payload.get("error") if isinstance(payload, dict) else None
            raise SunshineError(detail or f"Sunshine respondió con el error {response.status}")
        return payload


class SunshineHost:
    """Arranca y detiene Sunshine como proceso oculto, hijo del agente."""

    def __init__(self, exe: Path, work: Path, popen=subprocess.Popen, run=subprocess.run,
                 api_factory=SunshineApi) -> None:
        self.exe = Path(exe)
        self.work = Path(work)
        self._popen = popen
        self._run = run
        self._api_factory = api_factory
        self._process = None
        self._job = None
        self._api: SunshineApi | None = None
        self._lock = threading.RLock()
        self.last_error = ""

    # ---- proceso
    def running(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None

    def exited_unexpectedly(self) -> bool:
        """Se arrancó y ya no está, sin que NEXUS lo detuviera."""
        with self._lock:
            return self._process is not None and self._process.poll() is not None

    @property
    def pid(self) -> int | None:
        return self._process.pid if self.running() else None

    def _stop_strays(self) -> None:
        """Cierra un Sunshine de NEXUS que quedara de un agente anterior: sin esto
        ocuparía los puertos con una contraseña que este agente ya no conoce."""
        try:
            import psutil
        except ImportError:
            return
        target = str(self.exe).lower()
        for process in psutil.process_iter(["exe"]):
            try:
                if (process.info["exe"] or "").lower() == target:
                    process.terminate()
                    process.wait(5)
            except (psutil.Error, OSError):
                continue

    def _bind_lifetime(self, process) -> None:
        """Si el agente muere, Windows cierra Sunshine con él (objeto de trabajo)."""
        try:
            import win32api
            import win32con
            import win32job

            job = win32job.CreateJobObject(None, "")
            info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
            handle = win32api.OpenProcess(
                win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, process.pid)
            win32job.AssignProcessToJobObject(job, handle)
            win32api.CloseHandle(handle)
            self._job = job  # se conserva: al cerrarse el identificador, cae Sunshine
        except Exception:  # sin pywin32 o en pruebas: stop() lo cierra igualmente
            self._job = None

    def start(self) -> None:
        with self._lock:
            if self.running():
                return
            self.last_error = ""
            self.work.mkdir(parents=True, exist_ok=True)
            self._stop_strays()
            conf = self.work / "sunshine.conf"
            conf.write_text(build_config(self.work), encoding="utf-8")
            apps = self.work / "apps.json"
            if not apps.is_file():
                apps.write_text(json.dumps(DEFAULT_APPS, indent=2, ensure_ascii=False), encoding="utf-8")
            # Contraseña nueva en cada arranque y solo en memoria: nadie más que
            # este agente puede usar la API de Sunshine.
            password = secrets.token_urlsafe(24)
            try:
                result = self._run([str(self.exe), str(conf), "--creds", API_USER, password],
                                   capture_output=True, timeout=40, cwd=str(self.exe.parent),
                                   creationflags=CREATE_NO_WINDOW)
                # Sunshine devuelve 0 aunque falle: lo que cuenta es que haya escrito
                # el archivo (comprobado: sin su carpeta "config" no escribe nada).
                if result.returncode != 0 or not (self.work / "credentials.json").is_file():
                    raise SunshineError("Sunshine no pudo guardar su configuración inicial")
                self._process = self._popen(
                    [str(self.exe), str(conf)], cwd=str(self.exe.parent),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
            except (OSError, subprocess.SubprocessError, SunshineError) as exc:
                self._process = None
                self.last_error = str(exc)
                raise SunshineError(f"No se pudo iniciar Sunshine: {exc}") from exc
            self._bind_lifetime(self._process)
            self._api = self._api_factory(password, self.work / "cert.pem")

    def stop(self) -> None:
        with self._lock:
            process, self._process, self._api = self._process, None, None
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(8)
                except subprocess.TimeoutExpired:
                    process.kill()
            if self._job is not None:
                try:
                    self._job.Close()
                except Exception:
                    pass
                self._job = None

    def wait_ready(self, seconds: float = 25.0) -> bool:
        """Espera a que la API de Sunshine responda (tarda unos segundos en probar
        los codificadores de la tarjeta gráfica)."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if not self.running():
                return False
            try:
                self.api().request("GET", "/api/config", timeout=2)
                return True
            except SunshineError:
                time.sleep(0.5)
        return False

    def api(self) -> SunshineApi:
        if not self.running() or self._api is None:
            raise SunshineError("La transmisión no está activa")
        return self._api


def firewall_rule_present(run=subprocess.run) -> bool | None:
    """True/False según exista la regla de NEXUS; None si no se pudo consultar."""
    try:
        result = run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={FIREWALL_RULE}"],
                     capture_output=True, timeout=10, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.returncode == 0
