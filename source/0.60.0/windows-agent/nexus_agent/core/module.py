"""Contrato común de todos los módulos del agente.

Cada módulo (PC Control, Smart Display, ...) hereda de NexusModule. El agente
solo conoce este contrato, de modo que los módulos son independientes entre sí.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import APIRouter


class ModuleState(str, Enum):
    PLANNED = "planned"  # todavía sin implementar: no expone datos
    READY = "ready"  # implementado y operativo en este equipo
    UNAVAILABLE = "unavailable"  # implementado, pero falta hardware/software
    ERROR = "error"  # la comprobación falló


@dataclass(frozen=True)
class ModuleHealth:
    state: ModuleState
    detail: str = ""


class NexusModule:
    id: str
    name: str
    stage: int  # etapa del plan de desarrollo en la que se implementa
    description: str = ""

    def probe(self) -> ModuleHealth:
        """Comprueba el estado real del módulo. Nunca debe devolver datos simulados."""
        return ModuleHealth(ModuleState.PLANNED, f"Se implementa en la ETAPA {self.stage}")

    def router(self) -> "APIRouter | None":
        """Endpoints del módulo, montados bajo /api/v1/<id>. None si no expone API."""
        return None

    def start(self) -> None:
        """Se llama al arrancar el servidor (tareas en segundo plano)."""

    def stop(self) -> None:
        """Se llama al detener el servidor."""


class ModuleRegistry:
    def __init__(self) -> None:
        self._modules: dict[str, NexusModule] = {}

    def register(self, module: NexusModule) -> None:
        if module.id in self._modules:
            raise ValueError(f"Módulo duplicado: {module.id}")
        self._modules[module.id] = module

    def get(self, module_id: str) -> NexusModule:
        return self._modules[module_id]

    def __iter__(self):
        return iter(self._modules.values())

    def __len__(self) -> int:
        return len(self._modules)

    def snapshot(self) -> list[dict]:
        """Estado de todos los módulos. Un fallo en uno no afecta al resto."""
        result = []
        for m in self:
            try:
                health = m.probe()
            except Exception as exc:  # aislamiento entre módulos
                health = ModuleHealth(ModuleState.ERROR, f"{type(exc).__name__}: {exc}")
            result.append(
                {
                    "id": m.id,
                    "name": m.name,
                    "stage": m.stage,
                    "description": m.description,
                    "state": health.state.value,
                    "detail": health.detail,
                }
            )
        return result
