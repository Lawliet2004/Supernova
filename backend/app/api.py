"""HTTP API. Every /api route except /api/config requires authentication (see app/auth.py).

Per-user data (conversations, tasks, usage, Security Lab domains and audit) is always scoped
to the caller: another user's ids answer 404, never 403, so they do not reveal existence."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from app.accounts import LocalAccounts
from app.agent.llm import LLMError
from app.agent.runner import AgentRunner, BudgetExceededError, ConversationNotFoundError
from app.auth import AuthError, Principal, bearer, current_principal
from app.db import Conversation, Message, UsageRecord
from app.security import client_ip
from app.security_lab import SecurityService
from app.services import Services
from app.tasks import TaskStore
from app.tools.base import ToolError

logger = logging.getLogger("jarvis.api")


def services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(services)]
Me = Annotated[Principal, Depends(current_principal)]


def _provider_http_error(exc: LLMError) -> HTTPException:
    if exc.code == "voice_budget_exceeded":
        return HTTPException(429, {"code": exc.code, "message": exc.user_message})
    code = 503 if exc.code in {"provider_not_configured", "provider_auth"} or exc.retryable \
        else 400 if exc.code in {"unsupported_audio", "empty_audio"} else 502
    return HTTPException(code, {"code": exc.code, "message": exc.user_message})


# ----------------------------------------------------------------------------- public
public = APIRouter()


@public.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@public.get("/readyz")
async def readyz(svc: Svc) -> JSONResponse:
    db_ok = await svc.db.ping()
    body = {"status": "ready" if db_ok else "not_ready", "database": db_ok,
            "openai_configured": svc.settings.openai_configured}
    return JSONResponse(body, status_code=200 if db_ok else 503)


def _auth_config(svc: Services) -> dict[str, Any]:
    s = svc.settings
    provider = s.resolved_auth_provider
    out: dict[str, Any] = {"provider": provider}
    if provider == "firebase":
        # The Firebase web config is public by design: it identifies the project, and
        # access is enforced by Firebase Auth plus the server-side token checks.
        out["firebase"] = {
            "apiKey": s.firebase_web_api_key, "projectId": s.firebase_project_id,
            "authDomain": s.firebase_auth_domain or f"{s.firebase_project_id}.firebaseapp.com",
            **({"appId": s.firebase_app_id} if s.firebase_app_id else {}),
            **({"messagingSenderId": s.firebase_messaging_sender_id}
               if s.firebase_messaging_sender_id else {}),
        }
        out["methods"] = [m for m, on in (("google", s.auth_google_enabled),
                                          ("password", s.auth_email_password_enabled)) if on]
        out["require_verified_email"] = s.auth_require_verified_email
        out["can_revoke_sessions"] = bool(svc.auth and svc.auth.can_revoke)
        out["session_check_s"] = s.auth_session_check_ttl_s
    elif provider == "local":
        out["methods"] = ["password"]
        out["require_verified_email"] = False
        out["can_revoke_sessions"] = True
        out["signup_enabled"] = s.auth_signup_enabled
        out["password_min_length"] = s.auth_password_min_length
        out["session_check_s"] = 0  # every request checks the session
    return out


# ------------------------------------------------------------- built-in accounts
class SignUpRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)
    name: str = Field(default="", max_length=200)


class SignInRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


NO_STORE = {"Cache-Control": "no-store"}


def _accounts(svc: Services) -> LocalAccounts:
    if not isinstance(svc.auth, LocalAccounts):
        raise HTTPException(404, {"code": "not_supported",
                                  "message": "This server doesn't use built-in accounts."})
    return svc.auth


def _auth_attempt(request: Request, svc: Services) -> None:
    wait = svc.auth_limiter.check(f"auth:{client_ip(request, svc.settings.trust_proxy_headers)}")
    if wait is not None:
        raise HTTPException(429, {"code": "rate_limited", "message": "Too many attempts. Wait "
                                  "a minute, then try again."},
                            headers={"Retry-After": str(int(wait) + 1)})


@public.post("/api/auth/signup", status_code=201)
async def sign_up(body: SignUpRequest, request: Request, svc: Svc) -> JSONResponse:
    """Create a built-in account and sign it in. Returns the session token."""
    accounts = _accounts(svc)
    _auth_attempt(request, svc)
    try:
        out = await accounts.sign_up(body.email, body.password, body.name,
                                     request.headers.get("user-agent"))
    except AuthError as exc:
        raise exc.http() from exc
    return JSONResponse(out, status_code=201, headers=NO_STORE)


@public.post("/api/auth/login")
async def sign_in(body: SignInRequest, request: Request, svc: Svc) -> JSONResponse:
    """Sign in to a built-in account. Returns a new session token."""
    accounts = _accounts(svc)
    _auth_attempt(request, svc)
    try:
        out = await accounts.sign_in(body.email, body.password,
                                     request.headers.get("user-agent"))
    except AuthError as exc:
        raise exc.http() from exc
    return JSONResponse(out, headers=NO_STORE)


@public.get("/api/config")
async def client_config(svc: Svc) -> dict[str, Any]:
    s = svc.settings
    auth = _auth_config(svc)
    return {"auth_required": auth["provider"] != "none", "auth": auth,
            "ai_configured": s.openai_configured, "model": s.chat_model,
            "agent_engine": s.agent_engine,
            "max_message_chars": s.max_user_message_chars, "tools": svc.registry.names()}


# -------------------------------------------------------------------------- protected
api = APIRouter(prefix="/api")


@api.get("/me")
async def me(svc: Svc, user: Me) -> dict[str, Any]:
    """The signed-in account, today's usage against its budget. The UI also polls this as a
    session heartbeat, so a revoked or disabled account is signed out promptly."""
    s = svc.settings
    per_user = not user.is_local
    return {**user.public(), "account": await svc.users.get(user.uid) if per_user else None,
            "usage_today": {"tokens": await svc.db.tokens_used_today(user.uid),
                            "token_budget": s.user_daily_token_budget if per_user
                            else s.daily_token_budget}}


@api.post("/auth/revoke", status_code=204)
async def revoke_sessions(svc: Svc, user: Me) -> Response:
    """Sign out everywhere: revoke every session of the caller's account on all devices."""
    if user.is_local or svc.auth is None:
        raise HTTPException(400, {"code": "not_supported",
                                  "message": "This server has no per-user sign-in."})
    try:
        await svc.auth.revoke_sessions(user.uid)
    except AuthError as exc:
        raise exc.http() from exc
    svc.users.forget(user.uid)
    return Response(status_code=204)


