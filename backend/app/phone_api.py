"""Phone line routes.

* ``POST /phone/vapi/chat/completions``: called by the voice platform (no user sign-in; the
  line key authenticates). See ``app/phone.py``.
* ``/api/phone``: the signed-in user's line settings (key, allowed callers, on/off).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent.engine import AgentEngine
from app.agent.llm import LLMError
from app.agent.runner import AgentRunner, BudgetExceededError, ConversationNotFoundError
from app.auth import AuthError, FirebaseAuthenticator, Principal, bearer, current_principal
from app.db import LOCAL_USER_ID, LocalCredential
from app.logging_setup import log
from app.phone import (
    SAY_DISABLED,
    SAY_GREETING,
    SAY_REFUSED,
    SAY_UNKNOWN_CALLER,
    SAY_WAIT,
    Completion,
    PhoneError,
    PhoneLines,
    call_id,
    caller_number,
    conversation_id_for_call,
    ensure_call_conversation,
    last_user_text,
    log_refusal,
    say,
)
from app.services import Services, build_engine
from app.tools.registry import ToolRegistry

logger = logging.getLogger("jarvis.phone")
MAX_BODY_BYTES = 2_000_000
PHONE_TOOLS = ("calculator", "get_current_time", "business_days")
NO_STORE = {"Cache-Control": "no-store"}
SSE_HEADERS = {"X-Accel-Buffering": "no", "Cache-Control": "no-store"}


def _svc(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(_svc)]
Me = Annotated[Principal, Depends(current_principal)]


# ----------------------------------------------------------------- voice platform
phone_public = APIRouter()


class _PhoneCustomer(BaseModel):
    number: str | None = Field(default=None, max_length=40)


class _PhoneCall(BaseModel):
    id: str | None = Field(default=None, max_length=256)
    customer: _PhoneCustomer | None = None


class _PhonePart(BaseModel):
    text: str | None = Field(default=None, max_length=100_000)


class _PhoneMessage(BaseModel):
    role: str = Field(max_length=32)
    content: str | list[_PhonePart] | None = None


class _PhoneTurn(BaseModel):
    stream: bool = True
    call: _PhoneCall | None = None
    customer: _PhoneCustomer | None = None
    messages: list[_PhoneMessage] = Field(default_factory=list, max_length=1000)


async def _phone_owner_active(svc: Services, user_id: str) -> bool:
    provider = svc.settings.resolved_auth_provider
    if provider in {"token", "none"}:
        return user_id == LOCAL_USER_ID
    if provider == "local":
        async with svc.db.sessionmaker() as session:
            disabled = await session.scalar(select(LocalCredential.disabled).where(
                LocalCredential.user_id == user_id))
        return disabled is False
    if not isinstance(svc.auth, FirebaseAuthenticator) or svc.auth.admin is None:
        return False
    try:
        owner = await svc.auth.admin.lookup(user_id)
    except (AuthError, httpx.HTTPError, ValueError, KeyError):
        return False
    return (owner is not None and owner.get("localId") == user_id
            and owner.get("disabled", False) is False)


async def _phone_engine(request: Request, svc: Services) -> tuple[ToolRegistry, AgentEngine]:
    state = request.app.state
    if getattr(state, "phone_engine_lock", None) is None:
        state.phone_engine_lock = asyncio.Lock()
    async with state.phone_engine_lock:
        cached: tuple[ToolRegistry, AgentEngine] | None = getattr(state, "phone_engine", None)
        if cached is not None:
            return cached
        registry = ToolRegistry()
        for name in PHONE_TOOLS:
            tool = svc.registry.get(name)
            if tool is not None:
                registry.register(tool)
        llm = svc.llm() if svc.llm_factory or svc.settings.agent_engine == "native" else None
        engine = await asyncio.to_thread(build_engine, svc.settings, registry, llm)
        state.phone_engine = registry, engine
        return registry, engine


@phone_public.post("/phone/vapi/chat/completions", response_model=None)
async def vapi_turn(request: Request, svc: Svc) -> Response:
    """One caller turn. Always answers in speakable text when the caller is not allowed, so
    the caller hears why instead of silence."""
    line = await PhoneLines(svc.db).by_key(bearer(request) or "")
    if line is None:
        raise HTTPException(401, {"code": "invalid_line_key",
                                  "message": "Unknown phone line key."},
                            headers={"WWW-Authenticate": "Bearer"})
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, {"code": "too_large", "message": "Request too large."})
        data.extend(chunk)
    try:
        body = _PhoneTurn.model_validate_json(data, strict=True).model_dump(exclude_none=True)
    except ValueError as exc:
        raise HTTPException(400, {"code": "invalid_json",
                                  "message": "Invalid phone request."}) from exc
    streaming = body.get("stream", True) is not False
    lines = PhoneLines(svc.db)
    user_id = line.user_id

    def reply(text: str) -> Response:
        if streaming:
            return StreamingResponse(say(text), media_type="text/event-stream",
                                     headers=SSE_HEADERS)
        return JSONResponse(Completion().whole(text), headers=NO_STORE)

    wait = svc.limiter.check(f"phone:{user_id}")
    if wait is not None:
        return reply("You're going a bit fast for me. Give me a moment and ask again.")

    caller = caller_number(body)
    if not line.enabled:
        log_refusal("disabled", user_id)
        return reply(SAY_DISABLED)
    if caller is None:
        log_refusal("no_caller_number", user_id)
        await lines.note_call(user_id, refused="unknown")
        return reply(SAY_UNKNOWN_CALLER)
    if caller not in (line.allowed_callers or []):
        log_refusal("caller_not_allowed", user_id)
        await lines.note_call(user_id, refused=caller)
        return reply(SAY_REFUSED)

    if not await _phone_owner_active(svc, user_id):
        return reply(SAY_DISABLED)

    text = last_user_text(body)
    if text is None:
        return reply(SAY_GREETING)
    s = svc.settings
    text = text[: s.max_user_message_chars]

    try:
        registry, engine = await _phone_engine(request, svc)
    except LLMError as exc:
        return reply(exc.user_message)
    runner = AgentRunner(s, svc.db, registry, engine,
                         svc.tool_context(None, user_id=user_id))
    conv_id = conversation_id_for_call(user_id, call_id(body))
    try:
        await runner.check_budget()
        await ensure_call_conversation(svc.db, user_id, conv_id, caller)
        await runner.prepare(conv_id, text)
    except BudgetExceededError:
        return reply("Sorry, today's AI allowance is used up. It resets at midnight UTC.")
    except ConversationNotFoundError:  # id collision with another account's conversation
        return reply("Sorry, something went wrong on my side. Please call again.")
    await lines.note_call(user_id)

    completion = Completion()

    async def events() -> AsyncIterator[tuple[str, str | None]]:
        """(text to speak, finish reason) pairs for one turn."""
        spoken = False
        async for ev in runner.run(conv_id, voice=True):
            if ev.type == "token" and ev.data.get("text"):
                spoken = True
                yield ev.data["text"], None
            elif ev.type == "tool_start" and not spoken:
                # Tools can take seconds; say something so the caller (and the platform's
                # response timeout) is not left waiting in silence.
                spoken = True
                yield SAY_WAIT, None
            elif ev.type == "error":
                yield (" " if spoken else "") + str(ev.data.get("message") or
                                                    "Sorry, something went wrong."), None
        yield "", "stop"

    if not streaming:
        out = "".join([t async for t, _ in events()])
        return JSONResponse(completion.whole(out.strip()), headers=NO_STORE)

    async def stream() -> AsyncIterator[str]:
        async for t, finish in events():
            yield completion.chunk(t, finish)
        yield "data: [DONE]\n\n"
        log(logger, logging.INFO, "phone turn", user_id=user_id, conversation_id=conv_id)

    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)


# ------------------------------------------------------------------- user settings
phone_settings = APIRouter(prefix="/api/phone")


class PhoneLineUpdate(BaseModel):
    enabled: bool | None = None
    allowed_callers: list[Annotated[str, Field(max_length=40)]] | None = Field(
        default=None, max_length=50)


@phone_settings.get("")
async def get_line(svc: Svc, user: Me) -> JSONResponse:
    return JSONResponse(await PhoneLines(svc.db).get(user.uid), headers=NO_STORE)


@phone_settings.post("/key")
async def new_key(svc: Svc, user: Me) -> JSONResponse:
    """Create the line or replace its key. The key is returned only here, once."""
    key, line = await PhoneLines(svc.db).new_key(user.uid)
    return JSONResponse({**line, "key": key}, headers=NO_STORE)


@phone_settings.patch("")
async def update_line(body: PhoneLineUpdate, svc: Svc, user: Me) -> JSONResponse:
    try:
        line = await PhoneLines(svc.db).update(user.uid, enabled=body.enabled,
                                               allowed_callers=body.allowed_callers)
    except PhoneError as exc:
        raise HTTPException(422, {"code": "invalid_number", "message": str(exc)}) from exc
    except LookupError as exc:
        raise HTTPException(404, {"code": "no_phone_line",
                                  "message": "Create a line key first."}) from exc
    return JSONResponse(line, headers=NO_STORE)


@phone_settings.delete("", status_code=204)
async def delete_line(svc: Svc, user: Me) -> Response:
    await PhoneLines(svc.db).delete(user.uid)
    return Response(status_code=204)
