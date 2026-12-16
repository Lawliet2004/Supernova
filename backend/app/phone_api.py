"""Phone line routes.

* ``POST /phone/vapi/chat/completions``: called by the voice platform (no user sign-in; the
  line key authenticates). See ``app/phone.py``.
* ``/api/phone``: the signed-in user's line settings (key, allowed callers, on/off).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.agent.llm import LLMError
from app.agent.runner import AgentRunner, BudgetExceededError, ConversationNotFoundError
from app.auth import Principal, bearer, current_principal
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
from app.services import Services

logger = logging.getLogger("jarvis.phone")
MAX_BODY_BYTES = 2_000_000
NO_STORE = {"Cache-Control": "no-store"}
SSE_HEADERS = {"X-Accel-Buffering": "no", "Cache-Control": "no-store"}


def _svc(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(_svc)]
Me = Annotated[Principal, Depends(current_principal)]


# ----------------------------------------------------------------- voice platform
phone_public = APIRouter()


@phone_public.post("/phone/vapi/chat/completions", response_model=None)
async def vapi_turn(request: Request, svc: Svc) -> Response:
    """One caller turn. Always answers in speakable text when the caller is not allowed, so
    the caller hears why instead of silence; only a bad key gets an HTTP error."""
    if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
        raise HTTPException(413, {"code": "too_large", "message": "Request too large."})
    line = await PhoneLines(svc.db).by_key(bearer(request) or "")
    if line is None:
        raise HTTPException(401, {"code": "invalid_line_key",
                                  "message": "Unknown phone line key."},
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        body: dict[str, Any] = await request.json()
        if not isinstance(body, dict):
            raise ValueError
    except ValueError as exc:
        raise HTTPException(400, {"code": "invalid_json", "message": "Body must be a JSON "
                                  "object."}) from exc
    streaming = body.get("stream", True) is not False
    lines = PhoneLines(svc.db)
    user_id = line.user_id

    def reply(text: str) -> Response:
        if streaming:
            return StreamingResponse(say(text), media_type="text/event-stream",
                                     headers=SSE_HEADERS)
        return JSONResponse(Completion().whole(text), headers=NO_STORE)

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

    wait = svc.limiter.check(f"phone:{user_id}")
    if wait is not None:
        return reply("You're going a bit fast for me. Give me a moment and ask again.")

    text = last_user_text(body)
    if text is None:
        return reply(SAY_GREETING)
    s = svc.settings
    text = text[: s.max_user_message_chars]

    try:
        engine = svc.engine()
    except LLMError as exc:
        return reply(exc.user_message)
    runner = AgentRunner(s, svc.db, svc.registry, engine,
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