@api.post("/auth/logout", status_code=204)
async def sign_out(request: Request, svc: Svc, user: Me) -> Response:
    """End this browser's session (built-in accounts; a no-op for other providers)."""
    if isinstance(svc.auth, LocalAccounts):
        await svc.auth.sign_out(bearer(request))
    return Response(status_code=204)


@api.post("/auth/password", status_code=204)
async def change_password(body: ChangePasswordRequest, request: Request, svc: Svc,
                          user: Me) -> Response:
    """Change a built-in account's password. Every other session of the account ends."""
    accounts = _accounts(svc)
    _auth_attempt(request, svc)
    try:
        await accounts.change_password(user.uid, body.current_password, body.new_password,
                                       keep_token=bearer(request))
    except AuthError as exc:
        raise exc.http() from exc
    return Response(status_code=204)


@api.get("/tools")
async def list_tools(svc: Svc) -> list[dict[str, Any]]:
    return svc.registry.describe()


@api.post("/tools/{name}/run")
async def run_tool(name: str, svc: Svc, request: Request, user: Me,
                   args: Annotated[dict[str, Any], Body(default_factory=dict)]) -> JSONResponse:
    """Run a tool directly (used by the dashboard). Same validation path as the agent."""
    if svc.registry.get(name) is None:
        raise HTTPException(404, {"code": "unknown_tool", "message": f"No tool named '{name}'."})
    result = await svc.registry.execute(name, args, svc.tool_context(_ip(request, svc),
                                                                     user_id=user.uid))
    code = result.error.code if result.error else ""
    status = 200 if result.ok else _TOOL_STATUS.get(code, 400)
    return JSONResponse(result.model_dump(mode="json"), status_code=status)


_TOOL_STATUS = {"invalid_arguments": 422, "invalid_json": 422, "upstream_unavailable": 502,
                "timeout": 504, "not_verified": 403, "not_allowlisted": 403,
                "confirmation_required": 403, "forbidden_target": 403, "ui_only": 403,
                "rate_limited": 429, "unavailable": 503, "not_found": 404,
                "limit_reached": 409}


def _ip(request: Request, svc: Services) -> str | None:
    return client_ip(request, svc.settings.trust_proxy_headers)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    conversation_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    voice: bool = False


