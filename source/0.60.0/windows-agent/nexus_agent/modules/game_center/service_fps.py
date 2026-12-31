"""Medidor de FPS del agente: delega en NEXUS Service.

El servicio tiene los privilegios que exige la traza de fotogramas, así que el
usuario no necesita pertenecer a ningún grupo especial. Si el servicio no está
disponible se usa el medidor local, que solo funciona si el usuario tiene esos
permisos; en cualquier caso, sin medida real el resultado es None.
"""

from __future__ import annotations

from nexus_service.client import ServiceClient, ServiceError, ServiceUnavailable
from nexus_service.fps import FpsMeter


class ServiceFpsMeter:
    def __init__(self, client: ServiceClient | None = None, local: FpsMeter | None = None) -> None:
        self._client = client or ServiceClient()
        self._local = local
        self._keep: set[int] = set()
        self._remote_active = False
        self._remote_status: dict | None = None
        self.source = "service"

    def measure(self, pid: int) -> dict | None:
        try:
            reply = self._client.call("fps.measure", pids=[pid], keep=sorted(self._keep))
        except ServiceUnavailable:
            self.source = "local"
            self._remote_active = False
            return self._local.measure(pid) if self._local else None
        except ServiceError as exc:
            self.source = "service"
            self._remote_status = {"available": False, "executable": None, "reason": str(exc)}
            return None
        self.source = "service"
        self._remote_active = True
        self._remote_status = reply.get("status")
        return reply["results"].get(str(pid))

    def stop_all_except(self, pids: set[int]) -> None:
        self._keep = set(pids)
        if not pids and self._remote_active:
            try:
                self._client.call("fps.stop")
            except (ServiceUnavailable, ServiceError):
                pass
            self._remote_active = False
        if self._local:
            self._local.stop_all_except(pids)

    def status(self) -> dict:
        if self.source == "service":
            if self._remote_status is None:
                try:
                    self._remote_status = self._client.call("fps.status")
                except (ServiceUnavailable, ServiceError):
                    self.source = "local"
            if self.source == "service":
                return {**self._remote_status, "source": "service"}
        if self._local:
            return {**self._local.status(), "source": "local"}
        return {"available": False, "executable": None, "source": "none",
                "reason": "NEXUS Service no está en marcha y no hay medidor local."}

    def executable(self):
        """Compatibilidad con el medidor local: algo verdadero si se puede medir."""
        return self.status().get("executable")
