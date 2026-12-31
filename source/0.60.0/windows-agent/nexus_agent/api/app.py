"""NEXUS Backend: API HTTP local del agente (versión v1)."""

from __future__ import annotations

from contextlib import asynccontextmanager

import json

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel

from nexus_agent import __version__, i18n
from nexus_agent.core import readonly
from nexus_agent.core.doctor import run_doctor
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules import build_registry

API_PREFIX = "/api/v1"


class Confirm(BaseModel):
    """Salir: hace falta confirmarlo."""
    confirm: bool = False
    reason: str = "salir"


class Autostart(BaseModel):
    enabled: bool


def create_app(registry: ModuleRegistry | None = None, secure: bool = False) -> FastAPI:
    """`secure=True` (lo que usa siempre el servidor real) exige autenticación de
    SECURITY CORE; sin él la app no comprueba nada y solo sirve para pruebas."""
    registry = registry or build_registry()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        for module in registry:
            module.start()
        yield
        for module in registry:
            module.stop()

    app = FastAPI(title="NEXUS Windows Agent", version=__version__, lifespan=lifespan)
    if secure:
        from nexus_agent.modules.security_core.auth import install_auth

        security = registry.get("security_core")
        install_auth(app, security.store, security.audit,
                     local_token=lambda: security.local_token, allowed_hosts=lambda: security.allowed_hosts)

    @app.middleware("http")
    async def read_only(request: Request, call_next):
        """Las lecturas solo leen: durante un GET nada escribe en un juego ni en la carpeta de datos."""
        if request.method not in readonly.SAFE_METHODS:
            return await call_next(request)
        with readonly.reading():
            return await call_next(request)

    @app.middleware("http")
    async def localize(request: Request, call_next):
        """Idioma de la respuesta. El cliente lo pide con la cabecera X-Nexus-Lang (o ?lang=);
        si no pide nada recibe español, como siempre. Solo cambian las frases: las claves y
        los identificadores (DETECTADO, SE_APLICARA…) son los mismos en todos los idiomas."""
        chosen = i18n.translator(request.headers.get(i18n.HEADER) or request.query_params.get("lang"))
        response = await call_next(request)
        if chosen is None or not response.headers.get("content-type", "").startswith("application/json"):
            return response
        body = b"".join([chunk async for chunk in response.body_iterator])
        try:
            body = json.dumps(chosen.localize(json.loads(body)), ensure_ascii=False).encode()
        except ValueError:
            pass
        headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
        headers["Content-Language"] = chosen.language
        return Response(content=body, status_code=response.status_code, headers=headers)

    @app.get(f"{API_PREFIX}/i18n")
    def languages() -> dict:
        """Idiomas en los que puede responder el agente y cómo pedirlos."""
        return {"default": i18n.SOURCE, "languages": i18n.languages(), "header": i18n.HEADER, "query": "lang"}

    @app.get(f"{API_PREFIX}/i18n/{{language}}/labels")
    def labels(language: str) -> dict:
        """Cómo mostrar en un idioma los identificadores de la API (que nunca cambian)."""
        chosen = i18n.translator(language)
        return {"language": chosen.language if chosen else i18n.SOURCE, "labels": chosen.labels if chosen else {}}

    @app.get(f"{API_PREFIX}/health")
    def health() -> dict:
        return {"status": "ok", "agent_version": __version__, "api": "v1"}

    # ---- cierre ordenado e inicio con Windows (permiso «admin»: solo este PC; un teléfono no puede)
    from nexus_agent.core import lifecycle

    def _confirmed(body: Confirm) -> None:
        if not body.confirm:
            raise HTTPException(400, "Hace falta confirm=true")

    @app.get(f"{API_PREFIX}/agent/state")
    def agent_state() -> dict:
        return {**lifecycle.current().status(), "version": __version__}

    @app.get(f"{API_PREFIX}/agent/history")
    def agent_history() -> list[dict]:
        return lifecycle.current().history()

    @app.post(f"{API_PREFIX}/agent/shutdown")
    def agent_shutdown(body: Confirm) -> dict:
        _confirmed(body)
        return lifecycle.current().request_stop(body.reason[:40] or "salir")

    @app.post(f"{API_PREFIX}/agent/shutdown/cancel")
    def agent_shutdown_cancel() -> dict:
        return lifecycle.current().cancel_stop()

    @app.post(f"{API_PREFIX}/agent/autostart")
    def agent_autostart(body: Autostart) -> dict:
        lifecycle.current().set_autostart(body.enabled)
        return lifecycle.current().status()

    @app.get(f"{API_PREFIX}/modules")
    def modules() -> list[dict]:
        return registry.snapshot()

    @app.get(f"{API_PREFIX}/doctor")
    def doctor() -> dict:
        return run_doctor()

    for module in registry:
        router = module.router()
        if router is not None:
            app.include_router(router, prefix=f"{API_PREFIX}/{module.id}", tags=[module.id])

    return app
