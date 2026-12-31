"""Puente entre la interfaz (JavaScript) y el agente de NEXUS.

La interfaz no hace peticiones de red por su cuenta: llama a estos métodos y es
este proceso el que habla con el agente por la dirección local, verificando su
certificado. Solo se admiten rutas de la API del agente.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import queue
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from nexus_agent import __version__, i18n
from nexus_agent.core.config import Settings
from nexus_agent.core import local as local_guard
from nexus_desktop import edition, updates

API_PREFIX = "/api/v1"
METHODS = ("GET", "POST", "PUT", "DELETE")
_SAFE_PATH = re.compile(r"^/[A-Za-z0-9_./?=&%:\- ]{0,300}$")
AGENT_DOWN = "El agente de NEXUS no responde. Si acabas de iniciar sesión, espera unos segundos."


# Dónde opinan los probadores (avisos del repositorio de la beta) y dónde apoyar al autor.
FEEDBACK_URL = "https://docs.google.com/forms/d/e/1FAIpQLScx0ezTI2rbJWhs1GZTtzgDhLlYIL4BbQ263B_r2FkUAqC9pA/viewform"
# Preguntas del formulario de opinión, para que llegue ya rellenado (no hace falta cuenta para enviarlo).
FEEDBACK_FIELDS = {"stars": "entry.1934376595", "text": "entry.1128754905", "version": "entry.439958136"}
SUPPORT_URL = "https://ko-fi.com/12thmonth"          # página de Ko-fi del autor; vacía = el botón de apoyo no se muestra
SUPPORT_QUIET_SECONDS = 30 * 24 * 3600                 # tras dar las gracias, 30 días sin volver a pedirlo
PAYPAL_URL = "https://www.paypal.com/donate/?hosted_button_id=U5Q2FL3UAZW8L"
from nexus_desktop.community import SOURCE as REVIEW_URL
STAR_URL = "https://github.com/Haitianleo/nexus-beta"    # «Dale una ⭐ en GitHub» (solo esa dirección)
STAR_QUIET_SECONDS = 30 * 24 * 3600                    # la estrella se pide como mucho una vez cada 30 días
# Eventos anónimos para las estadísticas. feedback_*: la respuesta a la pregunta de opinión de la 0.40.
STATS_EVENTS = ("update_check", "support_click", "star_click", "feedback_better", "feedback_same", "feedback_worse")
# Pregunta «¿Esta versión te funciona mejor que la anterior?»: una vez por instalación, tras la primera
# partida medida con esta versión; nunca al abrir la app.
POLL_ID = "0.40"                       # si otra versión quiere preguntar de nuevo, cambia este identificador
POLL_ANSWERS = {"better": "Mejor", "same": "Igual", "worse": "Peor"}
POLL_QUIET_SECONDS = 45                # la ventana lleva a la vista al menos esto antes de preguntar


class AgentBridge:
    lang = i18n.SOURCE      # idioma en uso; el constructor pone el guardado o el de Windows

    def __init__(self, settings: Settings | None = None, opener=None) -> None:
        from nexus_desktop.community import Community
        self._settings = settings or Settings.from_env()
        self._community = Community(self._settings.data_dir)
        self._opener = opener  # solo en pruebas; en uso real, conexiones persistentes
        self._base: str | None = None
        self._local_token: str | None = None      # token local de este PC (lo crea el agente; aquí solo se lee)
        self._idle: "queue.LifoQueue[tuple[str, http.client.HTTPConnection]]" = queue.LifoQueue()
        self.lang = self._saved_language() or i18n.system_language()
        self._prefs_lock = threading.Lock()
        self._web = None         # solo en pruebas: sustituye las consultas a GitHub y al contador
        self._update = {"state": "idle"}          # actualizar desde la app: estado de la descarga
        self._update_lock = threading.Lock()
        self.on_installer_started = None          # __main__ cierra NEXUS cuando el instalador ya arrancó
        self._poll_playing: dict[str, dict] = {}  # juegos abiertos ahora: su lanzador y si ya se midieron sus FPS
        self._visible_since: float | None = None  # desde cuándo está la ventana a la vista (None = oculta)

    # ---- idioma: el de Windows la primera vez; después, el que elija la persona

    def _language_file(self):
        return self._settings.data_dir / "desktop-language.txt"

    def _saved_language(self) -> str | None:
        try:
            return i18n.pick(self._language_file().read_text(encoding="utf-8"))
        except OSError:
            return None

    def t(self, text: str, *values) -> str:
        """Frase propia de NEXUS Desktop en el idioma elegido."""
        return i18n.tr(text, self.lang, *values)

    def language(self) -> dict:
        """Idioma en uso, los disponibles y, si no es español, el catálogo para traducir la pantalla."""
        chosen = i18n.translator(self.lang)
        return {"language": self.lang, "languages": i18n.languages(), "version": __version__,
                "catalog": chosen.catalog() if chosen else None}

    def set_language(self, code) -> bool:
        """Cambia el idioma y lo recuerda para los próximos arranques."""
        code = i18n.pick(code)
        if code is None:
            return False
        self.lang = code
        try:
            path = self._language_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(code, encoding="utf-8")
        except OSError:
            pass          # sin poder guardarlo, vale para esta sesión
        return True

    def _candidates(self) -> list[tuple[str, ssl.SSLContext | None]]:
        port = self._settings.port
        cert = self._settings.data_dir / "security" / "agent-cert.pem"
        options: list[tuple[str, ssl.SSLContext | None]] = []
        if cert.is_file():  # modo remoto: HTTPS con el certificado propio del agente
            options.append((f"https://127.0.0.1:{port}", ssl.create_default_context(cafile=str(cert))))
        options.append((f"http://127.0.0.1:{port}", None))
        if self._base:  # primero la que funcionó la última vez
            options.sort(key=lambda option: option[0] != self._base)
        return options

    def _connect(self, base: str, context) -> http.client.HTTPConnection:
        host = base.split("://", 1)[1]
        if base.startswith("https"):
            return http.client.HTTPSConnection(host, timeout=20, context=context)
        return http.client.HTTPConnection(host, timeout=20)

    def _send_persistent(self, method: str, path: str, data, headers) -> tuple[int, bytes, str]:
        """Reutiliza conexiones abiertas: la interfaz consulta varias veces por
        segundo y negociar TLS en cada petición añadía retraso."""
        last: Exception | None = None
        for base, context in self._candidates():
            for attempt in range(2):  # una conexión reutilizada puede haber caducado
                connection = None
                if attempt == 0:
                    try:
                        idle_base, connection = self._idle.get_nowait()
                        if idle_base != base:
                            connection.close()
                            connection = None
                    except queue.Empty:
                        connection = None
                try:
                    if connection is None:
                        connection = self._connect(base, context)
                    connection.request(method, API_PREFIX + path, body=data, headers=headers)
                    response = connection.getresponse()
                    raw = response.read()
                    content_type = response.getheader("Content-Type", "")
                    self._base = base
                    self._idle.put((base, connection))
                    return response.status, raw, content_type
                except (http.client.HTTPException, OSError) as exc:
                    last = exc
                    if connection is not None:
                        connection.close()
        raise ConnectionError(str(last))

    def _send(self, method: str, path: str, body) -> tuple[int, bytes, str]:
        """Lo que cambia algo lleva el token local. Si el agente lo rechaza (lo ha renovado), se lee de nuevo
        del archivo y se repite una vez."""
        if method in local_guard.SAFE_METHODS:
            return self._send_once(method, path, body, None)
        if self._local_token is None:
            self._local_token = local_guard.read(self._settings.data_dir)
        reply = self._send_once(method, path, body, self._local_token)
        if reply[0] == 401:
            fresh = local_guard.read(self._settings.data_dir)
            if fresh and fresh != self._local_token:
                self._local_token = fresh
                reply = self._send_once(method, path, body, fresh)
        return reply

    def _send_once(self, method: str, path: str, body, token: str | None) -> tuple[int, bytes, str]:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        if self.lang != i18n.SOURCE:
            headers[i18n.HEADER] = self.lang      # el agente responde en ese idioma; sin cabecera, en español
        if token:
            headers[local_guard.HEADER] = token
        if self._opener is None:
            return self._send_persistent(method, path, data, headers)
        last: Exception | None = None
        for base, context in self._candidates():
            request = urllib.request.Request(base + API_PREFIX + path, data=data,
                                             headers=headers, method=method)
            try:
                with self._opener(request, timeout=20, context=context) as response:
                    self._base = base
                    return response.status, response.read(), response.headers.get("Content-Type", "")
            except urllib.error.HTTPError as exc:  # el agente respondió con un error
                self._base = base
                return exc.code, exc.read(), exc.headers.get("Content-Type", "")
            except (urllib.error.URLError, OSError) as exc:
                last = exc
        raise ConnectionError(str(last))

    @staticmethod
    def _valid(method: str, path) -> bool:
        return (method in METHODS and isinstance(path, str) and bool(_SAFE_PATH.match(path))
                and ".." not in path and "//" not in path)

    def request(self, method: str, path: str, body=None) -> dict:
        """Petición a la API del agente. Devuelve {ok, status, data} o {ok, status, error}."""
        method = str(method).upper()
        if not self._valid(method, path):
            return {"ok": False, "status": 0, "error": self.t("Petición no válida")}
        try:
            status, raw, _ = self._send(method, path, body)
        except ConnectionError:
            return {"ok": False, "status": 0, "error": self.t(AGENT_DOWN)}
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            data = None
        if 200 <= status < 300:
            return {"ok": True, "status": status, "data": edition.friendly(data, self.t(edition.GENERIC))}
        detail = data.get("detail") if isinstance(data, dict) else None
        if not isinstance(detail, str):
            detail = self.t("El agente respondió con el error {}", status)
        return {"ok": False, "status": status, "error": edition.friendly(detail, self.t(edition.GENERIC))}

    def edition(self) -> dict:
        """«beta» o «dev», decidido al compilar. La interfaz se pinta según esto (nombre, color, vista)."""
        return {"edition": edition.name(), "name": edition.app_name(), "dev": edition.is_dev()}

    def pick_graphics_menu(self):
        """El usuario selecciona la imagen. Solo se devuelven filas para revisar."""
        from pathlib import Path
        from nexus_desktop import menu_ocr
        import webview
        if not webview.windows:
            return None
        dialog = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        chosen = webview.windows[0].create_file_dialog(dialog, allow_multiple=False,
                                                       file_types=(self.t("Capturas de pantalla") + " (*.png;*.jpg;*.jpeg;*.bmp)",))
        if not chosen:
            return None
        path = Path(chosen[0] if isinstance(chosen, (list, tuple)) else chosen)
        return menu_ocr.rows(menu_ocr.words(path, self.lang))

    def pick_config_file(self) -> str | None:
        """Diálogo de Windows para elegir a mano el archivo de ajustes de un juego. Solo devuelve la ruta."""
        try:
            import webview
        except ImportError:
            return None
        if not webview.windows:
            return None
        dialog = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if dialog is None:
            dialog = webview.OPEN_DIALOG
        types = (self.t("Archivos de ajustes") + " (*.ini;*.cfg;*.json;*.xml;*.sav;*.txt;*.toml;*.vdf;*.vcfg;*.dat;*.bin;*.gz)",
                 self.t("Todos los archivos") + " (*.*)")
        try:
            chosen = webview.windows[0].create_file_dialog(dialog, allow_multiple=False, file_types=types)
        except Exception:  # sin diálogo disponible: no se elige nada
            return None
        if not chosen:
            return None
        return str(chosen[0] if isinstance(chosen, (list, tuple)) else chosen)

    def pick_game_exe(self) -> str | None:
        """Diálogo de Windows para elegir el .exe de un juego que se añade a mano. Solo devuelve la ruta."""
        picker = getattr(self, "_exe_picker", None)          # solo en pruebas
        if picker is not None:
            return picker()
        try:
            import webview
        except ImportError:
            return None
        if not webview.windows:
            return None
        dialog = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if dialog is None:
            dialog = webview.OPEN_DIALOG
        try:
            chosen = webview.windows[0].create_file_dialog(dialog, allow_multiple=False,
                                                           file_types=(self.t("Programas") + " (*.exe)",))
        except Exception:  # sin diálogo disponible: no se elige nada
            return None
        if not chosen:
            return None
        path = str(chosen[0] if isinstance(chosen, (list, tuple)) else chosen)
        return path if path.lower().endswith(".exe") else None

    def _save_dialog(self, name: str) -> str | None:
        """Diálogo «Guardar como» de Windows. Devuelve la ruta elegida o None."""
        saver = getattr(self, "_saver", None)
        if saver is not None:
            return saver(name)
        try:
            import webview
        except ImportError:
            return None
        if not webview.windows:
            return None
        dialog = getattr(getattr(webview, "FileDialog", None), "SAVE", None) or webview.SAVE_DIALOG
        try:
            chosen = webview.windows[0].create_file_dialog(dialog, save_filename=name,
                                                           file_types=(self.t("Archivo ZIP") + " (*.zip)",))
        except Exception:  # sin diálogo disponible: no se guarda nada
            return None
        if not chosen:
            return None
        return str(chosen[0] if isinstance(chosen, (list, tuple)) else chosen)

    def export_diagnostics(self) -> dict:
        """«Exportar diagnóstico»: .zip anonimizado (registro del detector, tabla de detección y datos
        básicos del PC) donde la persona elija. NEXUS no lo envía a ningún sitio."""
        from pathlib import Path

        from nexus_desktop import diagnostics

        scan = self.request("POST", "/game_config/detector/scan-all")
        status = self.request("GET", "/pc_control/status")
        games = self.request("GET", "/game_center/games")
        pc = diagnostics.pc_summary(status.get("data") if status.get("ok") else None, __version__,
                                    edition.name(), getattr(self, "lang", None) or "es",
                                    games=games.get("data") if games.get("ok") else None)
        log = diagnostics.read_log(self._settings.data_dir / "logs" / "config-detector.log")
        driver = self.request("GET", "/game_config/gpu-driver/diagnostics")
        data = diagnostics.build_zip(log, scan.get("data") if scan.get("ok") else None, pc,
                                     driver=driver.get("data") if driver.get("ok") else None)
        target = self._save_dialog(diagnostics.default_name())
        if not target:
            return {"saved": False}
        if not target.lower().endswith(".zip"):
            target += ".zip"
        try:
            Path(target).write_bytes(data)
        except OSError as exc:
            return {"saved": False, "error": self.t("No se pudo guardar el archivo: {}", exc.strerror or "")}
        return {"saved": True, "name": Path(target).name}

    def cover(self, game_id: str, landscape: bool = False):
        """Portada de un juego como data URI, o None si no hay."""
        if not isinstance(game_id, str) or not re.match(r"^[A-Za-z0-9._-]{1,80}$", game_id):
            return None
        try:
            suffix = "?landscape=true" if landscape else ""
            status, raw, content_type = self._send("GET", f"/game_center/games/{game_id}/cover{suffix}", None)
        except ConnectionError:
            return None
        if status != 200 or not raw:
            return None
        mime = content_type.split(";")[0] or "image/jpeg"
        return f"data:{mime};base64," + base64.b64encode(raw).decode()

    def open_login(self, url: str) -> bool:
        """Abre en el navegador la página de inicio de sesión de Tailscale.
        Solo esa: la interfaz no puede abrir direcciones arbitrarias."""
        import webbrowser

        if not isinstance(url, str) or not re.match(r"^https://login\.tailscale\.com/[A-Za-z0-9/_\-?=&.%]*$", url):
            return False
        return bool(webbrowser.open(url))

    def open_link(self, url: str) -> bool:
        """Abre en el navegador la página de opinión de NEXUS o la de apoyo al proyecto.
        Solo esas dos: la interfaz no puede abrir direcciones arbitrarias."""
        import webbrowser

        if not isinstance(url, str) or len(url) > 6000:
            return False
        feedback = re.match(r"^" + re.escape(FEEDBACK_URL) + r"(\?[A-Za-z0-9=&%+._~\-!*'()]*)?$", url)
        support = re.match(r"^https://ko-fi\.com/[A-Za-z0-9_]{1,40}$", url)
        if not (feedback or support or url == PAYPAL_URL or url == REVIEW_URL or url == STAR_URL or updates.is_release_page(url)):
            return False
        return bool(webbrowser.open(url))

    def open_feedback(self, stars, text) -> bool:
        """Abre el formulario de opinión de NEXUS con las estrellas, el texto y la versión ya escritos.
        La persona lo revisa y pulsa Enviar en el formulario: NEXUS no envía nada por su cuenta."""
        from urllib.parse import quote

        stars = stars if isinstance(stars, int) and 1 <= stars <= 5 else 0
        text = (text if isinstance(text, str) else "").strip()[:1500]
        fields = [("usp", "pp_url"), (FEEDBACK_FIELDS["version"], __version__)]
        if stars:
            fields.append((FEEDBACK_FIELDS["stars"], str(stars)))
        if text:
            fields.append((FEEDBACK_FIELDS["text"], text))
        query = "&".join(f"{key}={quote(value, safe='')}" for key, value in fields)
        return self.open_link(f"{FEEDBACK_URL}?{query}")

    def support_available(self) -> bool:
        return bool(SUPPORT_URL)

    # ---- pregunta de opinión de esta versión: una vez por instalación, tras la primera partida medida

    def window_shown(self, now=None) -> None:
        """La ventana de NEXUS ha pasado a estar a la vista (lo avisa __main__)."""
        if self._visible_since is None:
            self._visible_since = time.time() if now is None else now

    def window_hidden(self) -> None:
        self._visible_since = None

    def _poll(self, prefs: dict) -> dict:
        saved = prefs.get("version_poll")
        return saved if isinstance(saved, dict) and saved.get("id") == POLL_ID else {"id": POLL_ID, "state": "waiting"}

    def version_poll_step(self, games, active=None) -> bool:
        """Un paso del vigilante de la bandeja. True cuando acaba de terminar la primera partida medida.

        `games` es la lista de /game_center/games y `active`, una función que trae /game_center/active
        (solo se llama mientras hay un juego abierto sin FPS medidos todavía). No envía nada.
        """
        if not isinstance(games, list):
            return False
        with self._prefs_lock:
            if self._poll(self._prefs())["state"] != "waiting":
                self._poll_playing = {}
                return False
        running = {g["id"]: g for g in games if isinstance(g, dict) and g.get("running") and isinstance(g.get("id"), str)}
        for game_id, game in running.items():
            self._poll_playing.setdefault(game_id, {"launcher": str(game.get("launcher_name") or game.get("launcher") or ""),
                                                    "measured": False})
        if active is not None and any(not entry["measured"] for gid, entry in self._poll_playing.items() if gid in running):
            try:
                data = active() or {}
            except Exception:
                data = {}
            for row in data.get("games") or []:
                fps = (row.get("last_sample") or {}).get("fps") if isinstance(row, dict) else None
                has_fps = isinstance(fps, (int, float)) and not isinstance(fps, bool) and fps > 0
                if has_fps and row.get("id") in self._poll_playing:
                    self._poll_playing[row["id"]]["measured"] = True
        finished = [self._poll_playing.pop(gid) for gid in list(self._poll_playing) if gid not in running]
        measured = next((entry for entry in finished if entry["measured"]), None)
        if measured is None:
            return False
        with self._prefs_lock:
            prefs = self._prefs()
            if self._poll(prefs)["state"] != "waiting":
                return False
            prefs["version_poll"] = {"id": POLL_ID, "state": "due", "launcher": measured["launcher"], "at": time.time()}
            self._save_prefs(prefs)
        return True

    def version_poll_due(self, now=None) -> dict | None:
        """La pregunta, si toca hacerla ahora: hubo una partida medida, no se ha hecho ya y la ventana
        lleva un rato a la vista (así nunca sale al abrir la app)."""
        poll = self._poll(self._prefs())
        now = time.time() if now is None else now
        if poll.get("state") != "due" or self._visible_since is None or now - self._visible_since < POLL_QUIET_SECONDS:
            return None
        return {"version": __version__, "launcher": poll.get("launcher") or ""}

    def _poll_finish(self, answer=None) -> bool:
        """Deja la pregunta hecha (no vuelve a salir). True si esta llamada apunta una respuesta nueva."""
        with self._prefs_lock:
            prefs = self._prefs()
            poll = self._poll(prefs)
            if poll.get("state") not in ("due", "done"):
                return False                                        # todavía no se ha preguntado: nada que cerrar
            fresh = answer in POLL_ANSWERS and poll["state"] == "due"
            poll["state"] = "done"
            if fresh:
                poll["answer"] = answer
                self._queue_event(prefs, "feedback_" + answer)      # solo con el contador de uso encendido
            prefs["version_poll"] = poll
            self._save_prefs(prefs)
        return bool(fresh)

    def version_poll_answer(self, answer) -> bool:
        """«Mejor», «Igual» o «Peor». Solo se cuenta el clic, de forma anónima, como los demás eventos."""
        if not isinstance(answer, str) or answer not in POLL_ANSWERS:
            return False
        return self._poll_finish(answer)

    def version_poll_close(self) -> bool:
        """Cerrada sin responder: no vuelve a salir."""
        self._poll_finish()
        return True

    def version_feedback_prefill(self) -> str:
        """Lo que se deja escrito en «Tu opinión sobre NEXUS» al pulsar «Contar qué falló o qué te gustó»:
        la versión, la respuesta, el fabricante de la gráfica y el lanzador del juego. No se envía nada:
        la persona lo ve, lo cambia si quiere y lo manda ella con el formulario."""
        poll = self._poll(self._prefs())
        vendor = ""
        gpu = self.request("GET", "/pc_control/gpu")
        cards = (gpu.get("data") or {}).get("gpus") if gpu.get("ok") and isinstance(gpu.get("data"), dict) else None
        cards = [c for c in cards or [] if isinstance(c, dict)]
        if cards:                      # la tarjeta principal: la de más memoria propia (no la integrada)
            main = max(cards, key=lambda c: c.get("vram_total_bytes") if isinstance(c.get("vram_total_bytes"), int) else 0)
            vendor = str(main.get("vendor") or "")
        lines = [self.t("NEXUS {} frente a la versión anterior: {}", __version__,
                        self.t(POLL_ANSWERS[poll["answer"]]) if poll.get("answer") in POLL_ANSWERS else self.t("sin responder"))]
        details = [self.t("Gráfica: {}", vendor) if vendor else "",
                   self.t("Lanzador: {}", poll["launcher"]) if poll.get("launcher") else ""]
        if any(details):
            lines.append(" · ".join(d for d in details if d))
        return "\n".join(lines) + "\n\n"

    def open_support(self) -> bool:
        opened = bool(SUPPORT_URL) and self.open_link(SUPPORT_URL)
        if opened:
            self._stats_event("support_click")
        return opened

    # ---- «Dale una ⭐ en GitHub» (solo Beta): como mucho una vez cada 30 días, y nunca tras pulsarla

    def star_due(self) -> bool:
        if edition.is_dev():
            return False
        star = self._prefs().get("star") or {}
        return not star.get("clicked") and time.time() - float(star.get("asked_at") or 0) >= STAR_QUIET_SECONDS

    def star_asked(self) -> bool:
        with self._prefs_lock:
            prefs = self._prefs()
            prefs["star"] = {**(prefs.get("star") or {}), "asked_at": time.time()}
            self._save_prefs(prefs)
        return True

    def open_star(self) -> bool:
        opened = self.open_link(STAR_URL)
        if opened:
            with self._prefs_lock:
                prefs = self._prefs()
                prefs["star"] = {**(prefs.get("star") or {}), "clicked": True}
                self._save_prefs(prefs)
            self._stats_event("star_click")
        return opened

    def open_full_notes(self) -> bool:
        """Abre la página de la beta en GitHub, donde están las notas completas de cada versión (las que
        enseña la app son cortas). Es la misma página de la estrella, pero no cuenta como haberla dado."""
        return self.open_link(STAR_URL)

    def _stats_event(self, name: str) -> None:
        """Evento anónimo (solo su nombre y la hora) para las estadísticas, si la persona no las apagó.
        Se guarda aquí y lo envía el contador de uso (etapa 3); con el contador apagado no se apunta nada."""
        if name not in STATS_EVENTS or not hasattr(self, "_prefs_lock"):
            return
        with self._prefs_lock:
            prefs = self._prefs()
            if self._queue_event(prefs, name):
                self._save_prefs(prefs)

    @staticmethod
    def _queue_event(prefs: dict, name: str) -> bool:
        """Apunta el evento en `prefs` (sin guardar). Con el contador apagado no se apunta nada."""
        if name not in STATS_EVENTS or prefs.get("usage") is False:
            return False
        queue = [e for e in prefs.get("stats_events") or [] if isinstance(e, dict)][-49:]
        queue.append({"event": name, "at": int(time.time())})
        prefs["stats_events"] = queue
        return True

    # ---- agradecimiento tras la primera mejora medida (solo Beta): una vez, y nada en 30 días en este PC

    def support_thanks_due(self, game_id=None) -> bool:
        if not SUPPORT_URL or edition.is_dev():
            return False
        with self._prefs_lock:
            seen = self._prefs().get("support_thanks") or {}
        if isinstance(game_id, str) and game_id in (seen.get("games") or []):
            return False                                     # en ese juego ya se dio las gracias
        return time.time() - float(seen.get("at") or 0) >= SUPPORT_QUIET_SECONDS

    def support_thanks_shown(self, game_id=None) -> bool:
        with self._prefs_lock:
            prefs = self._prefs()
            seen = prefs.get("support_thanks") or {}
            games = [g for g in (seen.get("games") or []) if isinstance(g, str)][-50:]
            if isinstance(game_id, str) and re.match(r"^[A-Za-z0-9._-]{1,80}$", game_id) and game_id not in games:
                games.append(game_id)
            prefs["support_thanks"] = {"at": time.time(), "games": games}
            self._save_prefs(prefs)
        return True

    def test_notice(self) -> bool:
        """Muestra un aviso de Windows de prueba. Devuelve False si no se pudo."""
        notifier = getattr(self, "_notifier", None)
        return bool(notifier and notifier("NEXUS", self.t("Aviso de prueba: así te avisará NEXUS cuando cambie algo "
                                                          "después de una partida.")))

    def _review_key(self):
        return "review_news_beta"

    def announcement_status(self):
        preview = edition.is_dev() or not self._community.published
        with self._prefs_lock:
            prefs = self._prefs()
            now = int(time.time())
            if not isinstance(prefs.get("support_since"), int) or prefs["support_since"] > now:
                prefs["support_since"] = now
                self._save_prefs(prefs)
            news = __version__ == "0.60.0" and prefs.get(self._review_key()) != __version__
            due = not prefs.get("support_never") and now - prefs["support_since"] >= 30 * 86400
            return {"news": news, "donation": bool(due and not news), "variant": "A",
                    "preview": preview, "paypal": bool(PAYPAL_URL)}

    def announcement_seen(self, kind):
        if kind not in ("news", "donation"):
            return False
        with self._prefs_lock:
            prefs = self._prefs()
            if kind == "news":
                prefs[self._review_key()] = __version__
                prefs["last_version_seen"] = __version__
            prefs["support_since"] = int(time.time())
            self._save_prefs(prefs)
        return True

    def announcement_reply(self, kind, answer):
        if kind == "news" and answer in ("yes", "no", "skip"):
            if answer != "skip":
                if edition.is_dev() or not self._community.published:
                    with self._prefs_lock:
                        prefs = self._prefs()
                        prefs["review_preview_" + __version__] = answer
                        self._save_prefs(prefs)
                else:
                    result = self._community.call("vote", {"answer": answer})
                    if not result.get("ok"):
                        return {"ok": False}
            self.announcement_seen("news")
        elif kind == "donation" and answer in ("skip", "support", "never"):
            if answer == "never":
                with self._prefs_lock:
                    prefs = self._prefs()
                    prefs["support_never"] = True
                    self._save_prefs(prefs)
            self.announcement_seen("donation")
        else:
            return {"ok": False}
        return {"ok": True}

    def donate(self, provider):
        if provider not in ("kofi", "paypal"):
            return False
        url = PAYPAL_URL if provider == "paypal" else SUPPORT_URL
        if not url or not self.open_link(url):
            return False
        self.announcement_seen("donation")
        return True


    def community(self, action, args=None):
        return self._community.call(action,args)

    def community_privacy(self):
        with self._prefs_lock:
            prefs = self._prefs()
            return {"usage": prefs.get("usage"), "updates": bool(prefs.get("update_check", True))}

    def community_profiles(self):
        # Only the packaged public data, never an inventory of the user's library.
        import sys
        from pathlib import Path
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        sheet = root / "nexus_agent/modules/game_config/settings_sheets.json"
        try:
            return json.loads(sheet.read_text(encoding="utf-8"))["games"]
        except (OSError, ValueError, KeyError):
            return {}

    def version(self) -> str:
        return __version__

    # ---- ajustes propios de la ventana (avisos de versión y contador de uso)

    def _prefs_file(self):
        return self._settings.data_dir / "desktop-prefs.json"

    def _prefs(self) -> dict:
        try:
            data = json.loads(self._prefs_file().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_prefs(self, data: dict) -> None:
        try:
            path = self._prefs_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass          # sin poder guardarlo, vale para esta sesión

    def _http(self, url: str, data: bytes | None = None, headers: dict | None = None) -> bytes:
        if self._web is not None:
            return self._web(url, data) if headers is None else self._web(url, data, headers)
        request = urllib.request.Request(url, data=data, headers={"User-Agent": updates.USER_AGENT, **(headers or {})})
        timeout = 3 if url == updates.STATS_URL + "/install" else 10
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()

    # ---- ¿hay una versión nueva? (al abrir la ventana y cada 30 minutos como mucho; no se envía nada de la persona)

    def update_info(self, force=False) -> dict:
        if edition.is_dev():
            # La Dev nunca ofrece la Beta: se actualiza compilando, no desde nexus-beta.
            return {"enabled": False, "available": False, "current": __version__, "dev": True}
        with self._prefs_lock:
            prefs = self._prefs()
            if not prefs.get("update_check", True):
                return {"enabled": False, "available": False, "current": __version__}
            cached = prefs.get("update") or {}
            if force is True or time.time() - float(cached.get("checked_at") or 0) >= updates.CHECK_EVERY:
                if self._queue_event(prefs, "update_check"):   # se cuenta la consulta, no lo que encuentra
                    self._save_prefs(prefs)
                try:
                    api, prefix = edition.update_source() or (updates.RELEASES_API, updates.DOWNLOAD_PREFIX)
                    found = updates.newest(json.loads(self._http(api)), prefix)
                except Exception:          # sin red o GitHub no responde: se intenta en la siguiente consulta
                    found = None
                if found is not None:
                    cached = {"checked_at": time.time(), **found}
                    prefs["update"] = cached
                    self._save_prefs(prefs)
            latest = cached.get("version")
            skipped = bool(latest) and prefs.get("update_skip") == latest
            later = (prefs.get("update_later_version") == latest
                     and time.time() < float(prefs.get("update_later_until") or 0))
            return {"enabled": True, "available": updates.is_newer(latest, __version__) and not skipped,
                    "latest": latest, "url": cached.get("url") or updates.RELEASES_PAGE, "current": __version__,
                    "notes": updates.notes_for(cached.get("body"), self.lang),
                    "can_install": bool(cached.get("installer") and cached.get("sha256")),
                    "later": later, "skipped": skipped}

    # ---- actualizar desde la app: descarga, huella SHA-256 y el instalador en modo silencioso

    def update_later(self, version=None) -> bool:
        """«Más tarde»: el aviso de la app vuelve a salir pasado un día."""
        with self._prefs_lock:
            prefs = self._prefs()
            prefs["update_later_version"] = str(version or (prefs.get("update") or {}).get("version") or "")
            prefs["update_later_until"] = time.time() + updates.LATER_SECONDS
            self._save_prefs(prefs)
        return True

    def update_skip(self, version=None) -> bool:
        """«Saltar esta versión»: no se vuelve a avisar de ella (de la siguiente, sí)."""
        with self._prefs_lock:
            prefs = self._prefs()
            prefs["update_skip"] = str(version or (prefs.get("update") or {}).get("version") or "")
            self._save_prefs(prefs)
        return True

    # ---- avisos de Windows: uno por tipo, cada uno se puede apagar

    def notify_prefs(self) -> dict:
        from nexus_desktop.alerts import TYPES

        saved = self._prefs().get("notify") or {}
        return {kind: saved.get(kind, True) is not False for kind in TYPES}

    def set_notify(self, kind, enabled) -> dict:
        from nexus_desktop.alerts import TYPES

        if kind in TYPES:
            with self._prefs_lock:
                prefs = self._prefs()
                prefs.setdefault("notify", {})[kind] = bool(enabled)
                self._save_prefs(prefs)
        return self.notify_prefs()

    def update_progress(self) -> dict:
        return dict(self._update)

    def update_install(self) -> dict:
        """«Actualizar ahora»: descarga el instalador, comprueba su huella y lo abre en modo silencioso."""
        with self._update_lock:
            if self._update.get("state") in ("downloading", "verifying", "installing"):
                return dict(self._update)
            info = self.update_info()
            cached = self._prefs().get("update") or {}
            if not info.get("available"):
                self._update = {"state": "error", "error": self.t("No hay ninguna versión nueva que instalar.")}
            elif not (cached.get("installer") and cached.get("sha256")):
                self._update = {"state": "error", "error": self.t(
                    "Esta versión no se puede instalar desde NEXUS porque no tiene publicada su huella SHA-256. "
                    "Descárgala desde su página.")}
            else:
                self._update = {"state": "downloading", "received": 0, "total": 0, "version": cached["version"]}
                threading.Thread(target=self._run_update, args=(dict(cached),), name="nexus-update",
                                 daemon=True).start()
            return dict(self._update)

    def _stream(self, url: str):
        """(tamaño, trozos) de una descarga. Las pruebas lo sustituyen."""
        response = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": updates.USER_AGENT}),
                                          timeout=30)
        total = int(response.headers.get("Content-Length") or 0)

        def chunks():
            with response:
                while True:
                    block = response.read(256 * 1024)
                    if not block:
                        return
                    yield block
        return total, chunks()

    def _launch_installer(self, path) -> bool:
        """Abre el instalador (pide permiso de administrador a Windows). False si no arrancó."""
        import ctypes

        params = "/SILENT /SUPPRESSMSGBOXES /NORESTART /UPDATE=1"
        result = ctypes.windll.shell32.ShellExecuteW(None, "open", str(path), params, None, 1)
        return int(result) > 32

    def _run_update(self, cached: dict) -> None:
        from pathlib import Path

        version = cached["version"]
        name = updates.installer_name(version)
        folder = Path(self._settings.data_dir) / "updates"
        target, part = folder / name, folder / (name + ".part")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for old in folder.glob("NEXUS-Setup-*"):      # descargas de versiones anteriores
                if old.name not in (name, part.name):
                    old.unlink(missing_ok=True)
            expected = updates.sha256_from(self._http(cached["sha256"]).decode("utf-8", "replace"), name)
            if not expected:
                raise ValueError(self.t("La huella SHA-256 publicada no se puede leer: no se instala nada."))
            total, chunks = self._stream(cached["installer"])
            self._update.update(total=total)
            digest, received = hashlib.sha256(), 0
            with part.open("wb") as out:
                for block in chunks:
                    received += len(block)
                    if received > updates.MAX_INSTALLER_BYTES:
                        raise ValueError(self.t("La descarga es demasiado grande para ser el instalador de NEXUS."))
                    digest.update(block)
                    out.write(block)
                    self._update.update(received=received)
            self._update.update(state="verifying")
            if digest.hexdigest() != expected:
                part.unlink(missing_ok=True)
                raise ValueError(self.t("La descarga no coincide con la huella publicada (SHA-256), así que no se ha "
                                        "instalado nada. Vuelve a intentarlo más tarde."))
            part.replace(target)
            with self._prefs_lock:                      # para enseñar «Novedades» al abrir la versión nueva
                prefs = self._prefs()
                prefs["whats_new"] = {"version": version, "body": cached.get("body") or "", "shown": False}
                self._save_prefs(prefs)
            self._update.update(state="installing")
            if not self._launch_installer(target):
                raise ValueError(self.t("Windows no dejó abrir el instalador (¿se canceló el aviso de Control de "
                                        "cuentas?). No se ha cambiado nada."))
            self._update.update(state="done")
            if callable(self.on_installer_started):
                self.on_installer_started()           # el instalador cierra y vuelve a abrir NEXUS
        except ValueError as exc:
            self._update = {"state": "error", "error": str(exc), "version": version}
        except Exception as exc:  # sin red, disco lleno…: se explica y no se instala nada
            part.unlink(missing_ok=True)
            self._update = {"state": "error", "version": version,
                            "error": self.t("No se pudo descargar la actualización: {}", str(exc)[:160])}

    def whats_new(self) -> dict | None:
        """«Novedades» la primera vez que se abre una versión instalada desde la app (o una nueva)."""
        if edition.is_dev():
            return None
        with self._prefs_lock:
            prefs = self._prefs()
            seen = prefs.get("last_version_seen")
            prefs["last_version_seen"] = __version__
            stored = prefs.get("whats_new") or {}
            body = stored.get("body") if stored.get("version") == __version__ and not stored.get("shown") else None
            if stored.get("version") == __version__:
                stored["shown"] = True
            self._save_prefs(prefs)
        if body is None and seen and updates.is_newer(__version__, seen):
            try:                                        # actualizada a mano: se buscan sus notas una vez
                api = (edition.update_source() or (updates.RELEASES_API, ""))[0]
                body = next((r.get("body") for r in json.loads(self._http(api))
                             if isinstance(r, dict) and updates.parse(r.get("tag_name")) == updates.parse(__version__)), "")
            except Exception:
                body = ""
        if body is None:
            return None
        return {"version": __version__, "notes": updates.notes_for(body, self.lang)}

    def open_update(self) -> bool:
        info = self.update_info()
        url = info.get("url") if updates.is_release_page(info.get("url")) else updates.RELEASES_PAGE
        return self.open_link(url)

    def set_update_check(self, enabled) -> bool:
        with self._prefs_lock:
            prefs = self._prefs()
            prefs["update_check"] = bool(enabled)
            self._save_prefs(prefs)
        return bool(enabled)

    def take_update_notice(self, version) -> bool:
        """True una sola vez por versión nueva: para el aviso de Windows."""
        with self._prefs_lock:
            prefs = self._prefs()
            if not version or prefs.get("notified") == version:
                return False
            prefs["notified"] = version
            self._save_prefs(prefs)
            return True

    def notify_update(self, notifier) -> bool:
        """Aviso de Windows de una versión nueva, una sola vez por versión. Solo cuenta como dado si
        Windows lo mostró: si el icono de NEXUS aún no estaba listo, se vuelve a intentar más tarde."""
        info = self.update_info()
        latest = info.get("latest")
        if not info.get("available") or not latest or self._prefs().get("notified") == latest:
            return False
        if not notifier("NEXUS", self.t("Hay una versión nueva de NEXUS: {}. Abre NEXUS para descargarla.", latest)):
            return False
        return self.take_update_notice(latest)

    # ---- contador de uso anónimo: solo si la persona lo acepta

    # ---- estadísticas anónimas: encendidas por defecto, pero no sale nada hasta que la persona ha visto
    #      el aviso, donde puede apagarlas (y después, cuando quiera, en «Conexión y seguridad»)

    def usage_status(self) -> dict:
        prefs = self._prefs()
        return {"asked": bool(prefs.get("usage_noticed")) or "usage" in prefs, "enabled": prefs.get("usage") is not False}

    def set_usage(self, enabled) -> dict:
        with self._prefs_lock:
            prefs = self._prefs()
            prefs["usage"] = bool(enabled)
            prefs["usage_noticed"] = True
            if enabled:
                prefs.setdefault("install_id", uuid.uuid4().hex)    # número al azar, sin relación con nadie
            else:
                prefs.pop("setup_pending", None)
                prefs.pop("install_id", None)                       # apagarlo borra ese número
                prefs.pop("stats_events", None)                     # y lo que hubiera pendiente de enviar
            self._save_prefs(prefs)
        return self.usage_status()

    def _setup_consent(self, enabled: bool) -> None:
        """Sólo después de finalizar la instalación interactiva de la Beta."""
        if edition.is_dev():
            return
        self.set_usage(enabled)
        if enabled:
            with self._prefs_lock:
                prefs = self._prefs()
                if prefs.get("usage") is not True or not prefs.get("install_id"):
                    return
                prefs["setup_pending"] = __version__
                self._save_prefs(prefs)
            self._send_setup()

    def _send_setup(self) -> None:
        """El servidor deduplica por ID. Un fallo de red se reintenta al dar señal."""
        with self._prefs_lock:
            prefs = self._prefs()
            version, key = prefs.get("setup_pending"), prefs.get("install_id")
            if edition.is_dev() or not key or not version or prefs.get("usage") is not True:
                return
            body = json.dumps({"id": key, "version": version, "edition": "beta"}).encode()
        try:
            response = self._http(updates.STATS_URL + "/install", body, {"Content-Type": "application/json"})
            if not json.loads(response).get("ok"):
                return
        except Exception:
            return
        with self._prefs_lock:
            prefs = self._prefs()
            if prefs.get("install_id") == key and prefs.get("setup_pending") == version:
                prefs.pop("setup_pending", None)
                self._save_prefs(prefs)

    def usage_ping(self) -> bool:
        """«Sigo aquí»: el número al azar de esta instalación, la versión, la edición y los eventos
        pendientes (solo su nombre y la hora). Nada más; nada antes del aviso ni con el contador apagado."""
        if self._prefs().get("setup_pending"):
            self._send_setup()
        with self._prefs_lock:
            prefs = self._prefs()
            if prefs.get("usage") is False or not (prefs.get("usage_noticed") or "usage" in prefs):
                return False
            if not prefs.get("install_id"):
                prefs["install_id"] = uuid.uuid4().hex
                self._save_prefs(prefs)
            events = [e for e in prefs.get("stats_events") or [] if isinstance(e, dict)]
            body = json.dumps({"id": prefs["install_id"], "version": __version__, "edition": edition.name(),
                               "events": events}).encode()
        try:
            self._http(updates.STATS_URL + "/ping", body, {"Content-Type": "application/json"})
        except Exception:
            return False
        if events:
            sent = {(e.get("event"), e.get("at")) for e in events}
            with self._prefs_lock:
                prefs = self._prefs()
                prefs["stats_events"] = [e for e in prefs.get("stats_events") or []
                                         if isinstance(e, dict) and (e.get("event"), e.get("at")) not in sent]
                self._save_prefs(prefs)
        return True

    # ---- «Salir completamente de NEXUS» e «Iniciar NEXUS con Windows» (menú del icono de la bandeja)
    #
    # Solo actúa sobre el propio agente: el proceso que escucha en el puerto de NEXUS o el nexus-agent.exe de su
    # carpeta de instalación. Nunca juegos, antitrampas, NEXUS Service ni procesos ajenos. Salir no restaura nada.

    EXIT_WAIT_BUSY = 300.0      # segundos como mucho esperando a que termine una operación que escribe
    EXIT_WAIT_PROCESS = 30.0    # y, sin operación, a que el proceso del agente termine de cerrarse

    def own_agent_pids(self) -> list[int]:
        """Procesos del agente de NEXUS: el que escucha en su puerto y el ejecutable de su carpeta."""
        import os
        import sys
        from pathlib import Path

        import psutil
        pids = set()
        try:
            for conn in psutil.net_connections(kind="tcp"):
                if conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == self._settings.port \
                        and conn.pid:
                    pids.add(conn.pid)
        except (psutil.Error, OSError):
            pass
        if getattr(sys, "frozen", False):
            agent = Path(sys.executable).resolve().parent.parent / "agent" / "nexus-agent.exe"
            for proc in psutil.process_iter(["exe", "name"]):
                try:
                    if (proc.info.get("name") or "").lower() == "nexus-agent.exe" and proc.info.get("exe") and \
                            os.path.normcase(proc.info["exe"]) == os.path.normcase(str(agent)):
                        pids.add(proc.pid)
                except (psutil.Error, OSError):
                    continue
        return sorted(pids)

    def autostart(self) -> bool:
        from nexus_agent.core.lifecycle import Lifecycle
        return Lifecycle(self._settings.data_dir).autostart()

    def set_autostart(self, enabled) -> bool:
        """Guarda «Iniciar NEXUS con Windows». Con el agente abierto, por él; si no, directamente en el archivo."""
        reply = self.request("POST", "/agent/autostart", {"enabled": bool(enabled)})
        if not reply.get("ok"):
            from nexus_agent.core.lifecycle import Lifecycle
            Lifecycle(self._settings.data_dir).set_autostart(bool(enabled))
        return self.autostart()

    def start_service(self, wait_seconds: float = 40.0) -> dict:
        """Al abrir NEXUS a mano: si el agente no está en marcha, se inicia (sin duplicarlo) y se espera a que
        responda."""
        import subprocess
        import sys
        from pathlib import Path
        if self.request("GET", "/health").get("ok"):
            return {"ok": True, "started": False}
        if not self.own_agent_pids():
            if getattr(sys, "frozen", False):
                exe = Path(sys.executable).resolve().parent.parent / "agent" / "nexus-agent.exe"
                command = [str(exe), "serve", "--remote" if edition.is_dev() else "--no-phone"]
                cwd = str(exe.parent)
            else:                                  # desde el código fuente (pruebas del desarrollador)
                command = [sys.executable, "-m", "nexus_agent", "serve"]
                cwd = str(Path(__file__).resolve().parent.parent)
            flags = 0x00000008 | 0x00000200 | 0x08000000   # DETACHED, NEW_PROCESS_GROUP, NO_WINDOW
            try:
                subprocess.Popen(command, cwd=cwd, creationflags=flags, close_fds=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as exc:
                return {"ok": False, "error": self.t("No se pudo iniciar el servicio de NEXUS: {}", exc)}
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            if self.request("GET", "/health").get("ok"):
                return {"ok": True, "started": True}
            time.sleep(0.5)
        return {"ok": False, "error": self.t("El servicio de NEXUS no ha respondido a tiempo.")}

    def close_connections(self) -> None:
        """Cierra las conexiones abiertas con el agente."""
        while True:
            try:
                _, connection = self._idle.get_nowait()
            except queue.Empty:
                return
            try:
                connection.close()
            except OSError:
                pass

    def _quick_state(self, timeout: float = 2.0) -> dict | None:
        """Estado del agente con una conexión nueva y un tiempo corto: mientras se cierra, las conexiones de
        siempre (20 s de espera) hacían que la salida tardara casi un minuto. None si no contesta."""
        for base, context in self._candidates():
            host = base.split("://", 1)[1]
            connection = (http.client.HTTPSConnection(host, timeout=timeout, context=context)
                          if base.startswith("https") else http.client.HTTPConnection(host, timeout=timeout))
            try:
                connection.request("GET", API_PREFIX + "/agent/state")
                response = connection.getresponse()
                if response.status == 200:
                    return json.loads(response.read() or b"{}")
            except (http.client.HTTPException, OSError, ValueError):
                continue
            finally:
                connection.close()
        return None

    def exit_everything(self, notify=None, sleep=time.sleep) -> dict:
        """Cierre ordenado del agente. No vuelve hasta saber cómo ha terminado:
        {"ok": True} solo cuando ya no queda ningún proceso del agente; si no, {"ok": False, "error": …} y NEXUS sigue
        funcionando como estaba. `notify(título, texto)` avisa si hay que esperar a una operación."""
        notify = notify or (lambda title, text: None)
        if not self.own_agent_pids():
            self.close_connections()
            return {"ok": True}
        reply = self.request("POST", "/agent/shutdown", {"confirm": True, "reason": "salir"})
        if not reply.get("ok"):
            sleep(2)
            if self.own_agent_pids():
                return {"ok": False, "error": self.t("El servicio de NEXUS no responde y no se ha podido cerrar. "
                                                     "NEXUS sigue abierto; inténtalo de nuevo en un momento.")}
            self.close_connections()
            return {"ok": True}
        self.close_connections()                  # el agente no espera a nuestras conexiones abiertas
        told, start = False, time.monotonic()
        quiet_since: float | None = None
        while True:
            if not self.own_agent_pids():
                self.close_connections()
                return {"ok": True}
            busy = (self._quick_state() or {}).get("busy")
            now = time.monotonic()
            if busy:
                quiet_since = None
                if not told:
                    told = True
                    notify(self.t("NEXUS está terminando una operación"),
                           self.t("{}. Se cerrará en cuanto acabe, sin dejar nada a medias.", busy))
                if now - start > self.EXIT_WAIT_BUSY:
                    self.request("POST", "/agent/shutdown/cancel", {})
                    return {"ok": False, "error": self.t(
                        "NEXUS no se ha cerrado porque sigue terminando una operación ({}). Sigue funcionando con "
                        "normalidad; vuelve a intentarlo en un momento.", busy)}
            else:
                quiet_since = quiet_since or now
                if now - quiet_since > self.EXIT_WAIT_PROCESS:
                    return {"ok": False, "error": self.t(
                        "El servicio de NEXUS se ha detenido por dentro pero su proceso no ha terminado. Vuelve a "
                        "abrir NEXUS para recuperarlo.")}
            sleep(0.5)
