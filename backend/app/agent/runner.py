"""One assistant turn, independent of which agent engine runs the loop.

The runner owns everything that must not vary by engine (each covered by tests that run
against every engine):
* daily token budget checked before any provider call
* conversation history in, persistence of tool calls / reply / usage out
* the public SSE event contract (meta, token, tool_start, tool_end, done, error)
* provider failures become a single ``error`` event; partial output is persisted, also when
  the client disconnects mid-stream

The engines (``app/agent/engines``) own the loop; tool guardrails live in ``TurnGuard``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.agent.engine import AgentEngine, TurnGuard
from app.agent.llm import LLMError
from app.agent.prompts import system_prompt
from app.agent.runner_events import AgentEvent
from app.budget import BudgetExceededError as BudgetExceededError
from app.budget import release_chat, reserve_chat
from app.config import Settings
from app.db import LOCAL_USER_ID, Conversation, Database, Message, UsageRecord
from app.logging_setup import log
from app.tools.base import ToolContext
from app.tools.registry import ToolRegistry

logger = logging.getLogger("jarvis.agent")


class ConversationNotFoundError(Exception):
    pass


@dataclass
class TurnState:
    text: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    finish_reason: str = "stop"
    interrupted: bool = False
    error: str | None = None


class AgentRunner:
    def __init__(self, settings: Settings, db: Database, registry: ToolRegistry,
                 engine: AgentEngine, tool_ctx: ToolContext) -> None:
        self.s = settings
        self.db = db
        self.registry = registry
        self.engine = engine
        self.tool_ctx = tool_ctx
        self.user_id = tool_ctx.user_id
        self._prepared: tuple[str, int] | None = None

    def estimate_cost(self, inp: int, out: int) -> float:
        return round(inp / 1e6 * self.s.price_input_per_mtok
                     + out / 1e6 * self.s.price_output_per_mtok, 8)

    async def check_budget(self) -> None:
        if self.s.daily_token_budget and \
                await self.db.tokens_used_today() >= self.s.daily_token_budget:
            raise BudgetExceededError("deployment")
        # Per-account cap, so one user cannot spend everyone's budget. The local user (no
        # per-user auth) is bounded by the deployment cap alone.
        if self.s.user_daily_token_budget and self.user_id != LOCAL_USER_ID and \
                await self.db.tokens_used_today(self.user_id) >= self.s.user_daily_token_budget:
            raise BudgetExceededError("user")

    async def prepare(self, conversation_id: str | None, user_text: str) -> str:
        """Create/validate the conversation and store the user message. Returns its id."""
        async with self.db.sessionmaker() as s:
            if conversation_id:
                conv = await s.get(Conversation, conversation_id)
                if conv is None or conv.user_id != self.user_id:
                    raise ConversationNotFoundError
            else:
                conv = Conversation(user_id=self.user_id, title=_title(user_text))
                s.add(conv)
                await s.flush()
            message = Message(conversation_id=conv.id, role="user", content=user_text)
            s.add(message)
            await s.flush()
            await s.commit()
            self._prepared = (conv.id, message.id)
            return conv.id

    async def _history(self, conversation_id: str) -> list[dict[str, Any]]:
        """Recent user/assistant turns, newest-first trimmed to a char budget."""
        async with self.db.sessionmaker() as s:
            query = select(Message).where(Message.conversation_id == conversation_id,
                                          Message.role.in_(("user", "assistant")))
            if self._prepared is not None and self._prepared[0] == conversation_id:
                # Another request may have persisted a newer turn while this one waits on SSE.
                query = query.where(Message.id <= self._prepared[1])
            rows = (await s.scalars(query.order_by(Message.id.desc())
                                   .limit(self.s.history_max_messages + 1))).all()
        out: list[dict[str, Any]] = []
        used = 0
        for m in rows:  # newest first; always keep the current user message
            if not m.content:
                continue
            if out and used + len(m.content) > self.s.history_max_chars:
                break
            used += len(m.content)
            out.append({"role": m.role, "content": m.content})
        out.reverse()
        while out and out[0]["role"] != "user":  # never start history mid-exchange
            out.pop(0)
        return out

    async def run(self, conversation_id: str, *, voice: bool = False) -> AsyncIterator[AgentEvent]:
        try:
            hold_id = await reserve_chat(self.db, self.s, self.user_id, self.engine.model)
        except BudgetExceededError as exc:
            # A concurrent request may have claimed the remaining allowance after check_budget.
            code = "user_budget_exceeded" if exc.scope == "user" else "daily_budget_exceeded"
            yield AgentEvent("error", {"code": code, "retryable": True,
                                       "message": "Chat allowance is busy or used up. Try later."})
            return
        try:
            async with aclosing(self._run(conversation_id, voice=voice)) as events:
                async for event in events:
                    yield event
        finally:
            await asyncio.shield(release_chat(self.db, hold_id))

    async def _run(self, conversation_id: str, *, voice: bool) -> AsyncGenerator[AgentEvent, None]:
        st = TurnState()
        system = system_prompt(self.s.prompt_version, voice=voice)
        history = await self._history(conversation_id)
        guard = TurnGuard(self.registry, self.s,
                          replace(self.tool_ctx, conversation_id=conversation_id))
        tool_args: dict[str, Any] = {}
        yield AgentEvent("meta", {"conversation_id": conversation_id, "model": self.engine.model,
                                  "engine": self.engine.name,
                                  "prompt_version": self.s.prompt_version})
        try:
            async for ev in self.engine.stream(system, history, guard):
                if ev.type == "token":
                    st.text += ev.data["text"]
                elif ev.type == "usage":
                    st.input_tokens += ev.data["input_tokens"]
                    st.output_tokens += ev.data["output_tokens"]
                    await self._record_usage(conversation_id, ev.data["input_tokens"],
                                             ev.data["output_tokens"])
                    continue
                elif ev.type == "finish":
                    st.finish_reason = ev.data["reason"]
                    continue
                elif ev.type == "tool_start":
                    tool_args[ev.data["id"]] = ev.data["arguments"]
                elif ev.type == "tool_end":
                    await self._save(conversation_id, "tool", "", {
                        "tool": ev.data["name"], "arguments": tool_args.get(ev.data["id"]),
                        "ok": ev.data["ok"], "error": ev.data["error"],
                        "duration_ms": ev.data["duration_ms"],
                    })
                yield ev
            st.tool_calls = guard.calls
        except LLMError as exc:
            st.error = exc.code
            log(logger, logging.WARNING, "provider error", code=exc.code)
            yield AgentEvent("error", {"code": exc.code, "message": exc.user_message,
                                       "retryable": exc.retryable})
        except (asyncio.CancelledError, GeneratorExit):
            st.interrupted = True
            raise
        finally:
            st.tool_calls = guard.calls
            await asyncio.shield(self._finish(conversation_id, st))

        if st.error is None:
            yield AgentEvent("done", {
                "finish_reason": st.finish_reason,
                "usage": {"input_tokens": st.input_tokens, "output_tokens": st.output_tokens,
                          "cost_usd_estimate": self.estimate_cost(st.input_tokens,
                                                                  st.output_tokens)},
            })

    async def _record_usage(self, conversation_id: str, inp: int, out: int) -> None:
        async with self.db.sessionmaker() as s:
            s.add(UsageRecord(kind="chat", model=self.engine.model, user_id=self.user_id,
                              conversation_id=conversation_id, input_tokens=inp,
                              output_tokens=out, cost_usd_estimate=self.estimate_cost(inp, out)))
            await s.commit()

    async def _save(self, conversation_id: str, role: str, content: str,
                    meta: dict[str, Any] | None) -> None:
        async with self.db.sessionmaker() as s:
            s.add(Message(conversation_id=conversation_id, role=role, content=content,
                          meta=meta))
            conv = await s.get(Conversation, conversation_id)
            if conv is not None:
                conv.updated_at = datetime.now(UTC)
            await s.commit()

    async def _finish(self, conversation_id: str, st: TurnState) -> None:
        meta = {"prompt_version": self.s.prompt_version, "model": self.engine.model,
                "engine": self.engine.name,
                "finish_reason": st.finish_reason, "tool_calls": st.tool_calls,
                "interrupted": st.interrupted, "error": st.error}
        try:
            if st.text:
                await self._save(conversation_id, "assistant", st.text, meta)
            elif st.error or st.interrupted:
                await self._save(conversation_id, "error", "", meta)
        except Exception:
            logger.exception("failed to persist assistant turn")
        log(logger, logging.INFO, "turn finished", conversation_id=conversation_id,
            input_tokens=st.input_tokens, output_tokens=st.output_tokens,
            tool_calls=st.tool_calls, interrupted=st.interrupted, error=st.error,
            **({"reply": st.text} if self.s.log_content else {}))


def _title(text: str) -> str:
    t = " ".join(text.split())
    return t[:60] + ("…" if len(t) > 60 else "") or "New conversation"
