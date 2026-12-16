"""Dependency-light engine: a hand-written tool loop on top of ``LLMClient``.

Kept as a fallback (``JARVIS_AGENT_ENGINE=native``) and as a reference implementation the
LangGraph engine is tested against.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from app.agent.engine import TurnGuard, tool_end_event, tool_start_event
from app.agent.llm import Finish, LLMClient, TextDelta, ToolCallRequest, Usage
from app.agent.runner_events import AgentEvent
from app.config import Settings


class NativeEngine:
    name = "native"

    def __init__(self, settings: Settings, llm: LLMClient) -> None:
        self.s = settings
        self.llm = llm
        self.model = llm.model

    async def stream(self, system: str, history: list[dict[str, Any]],
                     guard: TurnGuard) -> AsyncIterator[AgentEvent]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}, *history]
        tools = guard.registry.openai_specs()
        for iteration in range(1, self.s.max_tool_iterations + 1):
            last = iteration == self.s.max_tool_iterations  # final call: answer, no tools
            requested: list[ToolCallRequest] = []
            step_text = ""
            async for ev in self.llm.stream(messages, None if last else tools,
                                            self.s.max_output_tokens):
                if isinstance(ev, TextDelta):
                    step_text += ev.text
                    yield AgentEvent("token", {"text": ev.text})
                elif isinstance(ev, ToolCallRequest):
                    requested.append(ev)
                elif isinstance(ev, Usage):
                    yield AgentEvent("usage", {"input_tokens": ev.input_tokens,
                                               "output_tokens": ev.output_tokens})
                elif isinstance(ev, Finish):
                    yield AgentEvent("finish", {"reason": ev.reason})
            if not requested:
                return

            messages.append({
                "role": "assistant", "content": step_text or None,
                "tool_calls": [{"id": c.id, "type": "function",
                                "function": {"name": c.name, "arguments": c.arguments}}
                               for c in requested],
            })
            for c in requested:
                yield tool_start_event(c.id, c.name, c.arguments)
            results = await asyncio.gather(*(guard.call(c.name, c.arguments) for c in requested))
            for c, r in zip(requested, results, strict=True):
                messages.append({"role": "tool", "tool_call_id": c.id, "content": r.for_model()})
                yield tool_end_event(c.id, c.name, r)
