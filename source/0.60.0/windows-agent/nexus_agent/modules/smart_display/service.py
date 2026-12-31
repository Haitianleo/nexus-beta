"""Lógica de SMART DISPLAY: detección, comprobación previa, aplicar y restaurar.

Garantías al cambiar la pantalla:
1. Solo se aplican modos que Windows enumera y que el controlador valida (CDS_TEST).
2. El estado original se guarda en disco antes del primer cambio.
3. Si el cambio no se confirma (keep) en `revert_seconds`, se deshace solo,
   igual que el diálogo "¿Conservar estos cambios?" de Windows.
4. El cambio de modo es dinámico: un reinicio también lo deshace.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from nexus_agent.core.audit import AuditLog

from .backend import Display, DisplayError, Mode, windows_vrr_setting
from .profiles import Profile, best_at, build_profiles, native


class DisplayNotFound(DisplayError):
    pass


class DisplayService:
    def __init__(
        self,
        backend,
        state_path: Path,
        audit: AuditLog,
        gaming_display_hint: str = "TCL",
        revert_seconds: float = 15,
        timer_factory=threading.Timer,
        vrr_reader=windows_vrr_setting,
    ) -> None:
        self.backend = backend
        self.state_path = Path(state_path)
        self.audit = audit
        self.hint = gaming_display_hint
        self.revert_seconds = revert_seconds
        self._timer_factory = timer_factory
        self._vrr_reader = vrr_reader
        self._timer = None
        self._lock = threading.RLock()

    # ---------------------------------------------------------- detección

    def displays(self) -> list[Display]:
        return self.backend.list_displays()

    def gaming_display(self) -> Display | None:
        """La TV de juego: pantalla activa cuyo nombre o fabricante EDID contiene el indicio."""
        for d in self.displays():
            if self._matches(d.name, d.manufacturer):
                return d
        return None

    def _matches(self, name: str | None, manufacturer: str | None) -> bool:
        hint = self.hint.lower()
        return any(text and hint in text.lower() for text in (name, manufacturer))

    def inactive_gaming_display(self) -> dict | None:
        """La TV, si está conectada pero Windows no la usa como pantalla."""
        for m in self.backend.list_inactive_monitors():
            if self._matches(m["name"], m["manufacturer"]):
                return m
        return None

    def resolve(self, device: str | None = None) -> Display:
        if device:
            for d in self.displays():
                if d.device == device:
                    return d
            raise DisplayNotFound(f"No hay ninguna pantalla activa llamada {device}")
        tv = self.gaming_display()
        if tv is None:
            off = self.inactive_gaming_display()
            if off:
                raise DisplayNotFound(
                    f"La TV ({off['manufacturer']} {off['name']}, {off['connection']}) está "
                    "conectada, pero Windows no la usa como pantalla. Pulsa Win+P y elige "
                    "'Extender' o 'Solo segunda pantalla'."
                )
            names = ", ".join(d.name or d.device for d in self.displays()) or "ninguna"
            raise DisplayNotFound(
                f"No se detecta ninguna pantalla activa cuyo nombre o fabricante contenga '{self.hint}'. "
                f"Pantallas activas: {names}. Enciende la TV y actívala en Windows, o "
                "indica 'device' explícitamente."
            )
        return tv

    def overview(self) -> dict:
        tv = self.gaming_display()
        return {
            "displays": [d.to_dict() for d in self.displays()],
            "gaming_display": {
                "hint": self.hint,
                "detected": tv is not None,
                "device": tv.device if tv else None,
                "name": tv.name if tv else None,
                "manufacturer": tv.manufacturer if tv else None,
                "connected_but_inactive": tv is None and self.inactive_gaming_display() is not None,
            },
            "inactive_monitors": self.backend.list_inactive_monitors(),
            "vrr": {
                "windows_setting_enabled": self._vrr_reader(),
                "display_supports_vrr": None,
                "note": (
                    "Windows no expone por API documentada si la pantalla tiene VRR/G-SYNC "
                    "activo; ese estado lo gestiona el controlador NVIDIA."
                ),
            },
            "pending_confirmation": self._timer is not None,
            "saved_state": self.saved_state(),
        }

    def modes(self, device: str | None = None) -> dict:
        d = self.resolve(device)
        modes = self.backend.list_modes(d.device)
        return {
            "device": d.device,
            "name": d.name,
            "current": d.to_dict()["current"],
            "modes": [
                {"width": m.width, "height": m.height, "refresh_hz": m.refresh_hz}
                for m in modes
            ],
        }

    def profiles(self, device: str | None = None) -> list[Profile]:
        d = self.resolve(device)
        return build_profiles(self.backend.list_modes(d.device), d.hdr.supported)

    def check(self, device: str | None = None) -> dict:
        """Comprobación previa al juego: ¿se está aprovechando la pantalla?"""
        d = self.resolve(device)
        modes = self.backend.list_modes(d.device)
        warnings, info = [], []
        best_here = best_at(modes, (d.current.width, d.current.height))
        if best_here and best_here.refresh_hz > d.current.refresh_hz:
            warnings.append(
                f"La pantalla está a {d.current.refresh_hz} Hz, pero admite "
                f"{best_here.refresh_hz} Hz a esta resolución."
            )
        top = native(modes)
        if top and (top.width, top.height) != (d.current.width, d.current.height):
            warnings.append(
                f"Resolución actual {d.current.width}x{d.current.height}; "
                f"la nativa es {top.width}x{top.height}."
            )
        if d.hdr.supported and not d.hdr.enabled:
            info.append("La pantalla admite HDR y está desactivado en Windows.")
        if d.hdr.supported is False:
            info.append("Windows indica que esta pantalla no admite HDR.")
        return {
            "device": d.device,
            "name": d.name,
            "current": d.to_dict()["current"],
            "ok": not warnings,
            "warnings": warnings,
            "info": info,
            "recommended_mode": top.label() if top else None,
        }

    # ---------------------------------------------------------- estado guardado

    def saved_state(self) -> dict | None:
        if not self.state_path.is_file():
            return None
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _save_state(self, d: Display) -> None:
        if self.state_path.is_file():
            return  # ya hay un original guardado: no se pisa con un estado intermedio
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "device": d.device,
            "name": d.name,
            "mode": {"width": d.current.width, "height": d.current.height,
                     "refresh_hz": d.current.refresh_hz},
            "hdr_enabled": d.hdr.enabled,
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        self.state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    # ---------------------------------------------------------- aplicar / restaurar

    def apply_profile(self, profile_id: str, device: str | None = None) -> dict:
        for p in self.profiles(device):
            if p.id == profile_id:
                if not p.available:
                    raise DisplayError(f"Perfil '{p.name}' no disponible: {p.reason}")
                result = self.apply_mode(p.mode, p.hdr, device, label=p.name)
                result["tv_tips"] = p.tv_tips
                return result
        raise DisplayNotFound(f"Perfil desconocido: {profile_id}")

    def apply_mode(
        self, mode: Mode, hdr: bool | None = None, device: str | None = None,
        label: str = "modo manual",
    ) -> dict:
        with self._lock:
            d = self.resolve(device)
            if mode not in self.backend.list_modes(d.device):
                raise DisplayError(f"{mode.label()} no está entre los modos de {d.name or d.device}")
            ok, why = self.backend.test_mode(d.device, mode)
            if not ok:
                raise DisplayError(f"El controlador no acepta {mode.label()}: {why}")
            if hdr and not d.hdr.supported:
                raise DisplayError("Se pidió HDR, pero la pantalla no lo admite")

            change_mode = mode != d.current
            change_hdr = hdr is not None and hdr != d.hdr.enabled
            if not change_mode and not change_hdr:
                return {"changed": False, "detail": "La pantalla ya está en ese estado",
                        "mode": mode.label(), "hdr": d.hdr.enabled}

            self._cancel_timer()
            self._save_state(d)
            try:
                if change_mode:
                    self.backend.set_mode(d.device, mode)
                if change_hdr:
                    self.backend.set_hdr(d.device, hdr)
            except DisplayError as exc:
                self.audit.record("smart_display", "apply", outcome="error",
                                  profile=label, error=str(exc))
                self.restore(reason="error_al_aplicar")
                raise

            self._timer = self._timer_factory(
                self.revert_seconds, lambda: self.restore(reason="sin_confirmar")
            )
            self._timer.daemon = True
            self._timer.start()
            self.audit.record(
                "smart_display", "apply", profile=label, device=d.device,
                previous=d.current.label(), applied=mode.label(), hdr=hdr,
            )
            return {
                "changed": True,
                "profile": label,
                "previous": d.current.label(),
                "mode": mode.label(),
                "hdr": hdr if change_hdr else d.hdr.enabled,
                "confirm_within_seconds": self.revert_seconds,
                "detail": "Llama a /keep para conservar el cambio; si no, se deshace solo.",
            }

    def keep(self) -> dict:
        with self._lock:
            if self._timer is None:
                return {"kept": False, "detail": "No hay ningún cambio pendiente de confirmar"}
            self._cancel_timer()
            self.audit.record("smart_display", "keep")
            return {"kept": True, "detail": "Cambio conservado. /restore vuelve al estado original."}

    def restore(self, reason: str = "manual") -> dict:
        with self._lock:
            self._cancel_timer()
            state = self.saved_state()
            if state is None:
                return {"restored": False, "detail": "No hay estado guardado que restaurar"}
            mode = Mode(**state["mode"])
            device = state["device"]
            current = next((d for d in self.displays() if d.device == device), None)
            if current is None:
                raise DisplayNotFound(
                    f"La pantalla guardada ({state.get('name') or device}) no está activa; "
                    "el estado se conserva para restaurarlo cuando vuelva."
                )
            if current.current != mode:
                self.backend.set_mode(device, mode)
            if state["hdr_enabled"] is not None and current.hdr.enabled != state["hdr_enabled"]:
                self.backend.set_hdr(device, state["hdr_enabled"])
            self.state_path.unlink()
            self.audit.record("smart_display", "restore", reason=reason,
                              device=device, mode=mode.label())
            return {"restored": True, "reason": reason, "mode": mode.label(),
                    "hdr": state["hdr_enabled"]}
