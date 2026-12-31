"""Qué avisos de Windows da NEXUS y cuándo (funciona con la ventana cerrada, en la bandeja).

Cuatro tipos, cada uno se puede apagar en «Conexión y seguridad» → «Avisos de Windows»:
- update: hay una versión nueva («Actualizar ahora» / «Más tarde»); una vez por versión.
- auto_ai: «AUTO AI optimizó [juego]: +X FPS de media», solo con una subida medida de verdad.
- new_game: «NEXUS detectó [juego]. ¿Optimizarlo?» al instalar un juego nuevo.
- temperature: temperatura peligrosa mientras se juega (ver thermal.py).

Nunca dos avisos seguidos del mismo tipo: entre uno y el siguiente del mismo tipo pasa como mínimo
GAP segundos, y lo que llega a la vez se junta en un solo aviso.
"""

from __future__ import annotations

import time

from nexus_desktop.notices import new_events
from nexus_desktop.thermal import ThermalWatch

TYPES = ("update", "auto_ai", "new_game", "temperature")
GAP = {"update": 0, "auto_ai": 10 * 60, "new_game": 10 * 60, "temperature": 15 * 60}
DISMISS = "dismiss"            # botón que solo cierra el aviso


class Alerts:
    def __init__(self, bridge, toast=None, balloon=None, clock=time.time) -> None:
        self.bridge = bridge
        self.toast = toast          # (title, text, buttons, launch) -> bool; None = sin avisos de Windows nuevos
        self.balloon = balloon      # (title, text) -> bool: el aviso clásico del icono de la bandeja
        self.clock = clock
        self.last: dict[str, float] = {}
        self.seen_event: str | None = None
        self.thermal = ThermalWatch()

    # ---- preferencias

    def enabled(self, kind: str) -> bool:
        return (self.bridge._prefs().get("notify") or {}).get(kind, True) is not False

    def send(self, kind: str, title: str, text: str, buttons=(), launch: str = "nexus-ai://open") -> bool:
        if kind not in TYPES or not self.enabled(kind):
            return False
        now = self.clock()
        if now - self.last.get(kind, float("-inf")) < GAP[kind]:
            return False                                   # el anterior de este tipo es demasiado reciente
        shown = bool(self.toast and self.toast(title, text, list(buttons), launch))
        if not shown and self.balloon:
            shown = bool(self.balloon(title, text))        # sin botones, pero el aviso llega
        if shown:
            self.last[kind] = now
        return shown

    def _fps(self, value: float) -> str:
        text = f"{value:+.1f}".replace(".0", "") if abs(value - round(value)) < 0.05 else f"{value:+.1f}"
        return text if str(self.bridge.lang).startswith("en") else text.replace(".", ",")

    # ---- 1) versión nueva

    def update_step(self) -> bool:
        info = self.bridge.update_info()
        latest = info.get("latest")
        if not info.get("available") or not latest or self.bridge._prefs().get("notified") == latest:
            return False
        t = self.bridge.t
        buttons = ([(t("Actualizar ahora"), "nexus-ai://update/now"), (t("Más tarde"), "nexus-ai://update/later")]
                   if info.get("can_install") else [(t("Ver novedades"), "nexus-ai://update/now")])
        if not self.send("update", "NEXUS", t("NEXUS {} ya está aquí. Tienes la {}.", latest, info.get("current")),
                         buttons, "nexus-ai://update/now"):
            return False
        return self.bridge.take_update_notice(latest)

    # ---- 2) AUTO AI: solo lo medido de verdad

    def events_step(self, events) -> bool:
        fresh, self.seen_event = new_events(events, self.seen_event)
        gains = [e for e in fresh if isinstance(e.get("fps_gain"), (int, float)) and e["fps_gain"] > 0]
        if not gains:
            return False
        t = self.bridge.t
        if len(gains) == 1:
            e = gains[0]
            text = t("AUTO AI optimizó {}: {} FPS de media.", e.get("game"), self._fps(e["fps_gain"]))
        else:
            text = t("AUTO AI optimizó {} juegos: {}.", len(gains),
                     ", ".join(f"{e.get('game')} {self._fps(e['fps_gain'])} FPS" for e in gains))
        return self.send("auto_ai", "NEXUS", text, launch=f"nexus-ai://game/{gains[-1].get('game_id')}")

    # ---- 3) juegos nuevos

    def games_step(self, games) -> bool:
        if not isinstance(games, list):
            return False
        ids = {g["id"]: g.get("name") or g["id"] for g in games if isinstance(g, dict) and isinstance(g.get("id"), str)}
        with self.bridge._prefs_lock:
            prefs = self.bridge._prefs()
            known = prefs.get("known_games")
            prefs["known_games"] = sorted(set(known or []) | set(ids))
            self.bridge._save_prefs(prefs)
        if known is None:
            return False                       # primera vez: lo que ya había no es «nuevo»
        new = [gid for gid in ids if gid not in set(known)]
        if not new:
            return False
        t = self.bridge.t
        if len(new) == 1:
            text = t("NEXUS detectó {}. ¿Optimizarlo?", ids[new[0]])
        else:
            text = t("NEXUS detectó {} juegos nuevos: {}. ¿Optimizarlos?", len(new), ", ".join(ids[g] for g in new))
        return self.send("new_game", "NEXUS", text, [(t("Optimizar"), f"nexus-ai://game/{new[0]}"), (t("Ahora no"), DISMISS)],
                         f"nexus-ai://game/{new[0]}")

    # ---- 4) temperatura peligrosa mientras se juega

    def thermal_step(self, status, playing: bool) -> bool:
        sent = False
        t = self.bridge.t
        for w in self.thermal.step(status, playing, self.clock()):
            if w["part"] == "cpu":
                text = t("El procesador está a {} °C, por encima de su máximo ({} °C), desde hace más de un minuto. "
                         "Revisa la refrigeración.", w["temp"], w["limit"])
            elif w["reason"] == "slowdown":
                text = t("La tarjeta gráfica está frenando por calor ({} °C) desde hace más de un minuto. "
                         "Revisa la ventilación.", w["temp"])
            else:
                text = t("La tarjeta gráfica está a {} °C, donde empieza a frenar por calor ({} °C), desde hace más "
                         "de un minuto. Revisa la ventilación.", w["temp"], w["limit"])
            sent = self.send("temperature", t("Temperatura alta"), text, launch="nexus-ai://dashboard") or sent
        return sent
