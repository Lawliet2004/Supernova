"""Agent engine contract and the per-turn tool guard shared by every engine.

An engine runs one assistant turn: it streams model output, executes tool calls through a
``TurnGuard`` and yields ``AgentEvent``s. Persistence, budgets, history and the public event
contract live in ``AgentRunner`` so they stay identical whichever engine is configured.

Events an engine yields:
* public: ``token``, ``tool_start``, ``tool_end`` (forwarded to the client)
* internal: ``usage`` {input_tokens, output_tokens}, ``finish`` {reason} (consumed by runner)
Provider failures are raised as ``LLMError``.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.agent.runner_events import AgentEvent
from app.config import Settings
from app.tools.base import ToolContext
from app.tools.registry import ToolCallError, ToolRegistry, ToolResult


@dataclass
class TurnGuard:
    """Tool-call guardrails for one turn. Every tool call from any engine goes through here."""

    registry: ToolRegistry
    settings: Settings
    ctx: ToolContext
    calls: int = 0
    seen: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.ctx.caller = "agent"  # enforced here so no engine can forget it

    async def call(self, name: str, raw_args: str | dict[str, Any] | None) -> ToolResult:
        self.calls += 1
        if self.calls > self.settings.max_tool_calls_per_turn:
            return refuse(name, "tool_limit", "Tool call limit for this turn reached. Answer "
                          "with the information you already have.")
        key = f"{name}:{canonical_args(raw_args)}"
        self.seen[key] = self.seen.get(key, 0) + 1
        if self.seen[key] > 2:
            return refuse(name, "duplicate_call", "You already made this exact call. Use the "
                          "earlier result instead of repeating it.")
        return await self.registry.execute(name, raw_args, self.ctx)


class AgentEngine(Protocol):
    name: str
    model: str

    def stream(self, system: str, history: list[dict[str, Any]],
               guard: TurnGuard) -> AsyncIterator[AgentEvent]: ...


def tool_start_event(call_id: str, name: str, raw_args: str | dict[str, Any] | None) -> AgentEvent:
    return AgentEvent("tool_start", {"id": call_id, "name": name,
                                     "arguments": safe_args(raw_args)})


def tool_end_event(call_id: str, name: str, r: ToolResult) -> AgentEvent:
    return AgentEvent("tool_end", {
        "id": call_id, "name": name, "ok": r.ok, "data": r.data,
        "error": r.error.model_dump(exclude_none=True) if r.error else None,
        "duration_ms": r.duration_ms,
    })


def refuse(name: str, code: str, msg: str) -> ToolResult:
    return ToolResult(tool=name, ok=False, error=ToolCallError(code=code, message=msg))


def safe_args(raw: str | dict[str, Any] | None) -> Any:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return {"_raw": raw[:500]}


def canonical_args(raw: str | dict[str, Any] | None) -> str:
    try:
        obj = raw if isinstance(raw, dict) else json.loads(raw or "{}")
        return json.dumps(obj, sort_keys=True, default=str)
    except (json.JSONDecodeError, TypeError):
        return str(raw)
