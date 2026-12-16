"""Phone line: call Jarvis from any phone's dialpad through a voice platform.

The voice platform (Vapi, configured as a "Custom LLM") owns the phone number, speech-to-text
and text-to-speech. On every caller turn it POSTs the call so far, in OpenAI chat format, to
``/phone/vapi/chat/completions`` with ``Authorization: Bearer <line key>``. Jarvis answers
with OpenAI ``chat.completion.chunk`` server-sent events, which the platform speaks.

Who may use a line:
* the key identifies the line and so the Jarvis account the call runs as;
* the caller's number must be on that line's allowlist. Caller ID can be spoofed, so the
  allowlist keeps out wrong numbers and strangers, not a determined attacker: keep the
  number private and turn the line off when not needed.

Each phone call becomes one Jarvis conversation (its id derives from the call id), so the
call shows up in the Assistant history and Jarvis keeps its own memory of the call: only the
caller's newest message is taken from the platform's request.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db import Conversation, Database, PhoneLine
from app.logging_setup import log

logger = logging.getLogger("jarvis.phone")

KEY_PREFIX = "jph_"
MAX_CALLERS = 20
_E164 = re.compile(r"^\+[1-9]\d{6,14}$")

# What the caller hears when Jarvis will not or cannot answer.
SAY_REFUSED = "Sorry, this line is private. Goodbye."
SAY_UNKNOWN_CALLER = ("Sorry, I can't see the number you are calling from, so I can't "
                      "answer. Goodbye.")
SAY_DISABLED = "This Jarvis line is switched off right now. Goodbye."
SAY_GREETING = "Hi, this is Jarvis. How can I help?"
SAY_WAIT = "One moment. "


class PhoneError(ValueError):
    pass


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def normalize_number(raw: str) -> str:
    """Accept '+91 98765-43210', '(415) 555 0100' with a leading +, etc.; return E.164."""
    s = re.sub(r"[\s\-().]", "", raw or "")
    if s.startswith("00"):
        s = "+" + s[2:]
    if not _E164.match(s):
        raise PhoneError(f"'{raw}' is not a phone number in international format, "
                         "e.g. +14155550100.")
    return s


def line_dict(line: PhoneLine | None) -> dict[str, Any]:
    if line is None:
        return {"configured": False, "enabled": False, "key_hint": None, "allowed_callers": [],
                "last_refused": None, "last_refused_at": None, "last_call_at": None}
    return {"configured": True, "enabled": line.enabled, "key_hint": line.key_hint,
            "allowed_callers": list(line.allowed_callers or []),
            "last_refused": line.last_refused,
            "last_refused_at": _iso(line.last_refused_at),
            "last_call_at": _iso(line.last_call_at)}


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


class PhoneLines:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def get(self, user_id: str) -> dict[str, Any]:
        async with self.db.sessionmaker() as s:
            return line_dict(await s.get(PhoneLine, user_id))

    async def new_key(self, user_id: str) -> tuple[str, dict[str, Any]]:
        """Create the line, or replace its key (the old key stops working at once)."""
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        async with self.db.sessionmaker() as s:
            line = await s.get(PhoneLine, user_id)
            if line is None:
                line = PhoneLine(user_id=user_id, allowed_callers=[], enabled=True,
                                 key_hash="", key_hint="")
                s.add(line)
            line.key_hash = hash_key(key)
            line.key_hint = key[-4:]
            await s.commit()
            return key, line_dict(line)

    async def update(self, user_id: str, *, enabled: bool | None = None,
                     allowed_callers: list[str] | None = None) -> dict[str, Any]:
        callers = None
        if allowed_callers is not None:
            callers = list(dict.fromkeys(normalize_number(c) for c in allowed_callers
                                         if c.strip()))
            if len(callers) > MAX_CALLERS:
                raise PhoneError(f"Allow at most {MAX_CALLERS} numbers.")
        async with self.db.sessionmaker() as s:
            line = await s.get(PhoneLine, user_id)
            if line is None:
                raise LookupError
            if enabled is not None:
                line.enabled = enabled
            if callers is not None:
                line.allowed_callers = callers
                if line.last_refused in callers:
                    line.last_refused = line.last_refused_at = None
            await s.commit()
            return line_dict(line)

    async def delete(self, user_id: str) -> bool:
        async with self.db.sessionmaker() as s:
            line = await s.get(PhoneLine, user_id)
            if line is None:
                return False
            await s.delete(line)
            await s.commit()
            return True

    async def by_key(self, key: str) -> PhoneLine | None:
        if not key.startswith(KEY_PREFIX):
            return None
        async with self.db.sessionmaker() as s:
            line: PhoneLine | None = await s.scalar(
                select(PhoneLine).where(PhoneLine.key_hash == hash_key(key)))
            return line

    async def note_call(self, user_id: str, *, refused: str | None = None) -> None:
        async with self.db.sessionmaker() as s:
            line = await s.get(PhoneLine, user_id)
            if line is None:
                return
            now = datetime.now(UTC)
            if refused is not None:
                line.last_refused, line.last_refused_at = refused[:32], now
            else:
                line.last_call_at = now
            await s.commit()


# ------------------------------------------------------------------ request helpers
def caller_number(body: dict[str, Any]) -> str | None:
    """The caller's number. Vapi sends ``customer`` at top level and inside ``call``."""
    for holder in (body.get("customer"), (body.get("call") or {}).get("customer")):
        if isinstance(holder, dict) and isinstance(holder.get("number"), str):
            try:
                return normalize_number(holder["number"])
            except PhoneError:
                return holder["number"][:32] or None
    return None


