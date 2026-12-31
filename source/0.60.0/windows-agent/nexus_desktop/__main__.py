"""Arranque de NEXUS Desktop: ventana propia + icono en la bandeja.

  nexus-desktop.exe            abre la ventana
  nexus-desktop.exe --hidden   arranca solo en la bandeja
  nexus-desktop.exe --hidden --at-logon   lo que lanza la tarea de inicio de sesión: si la persona quitó
                                          «Iniciar NEXUS con Windows», sale sin abrir nada
  nexus-desktop.exe nexus-ai://update/now   lo que pide un botón de un aviso de Windows
                                            (si NEXUS ya está abierta, se lo pasa a esa ventana)

Cerrar la ventana (la X o «Cerrar ventana de NEXUS» en el icono) la oculta: el icono y el agente siguen.
«Salir completamente de NEXUS» cierra el agente de forma ordenada (espera a lo que esté escribiendo), comprueba
que su proceso terminó y entonces cierra la ventana y el icono. No restaura nada de los juegos. NEXUS Service
(servicio de Windows: sensores, FPS y la curva de ventiladores si está activa) sigue: es de Windows y no se para.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import webview
import win32api
import win32event
import winerror

from nexus_desktop import actions, edition, toasts, updates
from nexus_desktop.bridge import AgentBridge
from nexus_desktop.tray import Tray, ask_running_instance_to_show

MUTEX_NAME = "Local\\NexusDesktopSingleInstance"


def resource_dir() -> Path:
    """Carpeta de recursos, tanto empaquetado (PyInstaller) como en desarrollo."""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / "nexus_desktop" if base else Path(__file__).resolve().parent


def main() -> int:
    # El instalador interactivo guarda esta preferencia con la cuenta original, sin abrir la ventana.
    if sys.argv[1:] in (["--setup-autostart=on"], ["--setup-autostart=off"]):
        from nexus_agent.core.config import Settings
        from nexus_agent.core.lifecycle import Lifecycle
        Lifecycle(Settings.from_env().data_dir).set_autostart(sys.argv[1] == "--setup-autostart=on")
        return 0
    if sys.argv[1:] in (["--setup-usage=on"], ["--setup-usage=off"]):
        AgentBridge()._setup_consent(sys.argv[1] == "--setup-usage=on")
        return 0
    hidden = "--hidden" in sys.argv[1:]
    if "--at-logon" in sys.argv[1:]:
        from nexus_agent.core.config import Settings
        from nexus_agent.core.lifecycle import Lifecycle
        if not Lifecycle(Settings.from_env().data_dir).autostart():
            return 0                       # «Iniciar NEXUS con Windows» apagado: no se abre nada
    action = actions.from_argv(sys.argv[1:])
    mutex = win32event.CreateMutex(None, False, MUTEX_NAME)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        if action:
            actions.leave(action)
        ask_running_instance_to_show(action_pending=bool(action))  # ya hay una ventana de NEXUS
        return 0
    if action == "update/later":
        AgentBridge().update_later()      # NEXUS estaba cerrada: se apunta y no hace falta abrirla
        return 0

    resources = resource_dir()
    api = AgentBridge()
    window = webview.create_window(
        edition.app_name(),                # «NEXUS Dev» en la edición del desarrollador
        url=str(resources / "ui" / "index.html"),
        js_api=api,
        width=1320, height=860, min_size=(1040, 680),
        background_color="#05070F",
        hidden=hidden,
    )
    state = {"quitting": False}

    def show() -> None:
        window.show()
        window.restore()
        api.window_shown()             # para la pregunta de opinión: nunca justo al abrir la ventana

    def quit_app() -> None:
        state["quitting"] = True
        tray.stop()
        window.destroy()

    def hide_window() -> None:
        """«Cerrar ventana de NEXUS»: lo mismo que la X. El icono y el agente siguen."""
        window.hide()
        api.window_hidden()

    def exit_everything() -> None:
        """«Salir completamente de NEXUS»: cierre ordenado del agente; la ventana y el icono, solo al confirmarlo."""
        if state.get("exiting"):
            return
        state["exiting"] = True
        # Respuesta en el momento: la ventana se oculta y el icono dice que está cerrando. El icono se queda hasta
        # confirmar que el agente terminó (si algo falla, NEXUS sigue abierta y lo dice).
        try:
            window.hide()
        except Exception:
            pass
        threading.Thread(target=tray.notify, daemon=True,
                         args=(api.t("Cerrando NEXUS…"), api.t("Terminando lo que estaba haciendo."))).start()
        try:
            result = api.exit_everything(notify=tray.notify)
        except Exception as exc:          # nunca en silencio: NEXUS sigue abierta y lo dice
            result = {"ok": False, "error": str(exc)}
        if result.get("ok"):
            quit_app()
        else:
            state["exiting"] = False
            tray.notify(api.t("NEXUS no se ha cerrado"), result.get("error") or "")

    def on_closing():
        if state["quitting"]:
            return True
        window.hide()  # la X oculta en la bandeja; no cierra NEXUS
        api.window_hidden()
        return False

    def run_action(name: str | None) -> None:
        """Lo que pidió un botón (o un clic) de un aviso de Windows."""
        if not name:
            return
        if name == "update/later":
            api.update_later()
            return
        show()
        call = {"update/now": "NexusAction('update-now')", "dashboard": "NexusAction('dashboard')",
                "open": ""}.get(name)
        if call is None and name.startswith("game/"):
            call = "NexusAction('game', " + json.dumps(name.split("/", 1)[1]) + ")"
        if call:
            try:
                window.evaluate_js("window.NexusAction && " + call)
            except Exception:       # la ventana aún carga: la interfaz no lo verá, pero queda abierta
                pass

    tray = Tray(str(resources / "nexus.ico"), "NEXUS Dev" if edition.is_dev() else "NEXUS AI Ecosystem",
                show, lambda: threading.Thread(target=exit_everything, name="nexus-exit", daemon=True).start(),
                translate=api.t, on_action=lambda: run_action(actions.take()), on_close=hide_window,
                autostart=api.autostart, set_autostart=api.set_autostart)

    api._notifier = tray.notify      # para el botón «Probar aviso»

    def installer_started() -> None:
        """«Actualizar ahora»: el instalador ya arrancó; NEXUS se cierra para que pueda reemplazarla
        (el instalador la vuelve a abrir al terminar)."""
        threading.Timer(1.5, quit_app).start()

    api.on_installer_started = installer_started

    def watch() -> None:
        """Avisos de Windows (también con la ventana cerrada, en la bandeja) y contador de uso.
        Ver alerts.py: versión nueva, AUTO AI con mejora medida, juego nuevo y temperatura al jugar."""
        from nexus_desktop.alerts import Alerts

        logo = str(resources / "logo.png")
        toast = ((lambda title, text, buttons, launch: toasts.show(title, text, buttons, launch, logo))
                 if toasts.available() else None)
        alerts = Alerts(api, toast=toast, balloon=tray.notify)
        agent = AgentBridge()                  # sus propias conexiones, para no esperar a la ventana
        next_ping = next_games = 0.0
        while not state["quitting"]:
            now = time.time()
            agent.lang = api.lang
            try:
                if now >= next_ping:
                    next_ping = now + updates.PING_EVERY
                    api.usage_ping()
                alerts.update_step()
                events = agent.request("GET", "/game_config/events")
                if events.get("ok") and isinstance(events.get("data"), list):
                    alerts.events_step(events["data"])
                games = agent.request("GET", "/game_center/games")
                listed = games.get("data") if games.get("ok") and isinstance(games.get("data"), list) else None
                playing = bool(listed) and any(isinstance(g, dict) and g.get("running") for g in listed)
                if listed is not None and now >= next_games:
                    next_games = now + 300
                    alerts.games_step(listed)
                # Pregunta de opinión: ¿ha terminado la primera partida medida con esta versión?
                api.version_poll_step(listed, lambda: (agent.request("GET", "/game_center/active").get("data") or {}))
                status = agent.request("GET", "/pc_control/status") if playing else {}
                alerts.thermal_step(status.get("data") if status.get("ok") else None, playing)
            except Exception:      # un fallo al mirar no apaga los avisos: se vuelve a intentar
                pass
            time.sleep(20)

    if not hidden:
        api.window_shown()
        # Abierta a mano: si el agente no está en marcha (p. ej. tras «Salir completamente»), se inicia sin duplicarlo.
        threading.Thread(target=api.start_service, name="nexus-start-agent", daemon=True).start()
    threading.Thread(target=watch, name="nexus-alerts", daemon=True).start()
    if action:                     # NEXUS se abrió desde un botón de un aviso
        window.events.loaded += lambda: threading.Timer(2.0, run_action, args=(action,)).start()
    window.events.closing += on_closing
    webview.start(lambda: threading.Thread(target=tray.run, daemon=True).start(),
                  gui="edgechromium")
    del mutex
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
