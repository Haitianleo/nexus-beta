"""CLI del agente: python -m nexus_agent {doctor|modules|serve|pair|devices|detect-configs}."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from pathlib import Path


def _local_request(settings, identity, method: str, path: str, body: dict | None = None):
    """Llama al agente en marcha por loopback, verificando su propio certificado."""
    import ssl
    import urllib.error
    import urllib.request

    from nexus_agent.core import local

    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    token = local.read(settings.data_dir) if method not in local.SAFE_METHODS else None
    if token:                                # lo que cambia algo lleva el token local de este PC
        headers[local.HEADER] = token
    attempts = [
        (f"https://127.0.0.1:{settings.port}", ssl.create_default_context(cafile=str(identity.cert_file))),
        (f"http://127.0.0.1:{settings.port}", None),
    ]
    last_error: Exception | None = None
    for base, context in attempts:
        request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10, context=context) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raise SystemExit(f"El agente respondió {exc.code}: {exc.read().decode(errors='replace')}")
        except (urllib.error.URLError, OSError) as exc:
            last_error = exc
    raise SystemExit(
        f"No se pudo contactar con el agente en el puerto {settings.port} ({last_error}). "
        "Inícialo antes con: python -m nexus_agent serve --remote"
    )


def _serve(remote: bool, at_logon: bool = False) -> int:
    import uvicorn

    from nexus_agent.api.app import create_app
    from nexus_agent.core.audit import AuditLog
    from nexus_agent.core.config import Settings
    from nexus_agent.modules import build_registry

    from nexus_agent.core import lifecycle

    settings = Settings.from_env()
    life = lifecycle.configure(settings.data_dir)
    audit = AuditLog(settings.audit_log_path)
    if at_logon and not life.autostart():
        # La persona quitó «Iniciar con Windows»: la tarea de inicio de sesión arranca y el agente sale sin más.
        life.event("start.skipped", why="inicio con Windows desactivado")
        audit.record("agent", "serve.skipped", reason="autostart off")
        return 0
    last = (life.history() or [{}])[-1].get("action")
    if last and last not in ("stopped", "start.skipped"):
        life.event("recovered", previous=last)      # la vez anterior no se cerró de forma ordenada
    registry = build_registry()
    security = registry.get("security_core")
    app = create_app(registry, secure=True)  # la autenticación está siempre activa
    security.local_token                     # el archivo del token local existe antes de atender a nadie
    try:                                     # y el certificado: consultarlo (GET) ya no lo crea
        security.identity()
    except Exception as exc:
        audit.record("agent", "identity.error", reason=str(exc)[:200])
    try:                                     # el cierre ordenado espera a lo que esté escribiendo
        life.busy = registry.get("game_config").service.current_operation
    except (KeyError, AttributeError):
        pass
    life.event("started", mode="remote" if remote else "local")

    if not remote:
        audit.record("agent", "serve.start", mode="local", host=settings.host, port=settings.port)
        # timeout_graceful_shutdown: al salir ya no hay nada escribiendo (se esperó antes); una conexión abierta
        # de la ventana no hace esperar más de 3 s
        server = uvicorn.Server(uvicorn.Config(app, host=settings.host, port=settings.port,
                                               timeout_graceful_shutdown=3))
        life.server = server
        server.run()
        life.event("stopped", reason=life.stop_reason or "fin del proceso")
        audit.record("agent", "serve.stop", reason=life.stop_reason or "fin del proceso")
        return 0

    from nexus_agent.modules.security_core import network

    identity = security.identity()
    security.remote_enabled = True
    addresses = network.bind_addresses()
    security.allowed_hosts = frozenset(addresses)      # lo que el teléfono puede poner como destino
    sockets = []
    for address in addresses:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind((address, settings.port))
        sockets.append(sock)
    audit.record("agent", "serve.start", mode="remote", addresses=addresses, port=settings.port)
    print("NEXUS escucha (HTTPS) en: " + ", ".join(f"{a}:{settings.port}" for a in addresses))
    print(f"Huella SHA-256 del certificado: {identity.fingerprint}")
    config = uvicorn.Config(
        app,
        ssl_certfile=str(identity.cert_file),
        ssl_keyfile=str(identity.key_file),
        ssl_keyfile_password=identity.key_password,
        timeout_graceful_shutdown=3,
    )
    server = uvicorn.Server(config)
    life.server = server
    server.run(sockets=sockets)
    life.event("stopped", reason=life.stop_reason or "fin del proceso")
    audit.record("agent", "serve.stop", reason=life.stop_reason or "fin del proceso")
    return 0


def _pair(scopes: list[str] | None) -> int:
    import segno

    from nexus_agent.core.config import Settings
    from nexus_agent.modules.security_core import MODULE as security

    settings = Settings.from_env()
    result = _local_request(settings, security.identity(), "POST",
                            "/api/v1/security_core/pairing/start", {"scopes": scopes})
    svg_path = settings.data_dir / "security" / "pairing-qr.svg"
    svg_path.write_text(result["qr_svg"], encoding="utf-8")
    segno.make(result["qr_payload"], error="m").terminal(compact=True)
    print(f"Escanea el QR desde la app NEXUS del iPhone (caduca en "
          f"{int(result['expires_in_seconds'])} s, un solo uso).")
    print(f"Permisos que recibirá: {', '.join(result['scopes'])}")
    print(f"También guardado como imagen en: {svg_path}")
    if not result["remote_enabled"]:
        print("AVISO: el agente está en modo local; el iPhone no podrá conectar. "
              "Reinícialo con: python -m nexus_agent serve --remote")
    return 0


def _detect_configs(rescan: bool, as_json: bool, trace: str | None) -> int:
    """Tabla del detector de configuraciones para todos los juegos instalados. Solo lee los juegos."""
    from nexus_agent.core.config import Settings
    from nexus_agent.modules.game_center.library import GameLibrary, default_scanners
    from nexus_agent.modules.game_config import detector

    settings = Settings.from_env()
    # Los mismos lanzadores que usa el agente: la lista sale de una sola fábrica.
    games = GameLibrary(default_scanners(settings.data_dir / "covers", settings.data_dir)).games()
    found = detector.Detector(settings.data_dir)
    rows = found.scan_all(games, rescan=rescan)
    if as_json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    else:
        print(detector.format_table(rows))
        print(f"\nRegistro detallado: {settings.data_dir / 'logs' / 'config-detector.log'}")
    for game in games:
        if trace and trace.lower() in (game.id.lower(), game.name.lower(), "all", "todos"):
            print(f"\n== {game.name} ({game.id})")
            print("\n".join(found.trace(game.id)["lines"]))
    return 0


def restore_report(rows: list[dict]) -> list[str]:
    """Las líneas que el desinstalador copia al registro de instalación: una por juego."""
    lines = []
    for row in rows:
        if row["open"]:
            lines.append(f"Juegos: {row['name']}: ABIERTO, no se ha tocado. Sus copias siguen en la carpeta de datos.")
            continue
        if row["restored"]:
            lines.append(f"Juegos: {row['name']}: restaurado ({', '.join(row['restored'])})")
        for problem in row["problems"]:
            lines.append(f"Juegos: {row['name']}: PROBLEMA: {problem}")
        if not row["restored"] and not row["problems"]:
            lines.append(f"Juegos: {row['name']}: no había nada que restaurar")
    if not rows:
        lines.append("Juegos: NEXUS no había cambiado nada en ningún juego")
    return lines


def _restore_games(report: str | None) -> int:
    """Desinstalar: «Restaurar todo» en cada juego, sin el agente en marcha. Nunca falla hacia fuera:
    lo que no se pudo queda escrito en el informe y la desinstalación sigue."""
    try:
        from nexus_agent.modules.game_config import MODULE as game_config

        lines = restore_report(game_config.service.restore_all())
    except Exception as exc:
        lines = [f"Juegos: PROBLEMA: no se pudo restaurar ({type(exc).__name__}: {exc})"]
    lines.append("Juegos: fin")
    text = "\n".join(lines) + "\n"
    if report:
        try:
            path = Path(report)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(path)                    # el desinstalador espera a que el archivo exista: aparece entero
        except OSError:
            pass
    else:
        print(text, end="")
    return 0


def _log_to_file_when_windowless() -> None:
    """El agente instalado no tiene consola: su salida va a un archivo de registro."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    from nexus_agent.core.config import Settings

    log = Settings.from_env().data_dir / "logs" / "agent.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists() and log.stat().st_size > 2_000_000:
        log.replace(log.with_suffix(".log.1"))
    stream = open(log, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = stream


def main(argv: list[str] | None = None) -> int:
    _log_to_file_when_windowless()
    parser = argparse.ArgumentParser(prog="nexus-agent", description="NEXUS Windows Agent")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Diagnóstico real del entorno (JSON)")
    sub.add_parser("modules", help="Estado de los módulos")
    serve = sub.add_parser("serve", help="Inicia la API (por defecto solo en 127.0.0.1)")
    serve.add_argument("--remote", action="store_true",
                       help="Escucha también en la LAN y Tailscale, con HTTPS")
    serve.add_argument("--no-phone", action="store_true",
                       help="Sin funciones del teléfono: no arranca la transmisión ni el acceso remoto (la Beta)")
    serve.add_argument("--at-logon", action="store_true",
                       help="Lo pasa la tarea de inicio de sesión: si la persona quitó «Iniciar con Windows», no arranca")
    pair = sub.add_parser("pair", help="Genera el QR para emparejar un dispositivo")
    pair.add_argument("--scopes", nargs="+", help="Permisos a conceder (por defecto, los básicos)")
    sub.add_parser("devices", help="Lista los dispositivos emparejados")
    detect = sub.add_parser("detect-configs",
                            help="Escanea todos los juegos con el detector de configuraciones (solo lee)")
    detect.add_argument("--rescan", action="store_true", help="Busca de nuevo sin usar la caché")
    detect.add_argument("--json", action="store_true", help="Salida en JSON")
    detect.add_argument("--trace", metavar="JUEGO", help="Muestra la traza de un juego (id, nombre o «todos»)")
    restore = sub.add_parser("restore-games",
                             help="Devuelve todos los juegos a como estaban (lo usa el desinstalador)")
    restore.add_argument("--report", metavar="ARCHIVO", help="Escribe el resultado en ese archivo")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.command == "doctor":
        from nexus_agent.core.doctor import run_doctor

        print(json.dumps(run_doctor(), indent=2, ensure_ascii=False))
    elif args.command == "modules":
        from nexus_agent.modules import build_registry

        for m in build_registry().snapshot():
            print(f"[{m['state']:<11}] ETAPA {m['stage']}  {m['name']} - {m['detail']}")
    elif args.command == "serve":
        if args.no_phone:
            from nexus_agent.core import phone

            os.environ[phone.ENV] = "1"
        return _serve(args.remote and not args.no_phone, at_logon=args.at_logon)
    elif args.command == "pair":
        return _pair(args.scopes)
    elif args.command == "devices":
        from nexus_agent.modules.security_core import MODULE as security

        for d in security.store.list():
            print(f"{d['id']}  {d['name']:<24} {', '.join(d['scopes'])}  ({d['paired_at']})")
    elif args.command == "detect-configs":
        return _detect_configs(args.rescan, args.json, args.trace)
    elif args.command == "restore-games":
        return _restore_games(args.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
