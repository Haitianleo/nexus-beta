"""Montaje del servicio: configuración, componentes y bucle principal."""

from __future__ import annotations

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .cooling import FanCurve
from .dispatcher import Dispatcher
from .fps import FpsMeter
from .protocol import PIPE_NAME
from .sensors import LhmSensors

REGISTRY_KEY = r"SOFTWARE\NEXUS\Service"
REGISTRY_ALLOWED_SIDS = "AllowedSids"


def install_dir() -> Path:
    """Carpeta del ejecutable empaquetado, o la del proyecto en desarrollo."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def default_tools_dir() -> Path:
    # Instalado: <Program Files>\NEXUS\service\nexus-service.exe y <...>\NEXUS\tools
    return install_dir().parent / "tools"


def read_allowed_sids() -> list[str]:
    """Usuarios autorizados. Se guardan en HKLM, que solo un administrador puede
    modificar: un programa sin privilegios no puede añadirse a la lista."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REGISTRY_KEY) as key:
            value, _ = winreg.QueryValueEx(key, REGISTRY_ALLOWED_SIDS)
    except OSError:
        return []
    return [str(sid) for sid in value if sid]


def make_logger(log_dir: Path | None) -> logging.Logger:
    logger = logging.getLogger("nexus_service")
    logger.setLevel(logging.INFO)
    if log_dir and not logger.handlers:
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(log_dir / "service.log", maxBytes=512_000, backupCount=3,
                                      encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    return logger


class ServiceRuntime:
    def __init__(self, allowed_sids, tools_dir: Path | None = None,
                 pipe_name: str = PIPE_NAME, log_dir: Path | None = None) -> None:
        from .server import PipeServer, current_user_sid

        self.logger = make_logger(log_dir)
        tools = Path(tools_dir) if tools_dir else default_tools_dir()
        sensors = LhmSensors(tools / "sensors")
        program_data = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "NEXUS"
        self.cooling = FanCurve(sensors, program_data / "cooling.json", log=self.logger.info)
        self.dispatcher = Dispatcher(
            allowed_sids,
            sensors=sensors,
            fps=FpsMeter(tools / "presentmon"),
            running_as=current_user_sid(),
            log=self.logger.warning,
            cooling=self.cooling,
        )
        self.server = PipeServer(self.dispatcher, allowed_sids, pipe_name,
                                 log=self.logger.warning)
        self._stop = threading.Event()
        self.logger.info("NEXUS Service preparado. Herramientas: %s. Usuarios autorizados: %d",
                         tools, len(set(allowed_sids)))

    def _watchdog(self) -> None:
        while not self._stop.wait(10):
            if self.dispatcher.stop_idle_capture():
                self.logger.info("Captura de FPS detenida por inactividad del agente")

    def serve_forever(self) -> None:
        threading.Thread(target=self._watchdog, daemon=True).start()
        self.cooling.start()
        try:
            self.server.serve_forever()
        finally:
            self.dispatcher.shutdown()
            self.logger.info("NEXUS Service detenido")

    def stop(self) -> None:
        self._stop.set()
        self.server.stop()


def default_log_dir() -> Path:
    return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "NEXUS" / "logs"