def call_id(body: dict[str, Any]) -> str | None:
    cid = (body.get("call") or {}).get("id") if isinstance(body.get("call"), dict) else None
    return str(cid) if cid else None


def last_user_text(body: dict[str, Any]) -> str | None:
    """The newest message, if the caller spoke it (else the platform wants a greeting)."""
    msgs = body.get("messages")
    if not isinstance(msgs, list):
        return None
    for m in reversed(msgs):
        if not isinstance(m, dict) or m.get("role") == "system":
            continue
        if m.get("role") != "user":
            return None
        content = m.get("content")
        if isinstance(content, list):  # [{"type": "text", "text": "..."}]
            content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
        text = " ".join(str(content or "").split())
        return text or None
    return None


def conversation_id_for_call(user_id: str, cid: str | None) -> str:
    """Stable per call, so every turn of one call lands in the same conversation."""
    seed = f"{user_id}:{cid}" if cid else f"{user_id}:{secrets.token_hex(16)}"
    return hashlib.sha256(seed.encode()).hexdigest()[:32]


async def ensure_call_conversation(db: Database, user_id: str, conv_id: str,
                                   caller: str | None) -> None:
    async with db.sessionmaker() as s:
        if await s.get(Conversation, conv_id) is not None:
            return
        stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
        s.add(Conversation(id=conv_id, user_id=user_id,
                           title=f"Phone call {stamp}" + (f" from {caller}" if caller else "")))
        try:
            await s.commit()
        except IntegrityError:  # two turns of one call raced; the other one created it
            await s.rollback()


# ------------------------------------------------------------- OpenAI-format replies
class Completion:
    """Builds OpenAI chat completion chunks (streaming) or one completion (non-streaming)."""

    def __init__(self, model: str = "jarvis") -> None:
        self.id = "chatcmpl-" + secrets.token_hex(12)
        self.created = int(time.time())
        self.model = model
        self._first = True

    def chunk(self, text: str = "", finish: str | None = None) -> str:
        delta: dict[str, Any] = {}
        if self._first:
            delta["role"] = "assistant"
            self._first = False
        if text:
            delta["content"] = text
        body = {"id": self.id, "object": "chat.completion.chunk", "created": self.created,
                "model": self.model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        return f"data: {json.dumps(body, ensure_ascii=False)}\n\n"

    def whole(self, text: str) -> dict[str, Any]:
        return {"id": self.id, "object": "chat.completion", "created": self.created,
                "model": self.model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}


async def say(text: str) -> AsyncIterator[str]:
    c = Completion()
    yield c.chunk(text)
    yield c.chunk(finish="stop")
    yield "data: [DONE]\n\n"


def log_refusal(reason: str, user_id: str) -> None:
    log(logger, logging.INFO, "phone call refused", reason=reason, user_id=user_id)
