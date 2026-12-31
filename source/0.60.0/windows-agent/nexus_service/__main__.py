"""Punto de entrada de NEXUS Service.

- Sin argumentos y empaquetado: lo ha lanzado el gestor de servicios de Windows.
- install / start / stop / remove ...: gestión del servicio (pywin32).
- console: lo ejecuta en primer plano con el usuario actual, para depurar.
"""

from __future__ import annotations

import sys

import servicemanager
import win32serviceutil

from nexus_service.runtime import ServiceRuntime, default_log_dir, read_allowed_sids

SERVICE_NAME = "NexusService"


class NexusWindowsService(win32serviceutil.ServiceFramework):
    _svc_name_ = SERVICE_NAME
    _svc_display_name_ = "NEXUS Service"
    _svc_description_ = (
        "Componente con privilegios de NEXUS AI Ecosystem: sensores de CPU y placa y "
        "captura de FPS. Solo atiende al agente de NEXUS por un canal local."
    )

    def __init__(self, args) -> None:
        super().__init__(args)
        self.runtime: ServiceRuntime | None = None

    def SvcStop(self) -> None:
        import win32service

        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        if self.runtime:
            self.runtime.stop()

    def SvcDoRun(self) -> None:
        servicemanager.LogInfoMsg("NEXUS Service iniciando")
        self.runtime = ServiceRuntime(read_allowed_sids(), log_dir=default_log_dir())
        self.runtime.serve_forever()


def run_console() -> int:
    from nexus_service.server import current_user_sid

    sids = read_allowed_sids() or [current_user_sid()]
    runtime = ServiceRuntime(sids, log_dir=None)
    print(f"NEXUS Service en consola. Usuarios autorizados: {sids}. Ctrl+C para salir.")
    try:
        runtime.serve_forever()
    except KeyboardInterrupt:
        runtime.stop()
    return 0


def main() -> int:
    if len(sys.argv) == 1 and getattr(sys, "frozen", False):
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(NexusWindowsService)
        servicemanager.StartServiceCtrlDispatcher()
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == "console":
        return run_console()
    win32serviceutil.HandleCommandLine(NexusWindowsService)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
