"""Autenticación y autorización de cada petición a la API.

- Red no permitida (Internet pública): 403 siempre.
- Cabecera Origin (la ponen los navegadores): 403 siempre. Una página web no puede dar órdenes a NEXUS.
- Cabecera Host: solo 127.0.0.1, localhost y, en modo remoto, las direcciones en las que escucha el agente.
- Loopback: es el propio usuario del PC; leer no pide nada, cambiar algo exige el token local (`core/local.py`).
- LAN / Tailscale: token de dispositivo emparejado y permiso de la ruta.
- Las acciones remotas que cambian algo quedan en el registro de operaciones.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from nexus_agent.core.audit import AuditLog

from nexus_agent.core import local
from .devices import DeviceStore
from .policy import PUBLIC, classify_address, required_scope


def _deny(status: int, detail: str) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


def install_auth(app: FastAPI, store: DeviceStore, audit: AuditLog, local_token, allowed_hosts) -> None:
    """`local_token()` devuelve el token local de este PC; `allowed_hosts()`, las direcciones de red que valen
    como Host además de 127.0.0.1 y localhost (vacío si el agente solo escucha en este PC)."""

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        host = request.client.host if request.client else ""
        network = classify_address(host)
        path, method = request.url.path, request.method
        if network is None:
            audit.record("security_core", "request.rejected", outcome="red_no_permitida",
                         remote=host, path=path)
            return _deny(403, "Origen no permitido")
        if request.headers.get("origin") is not None:
            audit.record("security_core", "request.rejected", outcome="navegador",
                         remote=host, path=path, origin=request.headers["origin"][:120])
            return _deny(403, "NEXUS no acepta peticiones de páginas web")
        if not local.host_allowed(request.headers.get("host"), allowed_hosts()):
            audit.record("security_core", "request.rejected", outcome="host_no_permitido",
                         remote=host, path=path, host=(request.headers.get("host") or "")[:120])
            return _deny(403, "Dirección de destino no permitida")

        scope = required_scope(method, path)
        if network == "loopback":
            if (method not in local.SAFE_METHODS and scope != PUBLIC
                    and not local.matches(local_token(), request.headers.get(local.HEADER))):
                audit.record("security_core", "request.rejected", outcome="sin_token_local",
                             remote=host, path=path, method=method)
                return _deny(401, "Falta el token local de este PC o no es válido")
            request.state.principal = {"id": "local", "name": "Usuario del PC", "scopes": ["*"]}
            return await call_next(request)

        if scope == PUBLIC:
            request.state.principal = None
            return await call_next(request)

        header = request.headers.get("authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        device = store.authenticate(token) if token else None
        if device is None:
            audit.record("security_core", "request.rejected", outcome="sin_credenciales",
                         remote=host, path=path)
            return _deny(401, "Dispositivo no emparejado o token no válido")
        if scope not in device["scopes"]:
            audit.record(device["id"], "request.rejected", outcome="sin_permiso",
                         remote=host, path=path, required=scope)
            return _deny(403, f"Este dispositivo no tiene el permiso '{scope}'")

        request.state.principal = device
        response = await call_next(request)
        if method != "GET":
            audit.record(device["id"], "request", device=device["name"], remote=host,
                         method=method, path=path, status=response.status_code)
        return response