@api.post("/chat")
async def chat(req: ChatRequest, svc: Svc, request: Request, user: Me) -> StreamingResponse:
    s = svc.settings
    text = req.message.strip()
    if not text:
        raise HTTPException(422, {"code": "empty_message", "message": "Message is empty."})
    if len(text) > s.max_user_message_chars:
        raise HTTPException(422, {"code": "message_too_long",
                                  "message": f"Keep messages under {s.max_user_message_chars} "
                                             "characters."})
    try:
        engine = svc.engine()
    except LLMError as exc:
        raise _provider_http_error(exc) from exc
    runner = AgentRunner(s, svc.db, svc.registry, engine,
                         svc.tool_context(_ip(request, svc), user_id=user.uid))
    try:
        await runner.check_budget()
        conv_id = await runner.prepare(req.conversation_id, text)
    except BudgetExceededError as exc:
        if exc.scope == "user":
            raise HTTPException(429, {"code": "user_budget_exceeded",
                                      "message": "You have used today's AI allowance. It "
                                                 "resets at 00:00 UTC."}) from exc
        raise HTTPException(429, {"code": "daily_budget_exceeded",
                                  "message": "Today's AI usage budget is used up."}) from exc
    except ConversationNotFoundError as exc:
        raise HTTPException(404, {"code": "conversation_not_found",
                                  "message": "Conversation not found."}) from exc

    async def stream() -> AsyncIterator[str]:
        async for ev in runner.run(conv_id, voice=req.voice):
            yield ev.sse()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no"})


@api.get("/conversations")
async def list_conversations(svc: Svc, user: Me) -> list[dict[str, Any]]:
    async with svc.db.sessionmaker() as s:
        rows = (await s.scalars(select(Conversation).where(Conversation.user_id == user.uid)
                                .order_by(Conversation.updated_at.desc()).limit(50))).all()
    return [{"id": c.id, "title": c.title, "updated_at": c.updated_at.isoformat()} for c in rows]


@api.get("/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, svc: Svc, user: Me) -> dict[str, Any]:
    async with svc.db.sessionmaker() as s:
        conv = await s.get(Conversation, conversation_id)
        if conv is None or conv.user_id != user.uid:
            raise HTTPException(404, {"code": "conversation_not_found",
                                      "message": "Conversation not found."})
        msgs = (await s.scalars(select(Message).where(Message.conversation_id == conv.id)
                                .order_by(Message.id))).all()
    return {"id": conv.id, "title": conv.title, "messages": [
        {"id": m.id, "role": m.role, "content": m.content,
         "tool": (m.meta or {}).get("tool") if m.role == "tool" else None,
         "ok": (m.meta or {}).get("ok") if m.role == "tool" else None,
         "created_at": m.created_at.isoformat()} for m in msgs]}


@api.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, svc: Svc, user: Me) -> Response:
    async with svc.db.sessionmaker() as s:
        conv = await s.get(Conversation, conversation_id)
        if conv is None or conv.user_id != user.uid:
            raise HTTPException(404, {"code": "conversation_not_found",
                                      "message": "Conversation not found."})
        await s.execute(delete(Message).where(Message.conversation_id == conversation_id))
        await s.execute(delete(Conversation).where(Conversation.id == conversation_id))
        await s.commit()
    return Response(status_code=204)


@api.get("/usage/today")
async def usage_today(svc: Svc, user: Me) -> dict[str, Any]:
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    async with svc.db.sessionmaker() as s:
        row = (await s.execute(
            select(func.coalesce(func.sum(UsageRecord.input_tokens), 0),
                   func.coalesce(func.sum(UsageRecord.output_tokens), 0),
                   func.coalesce(func.sum(UsageRecord.cost_usd_estimate), 0.0))
            .where(UsageRecord.created_at >= start, UsageRecord.user_id == user.uid))).one()
    cfg = svc.settings
    return {"input_tokens": int(row[0]), "output_tokens": int(row[1]),
            "chat_cost_usd_estimate": round(float(row[2]), 4),
            "daily_token_budget": cfg.daily_token_budget if user.is_local
            else cfg.user_daily_token_budget}


@api.post("/voice/transcribe")
async def transcribe(svc: Svc, user: Me, audio: Annotated[UploadFile, File()],
                     language: Annotated[str | None, Form(pattern=r"^[a-z]{2}$")] = None,
                     ) -> dict[str, str]:
    limit = svc.settings.max_audio_bytes
    data = await audio.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, {"code": "audio_too_large",
                                  "message": f"Audio must be under {limit // 1_048_576} MB."})
    try:
        text = await svc.voice().transcribe(data, audio.content_type or "", language,
                                            user_id=user.uid)
    except LLMError as exc:
        raise _provider_http_error(exc) from exc
    return {"text": text}


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1)
    voice: str | None = Field(default=None, pattern=r"^[a-z]{2,20}$")


