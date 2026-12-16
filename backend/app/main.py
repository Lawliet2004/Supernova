"""Application factory. Run with: ``uvicorn app.main:app``."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import Scope

from app.agent.llm import LLMError
from app.api import api, public
from app.auth import require_user
from app.config import Settings, get_settings
from app.db import Database
from app.logging_setup import configure_logging, log
from app.phone_api import phone_public, phone_settings
from app.security import (
    RateLimiter,
    RequestAdmissionMiddleware,
    SecurityHeadersMiddleware,
    build_csp,
    rate_limit,
)
from app.services import Services, build_registry

logger = logging.getLogger("jarvis")
BACKEND_DIR = Path(__file__).resolve().parents[1]

# Routes that cost money or reach third parties. GET /api/tools (listing) is not included.
COSTLY_PATHS = ("/api/chat", "/api/voice/", "/api/tools/", "/api/security/")


class SPAStaticFiles(StaticFiles):
    """Serves the built UI. Unknown extension-less paths (/app, /app/security) get index.html
    so client-side routes work on reload; hashed assets get long-lived immutable caching."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        rel = path.replace("\\", "/")  # StaticFiles passes OS-native separators
        try:
            resp = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            is_file = "." in rel.rsplit("/", 1)[-1]
            if exc.status_code != 404 or is_file or rel == "api" or rel.startswith("api/"):
                raise
            resp = await super().get_response("index.html", scope)
        if rel.startswith("assets/") and resp.status_code == 200:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp


def run_migrations(database_url: str) -> None:
    from alembic.config import Config

    from alembic import command

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(cfg, "head")


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    s = settings or get_settings()
    configure_logging(s.log_level)
    if s.use_system_trust_store:
        import truststore

        truststore.inject_into_ssl()  # affects httpx and the OpenAI SDK alike

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if services is None:
            if s.auto_migrate:
                await asyncio.to_thread(run_migrations, s.database_url)
            app.state.services = Services(
                settings=s, db=Database(s.database_url), registry=build_registry(s),
                http=httpx.AsyncClient(timeout=s.tool_http_timeout_s, follow_redirects=True),
                limiter=RateLimiter(s.rate_limit_per_minute),
            )
            if s.openai_configured:
                # Importing LangChain/LangGraph and compiling the graph takes ~2-3 s; do it
                # at startup so the first chat request is not slow.
                try:
                    await asyncio.to_thread(app.state.services.engine)
                except LLMError as exc:
                    log(logger, logging.WARNING, "agent engine not ready", code=exc.code)
        else:
            app.state.services = services
        svc: Services = app.state.services
        log(logger, logging.INFO, "startup", env=s.env, model=s.chat_model,
            agent_engine=s.agent_engine,
            tools=svc.registry.names(), openai_configured=s.openai_configured,
            auth=s.resolved_auth_provider,
            session_checks=bool(svc.auth and svc.auth.can_revoke))
        if s.resolved_auth_provider == "none" and s.env != "test":
            log(logger, logging.WARNING, "authentication is OFF: anyone who can reach this "
                "server can use it. Remove JARVIS_AUTH_PROVIDER=none to turn on email + "
                "password accounts (docs/AUTH.md).")
        yield
        await svc.close()

    app = FastAPI(title="Jarvis API", version="0.1.0", lifespan=lifespan,
                  docs_url=None if s.env == "production" else "/docs",
                  redoc_url=None, openapi_url=None if s.env == "production" else "/openapi.json")

    app.add_middleware(RequestAdmissionMiddleware, settings=s)
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=False,
                       allow_methods=["GET", "POST", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "X-Request-ID"])
    app.add_middleware(SecurityHeadersMiddleware, production=s.env == "production",
                       csp=build_csp(s), allow_popups=s.resolved_auth_provider == "firebase")

    async def costly_rate_limit(request: Request) -> None:
        if request.url.path.startswith(COSTLY_PATHS):
            await rate_limit(s, request.app.state.services.limiter)(request)

    app.include_router(public)
    # Order matters: authenticate first, so rate limits can key on the signed-in account.
    app.include_router(api, dependencies=[Depends(require_user(s)),
                                          Depends(costly_rate_limit)])
    # The voice platform's endpoint authenticates with the phone line key, not a sign-in.
    app.include_router(phone_public)
    app.include_router(phone_settings, dependencies=[Depends(require_user(s))])

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        problems = [{"field": ".".join(str(p) for p in e["loc"][1:]), "problem": e["msg"]}
                    for e in exc.errors()]
        return JSONResponse({"detail": {"code": "invalid_request", "message": "Invalid request.",
                                        "problems": problems}}, status_code=422)

    @app.exception_handler(HTTPException)
    async def http_handler(_: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, dict) else {
            "code": f"http_{exc.status_code}", "message": str(exc.detail)}
        return JSONResponse({"detail": detail}, status_code=exc.status_code,
                            headers=exc.headers)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error")
        return JSONResponse({"detail": {"code": "internal_error",
                                        "message": "Something went wrong on our side."}},
                            status_code=500)

    if s.static_dir and (s.static_dir / "index.html").is_file():
        app.mount("/", SPAStaticFiles(directory=s.static_dir, html=True), name="frontend")

    return app


app = create_app()
