"""Módulos del agente. Cada subpaquete es independiente y expone MODULE."""

from __future__ import annotations

from importlib import import_module

from nexus_agent.core.module import ModuleRegistry

# Orden = orden de aparición en la API.
MODULE_PACKAGES = (
    "pc_control",
    "smart_display",
    "smart_graphics",
    "game_center",
    "security_core",
    "game_streaming",
    "gamepad",
    "ai_brain",
    "remote_access",
    "game_config",
)


def build_registry() -> ModuleRegistry:
    registry = ModuleRegistry()
    for pkg in MODULE_PACKAGES:
        registry.register(import_module(f"{__name__}.{pkg}").MODULE)
    return registry
