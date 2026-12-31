"""Seguimiento local. La elección del perfil no concede permiso para automatizarlo."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from nexus_agent.core import readonly
from . import adaptive, gameintel, quality, diagnosis, discovery, gpu_driver, guide, optimizer, scales, verifier


def now():
    return datetime.now(timezone.utc).isoformat()


def repeated(rows):
    """Picos aislados, pantallas de carga y juego en segundo plano no disparan acciones."""
    valid = verifier._playing(rows)[-24:]
    if len(valid) < verifier.MIN_SAMPLES:
        return False
    return sum(0 < (r.get("fps_1pct_low") or 0) < r["fps"] * .65 for r in valid) >= 3


def timing(row, live=False):
    if row.get("locked") or not (row.get("risk") or {}).get("may_apply", True):
        return "blocked"
    if row.get("method") == optimizer.MENU:
        return "manual"
    if row.get("status") == optimizer.MANUAL:
        return "read"
    if not row.get("changes"):
        return "unchanged"
    return "live" if live else "close"


def references(data, before):
    return data.get("initial") or before, data.get("accepted") or before


def compare(data, before, after):
    initial, last = references(data, before)
    # El límite se comprueba con datos sin redondear. Los bajones se comparan con
    # el estado inmediatamente anterior, no con el inicio de la serie.
    return verifier.evaluate_change(last, after, initial)


def accept(data, before, after):
    if not after.get("enough") or not after.get("fps_1pct_low_avg"):
        return
    if not data.get("initial"):
        data["initial"] = before if before.get("enough") and before.get("fps_1pct_low_avg") else after
    data["accepted"] = after


class Coach:
    def __init__(self, service, error):
        self.s = service
        self.error = error
        self.live_status = {}
        self.conflicts = set()
        self.seen = {}

    def _context(self, game, changes):
        pc = self.s._pc()
        display = {}
        if self.s._graphics:
            try:
                display = self.s._graphics._display() or {}
            except (OSError, ValueError, AttributeError):
                pass
        build = getattr(game, "version", None)
        if getattr(game, "launcher", "") == "steam" and getattr(game, "install_dir", None):
            build = (gameintel.steam_manifest(Path(game.install_dir)) or {}).get("buildid", build)
        return [pc[0] if pc else None, self.s._custom_target(game.id), self.s._target_enabled(game.id),
                str(getattr(game, "install_dir", "")), display.get("width"), display.get("height"),
                display.get("refresh_hz"), build, pc[1].get("driver_version") if pc else None]

    def _save(self, game, changes, data, message=None):
        changes["coach"] = data
        if message:
            data["message"] = message
            self.s._remember(changes, "Fluidez", [message])
        self.s._save_changes(game.id, changes)

    def _valid_live(self, game, row, goal):
        item = row.get("driver") or {}
        driver = self.s._gpu_drivers.get(item.get("vendor"))
        # La evidencia se incorpora en el adaptador probado, nunca desde la API,
        # una etiqueta del menú o la mera escritura de un perfil en el controlador.
        check = getattr(driver, "verified_live", None)
        return bool(check and driver.scope == gpu_driver.SESSION and goal != "ultra"
                    and not game.anticheat() and row.get("changes") and not row.get("locked")
                    and (row.get("risk") or {}).get("may_apply", True)
                    and check(game.id, item["key"], item["value"]))

    def present(self, game, plan, changes, goal):
        data = changes.get("coach") or {}
        mode = data.get("mode") or ("close" if plan.get("auto_follow") or plan.get("library_auto") else "suggest")
        available = []
        for row in plan.get("rows", []):
            row["timing"] = timing(row, self._valid_live(game, row, goal))
            if row["timing"] == "live":
                available.append(row["name"])
        trial = data.get("trial") or {}
        return {"mode": mode, "goal": data.get("goal", goal), "live": available,
                "status": data.get("status", "idle"), "message": data.get("message"),
                "current": self.live_status.get(game.id), "result": data.get("result"),
                "paused": bool(data.get("paused")),
                "baseline": data.get("initial"), "accepted": data.get("accepted"),
                "sessions": trial.get("sessions", 0), "can_undo": bool(trial.get("items")) and not trial.get("mixed"),
                "trial": trial.get("name"), "select": bool(data.get("select")),
                "measuring": data.get("measuring", False), "measured": data.get("measured")}

    def _cancel(self, game, c, data, message):
        trial = data.pop("trial", None)
        if trial and trial.get("managed"):
            c["batch"] = None
        for key in ("initial", "accepted", "measured", "result", "select", "measuring"):
            data.pop(key, None)
        data.update(status="cancelled", since=now())
        self._save(game, c, data, message)

    def command(self, game_id, action, goal):
        s = self.s
        with s._lock:
            game = s._game(game_id)
            if readonly.active():
                raise self.error("Solo lectura")
            c = s._changes(game.id)
            data = c.get("coach") or {}
            if action in ("suggest", "close", "live"):
                previous = data.get("paused") or data.get("mode")
                if action != "suggest" and (c.get("experiment") or s._guide_active(c)):
                    raise self.error("Ya hay una prueba en curso.")
                data.pop("paused", None)
                data.update(mode=action, goal=goal)
                if not previous and not data.get("trial"):
                    data.setdefault("since", s._session_floor.get(game.id, ""))
                # La preferencia explícita prevalece sobre el seguimiento de biblioteca.
                c["auto_follow"] = False
                self.live_status.pop(game.id, None)
                if action == "suggest" or previous == "live" and action != "live":
                    if data.get("trial") and data["trial"].get("automatic"):
                        self._cancel(game, c, data, "Seguimiento detenido. Se respetan los ajustes actuales.")
                    if previous == "live" and (s._session() or {}).get("game_id") == game.id:
                        s.session_end(game.id, "permiso retirado")
                        c = s._changes(game.id)
                self._save(game, c, data, None if data.get("trial") or data.get("result") else
                           {"suggest": "Solo recomendar", "close": "Automático al cerrar",
                            "live": "Automático en tiempo real"}[action])
            elif action == "measure":
                if data.get("trial") or c.get("experiment") or s._guide_active(c) or c.get("batch"):
                    raise self.error("Ya hay una prueba en curso.")
                data.update(measuring=True, status="measuring", since=now(), goal=goal)
                data.pop("result", None)
                self._save(game, c, data, "Midiendo la configuración actual")
            else:
                trial = data.get("trial")
                if not trial or not data.get("select"):
                    raise self.error("No hay una decisión pendiente.")
                if game.id in s.library.running():
                    raise self.error("Cierra el juego antes de decidir.")
                if not self._intact(game, trial):
                    self._cancel(game, c, data, "Cambió la configuración. Se conserva tu elección.")
                elif action == "undo":
                    self._restore(game, c, data, trial)
                elif action == "keep":
                    result = data.get("result") or {}
                    if result.get("state") not in ("pending", "baseline") and s.profiles.enabled():
                        accept(data, trial["before"], result.get("after") or {})
                    else:
                        data.pop("accepted", None)
                        data.pop("initial", None)
                    data.update(status="chosen", select=False)
                    data.pop("trial", None)
                    self._save(game, c, data, "Conservado por elección del jugador")
                else:
                    raise self.error("Acción desconocida")
            return {"ok": True}

    def _intact(self, game, trial):
        for item in trial.get("items", []):
            path = Path(item["path"])
            try:
                if (not self.s._locations.is_user_path(path) or discovery.linked(path)
                        or verifier.read_value(path, item["section"], item["key"]) != item["target"]):
                    return False
            except (OSError, ValueError, verifier.VerifyError):
                return False
        return True

    def _restore(self, game, changes, data, trial):
        s = self.s
        if not trial.get("items") or trial.get("mixed"):
            raise self.error("Usa Restaurar ajustes para revisar el perfil completo.")
        if game.anticheat() and not s.file_writes_allowed(game.id):
            raise self.error("Falta permiso para restaurar el archivo.")
        # Restauración por clave. Releer antes de cada escritura, incluido un reintento.
        while trial["items"]:
            item = trial["items"][-1]
            path, key = Path(item["path"]), item["key"]
            if (game.id in s.library.running() or s.is_locked_key(game.id, key)
                    or not self._intact(game, trial)):
                raise self.error("No se puede restaurar sin afectar a otros cambios.")
            try:
                s._write_one(path, item["section"], key, item["before"], s._backup_for(game.id, path, changes))
                if verifier.read_value(path, item["section"], key) != item["before"]:
                    raise self.error("No se pudo comprobar la restauración.")
            except (ValueError, OSError, verifier.VerifyError) as exc:
                raise self.error(str(exc)) from exc
            ident = s._written_key(key, str(path), item["section"])
            if ident in changes.get("coach_files", {}):
                changes["coach_files"][ident]["target"] = item["before"]
            trial["items"].pop()
            s._note_written(changes, str(path), item["section"], key, item["before"])
            self._save(game, changes, data)
        data.update(status="restored", select=False)
        data.pop("trial", None)
        self._save(game, changes, data, "Se restauraron los ajustes de la prueba.")

    def restore_keys(self, game, path, backup):
        """Una copia antigua no debe borrar las ediciones que el jugador hizo después."""
        changes = self.s._changes(game.id)
        tracked = [x for x in changes.get("coach_files", {}).values() if Path(x["path"]) == path]
        if not tracked:
            return False
        if not self.s._locations.is_user_path(path) or discovery.linked(path) or discovery.linked(backup):
            raise OSError("No se puede restaurar sin afectar a otros cambios.")
        for item in tracked:
            key, section = item["key"], item["section"]
            try:
                current = verifier.read_value(path, section, key)
                if current != item["target"] or self.s.is_locked_key(game.id, key):
                    continue
                before = item.get("before")
                if before is None:
                    before = verifier.read_value(backup, section, key)
                if before is None or before == current:
                    continue
                if self.s._running(game.id) or verifier.read_value(path, section, key) != current:
                    raise OSError("No se puede restaurar sin afectar a otros cambios.")
                self.s._write_one(path, section, key, before, backup)
                if verifier.read_value(path, section, key) != before:
                    raise OSError("No se pudo comprobar la restauración.")
            except (ValueError, verifier.VerifyError) as exc:
                raise OSError(str(exc)) from exc
        return True

    def begin(self, game, c, before, items, name, automatic=False, since=None, transient=False, mixed=False):
        data = c.get("coach") or {}
        context = self._context(game, c)
        if data.get("context") != context:
            for k in ("initial", "accepted", "measured", "result"):
                data.pop(k, None)
        if not self.s.profiles.enabled():
            data.pop("initial", None)
            data.pop("accepted", None)
        for item in items:
            ident = self.s._written_key(item["key"], item["path"], item["section"])
            ledger = c.setdefault("coach_files", {})
            prior = ledger.get(ident) or {}
            # Si el usuario retocó la opción entre pruebas, su valor sustituye al original.
            record = dict(item)
            if prior and item.get("before") == prior.get("target"):
                record["before"] = prior["before"]
            ledger[ident] = record
        stamp = since or now()
        trial = {"name": name, "items": items, "mixed": mixed, "at": stamp, "seen": stamp, "before": before,
                 "sessions": 0, "automatic": automatic, "managed": True, "transient": transient}
        data.update(trial=trial, context=context, status="testing", select=False, measuring=False)
        data.pop("measured", None)
        data.pop("result", None)
        if c.get("batch"):
            c["batch"]["managed"] = True
        self._save(game, c, data, "En prueba" if before.get("enough") else "Sin comparación previa")

    def once(self, game_id, goal):
        s = self.s
        with s._lock:
            game = s._game(game_id)
            c = s._changes(game.id)
            if game.id in s.library.running() or (c.get("coach") or {}).get("trial") or c.get("batch"):
                raise self.error("Hay una partida o una prueba en curso.")
            data = c.get("coach") or {}
            before = verifier.fps_stats(s._history(game.id)[-120:])
            if data.get("context") == self._context(game, c):
                before = data.get("accepted") or data.get("measured") or before
            elif data.get("context"):
                before = verifier.fps_stats([])
            stamp = now()
            plan = s.optimize_apply(game.id, goal)
            c = s._changes(game.id)
            batch = c.get("batch") or {}
            if plan["applied"]:
                self.begin(game, c, before, batch.get("items", []) if batch.get("written_at","") >= stamp else [],
                           plan["mode_name"], since=stamp, mixed=bool(plan.get("mixed_changes")))
                plan["coach"] = self.present(game, plan, c, goal)
            return plan


    def _notify(self, game, c, data, message):
        self._save(game, c, data, message)
        self.s._push_event(game, [message])

    def _finish(self, game, changes, data, rows):
        s, trial = self.s, data["trial"]
        if data.get("select"):
            return
        if (game.id in self.conflicts or data.get("context") != self._context(game, changes)
                or not self._intact(game, trial)):
            self._cancel(game, changes, data, "Cambió la configuración. Se conserva tu elección.")
            return
        # Una partida sin datos de FPS también cuenta, pero no un segundo
        # aviso del mismo cierre ni una consulta de la ficha.
        stamp = max(s._session_floor.get(game.id, ""), rows[-1]["ts"] if rows else "")
        if stamp <= trial["seen"]:
            return
        trial["seen"] = stamp
        trial["sessions"] += 1
        before = trial["before"]
        # Do not splice two disjoint sessions into one artificial successful run.
        trial.setdefault("previous_seen", trial["at"])
        after = verifier.fps_stats([r for r in rows if r["ts"] > trial["previous_seen"]])
        trial["previous_seen"] = stamp
        result = compare(data, before, after)
        if (not before.get("fps_1pct_low_avg") and not data.get("accepted")):
            result.update(state="baseline", message="Sin comparación previa", positive=False)
        data["result"] = result
        state = result["state"]
        if state == "baseline" and (not after.get("comparable") or not verifier.fluency.complete(after)):
            state = "pending"
            result["state"] = state
        if state == "pending" and trial["sessions"] < 2 and not trial["transient"]:
            data["status"] = "testing"
            self._notify(game, changes, data, "Faltan mediciones. Seguiremos en la próxima partida.")
            return
        if (changes.get("batch") or {}).get("managed"):
            batch = changes.pop("batch")
            changes["last_batch"] = {"state": "CONCLUIDO", "kept": [i["key"] for i in trial["items"]],
                                     "lost": [], "mode": batch["mode"], "mode_name": batch["mode_name"],
                                     "checked_at": now(), "fps_before": before.get("fps_avg"),
                                     "fps_after": after.get("fps_avg"), "fps_delta": result.get("fps_delta"),
                                     "result_verified": bool(trial["items"]) and result["positive"],
                                     "effect": result["message"], "message": result["message"]}
        message = result["message"]
        if trial["transient"]:
            # El controlador ya ha terminado su sesión. Nunca usar una segunda
            # partida con el estado global restaurado como si tuviera el mismo cambio.
            data["status"] = "session"
            data.pop("trial", None)
        elif state in ("keep", "baseline") and after.get("enough"):
            if s.profiles.enabled():
                accept(data, before, after)
            data.pop("trial", None)
            data["status"] = state
        else:
            data.update(status="review", select=True)
            if state == "pending":
                message = "Dos partidas sin un resultado claro. Elige conservar o restaurar."
        if s.profiles.enabled() and state not in ("baseline", "pending") and not trial["transient"]:
            if not trial.get("mixed") and len(trial["items"]) == 1 and result.get("low_delta") is not None:
                item = trial["items"][0]
                s._learn_test(game, {**item, "file": item["path"], "name": trial["name"],
                              "fps_before": before.get("fps_avg"), "fps_after": after["fps_avg"],
                              "low_before": before.get("fps_1pct_low_avg"), "low_after": after["fps_1pct_low_avg"]},
                              {**result, "decision": adaptive.KEEP if result["positive"] else adaptive.REVERT,
                               "warnings": [] if result["positive"] else [message], "reasons": [message]},
                              result["positive"], source="coach")
            data["outcomes"] = (data.get("outcomes", []) + [
                {"name": trial["name"], "state": state, "when": now(),
                 "group": bool(trial.get("mixed") or len(trial["items"]) != 1),
                 "settings": [] if trial.get("mixed") or len(trial["items"]) != 1 else
                    [[x["key"], x["target"]] for x in trial["items"]]}])[-32:]
        data["since"] = trial["seen"]
        self._notify(game, changes, data, message)

    def closed(self, game, changes):
        """Solo desde el observador de cierre. No se ejecuta al abrir una ficha."""
        s = self.s
        data = changes.get("coach") or {}
        if readonly.active() or game.id in s.library.running():
            return False
        if not data:
            # En una instalación nueva, avisar al salir sin alterar los permisos heredados.
            if (game.id in s._session_floor and game.id not in self.conflicts
                    and "auto_follow" not in changes and not s.library_auto()["enabled"]
                    and not s._unsettled(game.id)):
                problem = self._problem([r for r in s._history(game.id) if r["ts"] > s._session_floor[game.id]])
                if problem:
                    self._notify(game, changes, {}, problem["message"])
            return False
        if changes.get("experiment") or s._guide_active(changes):
            return False
        trial = data.get("trial")
        self.live_status.pop(game.id, None)
        history = s._history(game.id)
        if trial:
            self._finish(game, changes, data, [x for x in history if x["ts"] > trial["at"]])
            return True
        if changes.get("batch") or data.get("paused") and not data.get("measuring"):
            return False
        if not data.get("mode") and not data.get("measuring") and (
                changes.get("auto_follow") or (changes.get("auto_follow") is not False and s.library_auto()["enabled"])):
            return False
        floor = max(data.get("since", ""), s._session_floor.get(game.id, "") if not data.get("measuring") else "")
        rows = [x for x in history if x["ts"] > floor]
        if game.id in self.conflicts or not rows:
            return True
        stats = verifier.fps_stats(rows[-120:])
        context = self._context(game, changes)
        if data.get("context") != context:
            for k in ("initial", "accepted", "measured", "result", "outcomes"):
                data.pop(k, None)
            data["context"] = context
        if data.get("measuring"):
            if s.profiles.enabled():
                data["measured"] = stats
            if not stats.get("comparable") or not verifier.fluency.complete(stats):
                self._save(game, changes, data, "Faltan mediciones para la referencia")
                return True
            data.update(status="ready", measuring=False, since=rows[-1]["ts"])
            if s.profiles.enabled():
                accept(data, stats, stats)
            self._notify(game, changes, data, "Referencia lista. Ya puedes revisar las propuestas.")
            return True
        data["since"] = rows[-1]["ts"]
        if data.get("status") == "restored" and stats.get("comparable") and verifier.fluency.complete(stats):
            data.update(status="ready")
            if s.profiles.enabled():
                accept(data, stats, stats)
        problem = self._problem(rows)
        if (data.get("mode") in ("close", "live") and changes.get("coach_files")
                and stats["enough"] and stats.get("comparable") and not data.get("select")):
            target = s._custom_target(game.id) or context[6]
            spare = not problem and quality.headroom(rows, target)
            self._save(game, changes, data)
            if self._try_file(game, data, stats, {"gpu": False}, recover=True, spare=spare):
                return True
        if not problem:
            self._save(game, changes, data)
            return True
        if data.get("mode") in ("close", "live") and stats.get("comparable") and verifier.fluency.complete(stats):
            # Persistir primero el cierre. Un reintento no puede iniciar el mismo cambio dos veces.
            self._save(game, changes, data)
            if self._try_file(game, data, stats, problem):
                return True
        self._notify(game, s._changes(game.id), data, problem["message"])
        return True

    @staticmethod
    def _problem(rows):
        if not repeated(rows):
            return None
        evidence = diagnosis.diagnose(rows[-120:])
        if not evidence.get("available"):
            return None
        gpu = (evidence.get("limited_by") == "tarjeta gráfica"
               and (evidence.get("ram_percent") or 0) < 90
               and (evidence.get("vram_percent") or 0) < 92
               and (evidence.get("gpu_temperature_c") or 0) < 83)
        return {"gpu": gpu, "message": ("Bajones repetidos con la GPU al límite. Revisa las sombras."
                if gpu else "Bajones repetidos. Revisa el diagnóstico antes de bajar la calidad.")}

    def _try_file(self, game, data, stats, problem, *, recover=False, spare=False):
        """Una acción por vez, del mismo plan mostrado en Configurar."""
        if not recover and (not problem["gpu"] or data.get("goal") == "ultra"):
            return False
        s = self.s
        plan = s.optimize_plan(game.id, data.get("goal", "auto"))
        if plan["running"] or (game.anticheat() and not plan.get("anticheat_authorized")):
            return False
        candidates = [] if recover else list(plan["rows"])
        settings = s.report(game.id).get("settings") or []
        changes = s._changes(game.id)
        if not any(r.get("file") and r["timing"] == "close" for r in candidates):
            steps, _ = guide.scale_steps(settings, limit=None, scoped=True, upward=recover)
            for step in steps:
                if step.get("scale_source") == scales.MENU or sum(
                        v["key"] == step["key"] and v["file"] == step["file"] for v in settings) != 1:
                    continue
                candidates.append({"changes": True, "name": step["name"], "timing": "close",
                                   "file": {**step, "path": step["file"]}})
        for row in candidates:
            item = row.get("file")
            if (not item or row["timing"] != "close" or not row["changes"]
                    or item.get("format") in ("gvas", "registro") or item.get("before") is None
                    or not any(k in item["key"].lower() for k in ("shadow", "effect", "reflection", "postprocess"))
                    or s.is_locked_key(game.id, item["key"])):
                continue
            path = Path(item["path"])
            ident = s._written_key(item["key"], str(path), item["section"])
            owned = changes.get("coach_files", {}).get(ident)
            if (recover and not owned) or (owned and owned["target"] != item["before"]):
                continue
            matches = [x for x in settings if s._written_key(x["key"], x["file"], x["section"]) == ident]
            if len(matches) != 1 or matches[0].get("value") != item["before"]:
                continue
            scale = matches[0].get("scale")
            base = quality.original(changes, ident, item["before"])
            value = quality.next_value(scale, base, item["before"], data.get("goal", "auto"),
                                       recover=recover, spare=spare)
            if value is None or (not recover and (row.get("risk") or {}).get("may_apply") is False):
                continue
            item = {**item, "target": value}
            if s.profiles.enabled() and any([item["key"], value] in outcome.get("settings", [])
                   and outcome["state"] in ("flat", "restore", "review") for outcome in data.get("outcomes", [])):
                continue
            if (not s._locations.is_user_path(path) or discovery.linked(path)
                    or verifier.read_value(path, item["section"], item["key"]) != item["before"]):
                continue
            if game.id in s.library.running():
                return False
            # start_experiment revalida el catálogo, la escala, el permiso y la copia.
            try:
                s.start_experiment(game.id, item["key"], item["target"], file=str(path), section=item["section"])
            except self.error:
                continue
            c = s._changes(game.id)
            exp = c.pop("experiment", None)
            if not exp:
                return False
            if exp.get("before") is not None:
                item = {**item, "before": exp["before"]}
            s._note_written(c, str(path), item["section"], item["key"], item["target"], base)
            if recover:
                c["coach_files"][ident]["target"] = item["target"]
                data.update(status="restored", since=max(data.get("since",""), exp["written_at"]))
                data.pop("result", None)
                data.pop("accepted", None)
                self._notify(game, c, data, "Se recuperó un nivel de calidad. Se medirá en la próxima partida.")
                return True
            self.begin(game, c, stats, [item], row["name"], automatic=True, since=exp["written_at"])
            s._push_event(game, ["En prueba", row["name"]])
            return True
        return False

    def watching(self, ids):
        """Observa sin tocar la ventana. Solo el adaptador del controlador puede certificar una acción en vivo."""
        if readonly.active():
            return
        if len(ids) > 1:
            self.conflicts.update(ids)
        s = self.s
        for gid in ids:
            with s._lock:
                c = s._changes(gid)
                data = c.get("coach") or {}
                if not data or data.get("paused") or data.get("trial") or data.get("measuring") or s._guide_active(c) or c.get("experiment") or c.get("batch"):
                    continue
                if gid in self.conflicts:
                    self.live_status[gid] = "Hay dos juegos abiertos. Prueba en pausa."
                    continue
                rows = [r for r in s._history(gid) if r["ts"] > s._session_floor.get(gid, "")]
                if not rows or rows[-1]["ts"] == self.seen.get(gid):
                    continue
                self.seen[gid] = rows[-1]["ts"]
                problem = self._problem(rows)
                if not problem:
                    self.live_status.pop(gid, None)
                    continue
                self.live_status[gid] = problem["message"]
                if data.get("mode") != "live" or not problem["gpu"] or s._session():
                    continue
                game = s._game(gid)
                plan = s.optimize_plan(gid, data["goal"])
                for row in plan["rows"]:
                    if row.get("timing") != "live" or set(s.library.running()) != {gid}:
                        continue
                    item = row["driver"]
                    driver = s._gpu_drivers[item["vendor"]]
                    if s._gpu_choice()["vendor"] != driver.vendor or c.get("gpu_driver", {}).get(driver.vendor):
                        continue
                    stamp = now()
                    op = s._session_start(gid, driver, {item["key"]: item["value"]}, c, False)
                    if op["active"] and item["key"] in op["applied"] and not op["problems"]:
                        # El propietario del perfil compartido es único durante la sesión.
                        # Conservar la imagen posterior para distinguir un ajuste manual posterior.
                        try:
                            expected = driver.begin([])
                        except gpu_driver.DriverError:
                            s.session_end(gid, "error")
                            return
                        c["live_expected"] = expected

                        self.begin(game, c, verifier.fps_stats(rows[-120:]), [], row["name"],
                                   automatic=True, since=stamp, transient=True)
                        self.live_status[gid] = "Cambio temporal en prueba"
                    break