@api.post("/voice/speak")
async def speak(req: SpeakRequest, svc: Svc, user: Me) -> StreamingResponse:
    if len(req.text) > svc.settings.max_tts_chars:
        raise HTTPException(422, {"code": "text_too_long", "message": "Text too long to speak."})
    try:
        gen = svc.voice().speak(req.text, req.voice, user_id=user.uid)
        first = await anext(gen)  # surface provider errors as HTTP errors, not broken streams
    except StopAsyncIteration:
        return StreamingResponse(iter(()), media_type="audio/mpeg")
    except LLMError as exc:
        raise _provider_http_error(exc) from exc

    async def body() -> AsyncIterator[bytes]:
        yield first
        async for chunk in gen:
            yield chunk

    return StreamingResponse(body(), media_type="audio/mpeg")


# ---------------------------------------------------------------------- security lab
def _lab(svc: Services) -> SecurityService:
    assert svc.security is not None
    return svc.security


def _tool_http_error(exc: ToolError) -> HTTPException:
    return HTTPException(_TOOL_STATUS.get(exc.code, 400), {"code": exc.code, "message": str(exc)})


class DomainRequest(BaseModel):
    domain: str = Field(min_length=3, max_length=253)


class VerifyRequest(BaseModel):
    method: str = Field(pattern=r"^(dns|file)$")


@api.get("/security/domains")
async def list_domains(svc: Svc, user: Me) -> dict[str, Any]:
    lab = _lab(svc)
    return {"domains": await lab.list_domains(user.uid), "allowlist": lab.allowlist,
            "passive_requires_verification": svc.settings.security_passive_requires_verification}


@api.post("/security/domains")
async def add_domain(req: DomainRequest, svc: Svc, user: Me) -> dict[str, Any]:
    try:
        return await _lab(svc).start_verification(req.domain, user.uid)
    except ToolError as exc:
        raise _tool_http_error(exc) from exc


@api.post("/security/domains/{domain}/verify")
async def verify_domain(domain: str, req: VerifyRequest, svc: Svc,
                        user: Me) -> dict[str, Any]:
    try:
        return await _lab(svc).verify(domain, req.method, user.uid)
    except ToolError as exc:
        raise _tool_http_error(exc) from exc


@api.delete("/security/domains/{domain}", status_code=204)
async def remove_domain(domain: str, svc: Svc, user: Me) -> Response:
    try:
        removed = await _lab(svc).remove(domain, user.uid)
    except ToolError as exc:
        raise _tool_http_error(exc) from exc
    if not removed:
        raise HTTPException(404, {"code": "not_found", "message": "Domain not found."})
    return Response(status_code=204)


@api.get("/security/audit")
async def security_audit(svc: Svc, user: Me, limit: int = 50) -> list[dict[str, Any]]:
    return await _lab(svc).recent_audit(max(1, min(limit, 200)), user.uid)


# ------------------------------------------------------------------------------- tasks
class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=2000)
    due_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    priority: Literal["low", "medium", "high"] = "medium"


class TaskUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=2000)
    due_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    clear_due_date: bool = False
    priority: Literal["low", "medium", "high"] | None = None
    status: Literal["open", "done"] | None = None


@api.get("/tasks")
async def list_tasks(svc: Svc, user: Me, status: Literal["open", "done", "all"] = "open",
                     limit: int = 200) -> list[dict[str, Any]]:
    return await TaskStore(svc.db, user.uid).list(status, max(1, min(limit, 500)))


@api.post("/tasks", status_code=201)
async def create_task(req: TaskCreateRequest, svc: Svc, user: Me) -> dict[str, Any]:
    try:
        return await TaskStore(svc.db, user.uid).create(
            req.title, notes=req.notes, due_date=req.due_date, priority=req.priority,
            source="user")
    except ToolError as exc:
        raise _tool_http_error(exc) from exc


@api.patch("/tasks/{task_id}")
async def update_task(task_id: str, req: TaskUpdateRequest, svc: Svc,
                      user: Me) -> dict[str, Any]:
    changes = req.model_dump(exclude_none=True, exclude={"clear_due_date"})
    if req.clear_due_date:
        changes["due_date"] = None
    try:
        return await TaskStore(svc.db, user.uid).update(task_id, **changes)
    except ToolError as exc:
        raise _tool_http_error(exc) from exc


@api.delete("/tasks/{task_id}", status_code=204)
async def delete_task(task_id: str, svc: Svc, user: Me) -> Response:
    if not await TaskStore(svc.db, user.uid).delete(task_id):
        raise HTTPException(404, {"code": "not_found", "message": "Task not found."})
    return Response(status_code=204)
