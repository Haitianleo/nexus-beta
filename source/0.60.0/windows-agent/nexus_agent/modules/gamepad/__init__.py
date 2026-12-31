"""NEXUS Gamepad System"""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from nexus_agent.core.config import Settings
from nexus_agent.core.module import ModuleHealth, ModuleState, NexusModule

from .playstation import PlayStationBackend
from .xinput import XInputBackend, physical_xbox_controllers

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


class GamepadProfile(BaseModel):
    """Preferencias del mando para un juego. Las guarda el agente y las aplica
    el cliente (la app del iPhone al transmitir); el agente no remapea entradas."""

    left_deadzone: float = Field(0.10, ge=0, le=0.9)
    right_deadzone: float = Field(0.10, ge=0, le=0.9)
    trigger_threshold: float = Field(0.05, ge=0, le=0.9)
    invert_y: bool = False
    swap_ab: bool = False
    landscape: bool = True  # orientación horizontal del iPhone al jugar
    notes: str = Field("", max_length=300)


class ProfileStore:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)

    def _path(self, game_id: str) -> Path:
        if not _SAFE_ID.match(game_id):
            raise ValueError(f"Identificador de juego no válido: {game_id}")
        return self.directory / f"{game_id}.json"

    def get(self, game_id: str) -> GamepadProfile | None:
        path = self._path(game_id)
        if not path.is_file():
            return None
        return GamepadProfile(**json.loads(path.read_text(encoding="utf-8")))

    def save(self, game_id: str, profile: GamepadProfile) -> None:
        path = self._path(game_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(profile.model_dump(), indent=2, ensure_ascii=False),
                        encoding="utf-8")

    def delete(self, game_id: str) -> bool:
        path = self._path(game_id)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def list(self) -> dict[str, dict]:
        if not self.directory.is_dir():
            return {}
        return {p.stem: json.loads(p.read_text(encoding="utf-8"))
                for p in sorted(self.directory.glob("*.json"))}


def duplicate_warning(xinput_count: int, physical_count: int) -> str | None:
    """Más mandos XInput que mandos físicos = hay alguno virtual; un mismo mando
    puede estar llegando dos veces al juego."""
    if xinput_count > physical_count >= 1:
        return (
            f"Windows ve {xinput_count} mandos XInput pero solo {physical_count} mando(s) Xbox "
            "físico(s). Alguno es virtual (Steam Input, Sunshine u otro emulador) y el juego "
            "puede recibir cada pulsación dos veces. Desactiva Steam Input para ese juego o "
            "cierra el emulador."
        )
    return None


class GamepadModule(NexusModule):
    id = "gamepad"
    name = "NEXUS Gamepad System"
    stage = 7
    description = "Mandos Xbox (XInput) y PlayStation (HID): estado, batería y perfiles por juego."

    def __init__(self, backend=None, physical=physical_xbox_controllers,
                 store: ProfileStore | None = None, playstation=None) -> None:
        self._backend = backend
        self._physical = physical
        self._store = store
        self._playstation = playstation

    @property
    def playstation(self):
        if self._playstation is None:
            self._playstation = PlayStationBackend()
        return self._playstation

    @property
    def backend(self):
        if self._backend is None:
            self._backend = XInputBackend()
        return self._backend

    @property
    def store(self) -> ProfileStore:
        if self._store is None:
            self._store = ProfileStore(Settings.from_env().data_dir / "gamepad" / "profiles")
        return self._store

    def status(self) -> dict:
        xbox = self.backend.controllers()
        known = self._physical()
        # Batería en porcentaje: Windows la conoce para el mando Xbox por Bluetooth.
        # Solo se asigna cuando no hay duda de a qué mando corresponde.
        connected = [k for k in known if k.get("connected") and k.get("battery_percent") is not None]
        wireless = [c for c in xbox if c.get("wireless")]
        for controller in xbox:
            controller["family"] = "xbox"
            controller["battery_percent"] = None
            controller["charging"] = None
        if len(connected) == 1 and len(wireless) == 1:
            wireless[0]["battery_percent"] = connected[0]["battery_percent"]
            wireless[0]["model"] = connected[0].get("model")
        controllers = xbox + self.playstation.controllers()
        xbox_count, known_connected = len(xbox), [k for k in known if k.get("connected") is not False]
        return {
            "controllers": controllers,
            # Windows lista los mandos Bluetooth emparejados aunque estén apagados:
            # que un mando esté activo lo dice XInput (`controllers`), no esta lista.
            "known_xbox_controllers": known,
            "duplicate_input_warning": duplicate_warning(xbox_count, len(known_connected)),
            "note": (
                "Al transmitir con Moonlight, el mando se conecta al iPhone y el PC ve un "
                "mando virtual creado por Sunshine, no el mando físico."
            ),
        }

    def probe(self) -> ModuleHealth:
        try:
            xbox = len(self.backend.controllers())
        except OSError as exc:
            return ModuleHealth(ModuleState.UNAVAILABLE, str(exc))
        playstation = len(self.playstation.controllers())
        return ModuleHealth(
            ModuleState.READY,
            f"{xbox + playstation} mando(s) conectado(s) al PC ({xbox} Xbox, {playstation} PlayStation)")

    def router(self) -> APIRouter:
        r = APIRouter()

        def guarded(fn):
            try:
                return fn()
            except ValueError as exc:
                raise HTTPException(422, str(exc))

        @r.get("/controllers")
        def controllers() -> dict:
            return self.status()

        @r.get("/profiles")
        def profiles() -> dict:
            return self.store.list()

        @r.get("/profiles/{game_id}")
        def get_profile(game_id: str) -> dict:
            profile = guarded(lambda: self.store.get(game_id))
            # sin perfil guardado se devuelven los valores por defecto, marcados como tales
            return {"game_id": game_id, "saved": profile is not None,
                    "profile": (profile or GamepadProfile()).model_dump()}

        @r.put("/profiles/{game_id}")
        def put_profile(game_id: str, profile: GamepadProfile) -> dict:
            guarded(lambda: self.store.save(game_id, profile))
            return {"game_id": game_id, "saved": True, "profile": profile.model_dump()}

        @r.delete("/profiles/{game_id}")
        def delete_profile(game_id: str) -> dict:
            return {"game_id": game_id, "deleted": guarded(lambda: self.store.delete(game_id))}

        return r


MODULE = GamepadModule()
