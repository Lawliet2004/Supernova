"""LangGraph engine: a LangChain ``create_agent`` graph with Jarvis guardrails as middleware.

Graph:  model ──(tool calls?)──► tools ──► model … ──► END

* Tools are exposed to LangChain with their JSON schema only. Execution is intercepted by
  ``JarvisGuardrails.awrap_tool_call`` and routed through ``TurnGuard`` → ``ToolRegistry``,
  so validation, timeouts, retries, the per-turn cap and duplicate refusal are exactly the
  same as in the native engine. LangChain never validates or runs tool code itself.
* ``awrap_model_call`` counts model calls and strips tools from the last allowed call so the
  turn always ends with an answer instead of a recursion error.
* Tool start/end events are emitted with LangGraph's custom stream writer; tokens and usage
  come from the ``messages`` stream.
* The graph is compiled once per process; per-turn state travels in ``runtime.context``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, cast

import openai
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ModelRequest,
    ModelResponse,
    ToolCallRequest,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.config import get_stream_writer
from langgraph.errors import GraphRecursionError
from langgraph.runtime import Runtime
from langgraph.types import Command

from app.agent.engine import TurnGuard, tool_end_event, tool_start_event
from app.agent.llm import LLMError, map_openai_error
from app.agent.runner_events import AgentEvent
from app.config import Settings
from app.tools.registry import ToolRegistry

RAW_ARGS_KEY = "__raw_arguments__"


@dataclass
class TurnContext:
    guard: TurnGuard
    max_model_calls: int
    model_calls: int = 0


def _turn(runtime: Runtime[TurnContext] | Any) -> TurnContext:
    ctx = runtime.context
    if not isinstance(ctx, TurnContext):
        raise RuntimeError("LangGraph engine invoked without a TurnContext")
    return ctx


class JarvisGuardrails(AgentMiddleware[AgentState[Any], TurnContext]):
    async def awrap_model_call(
        self, request: ModelRequest[TurnContext],
        handler: Callable[[ModelRequest[TurnContext]], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        ctx = _turn(request.runtime)
        ctx.model_calls += 1
        if ctx.model_calls >= ctx.max_model_calls:
            request = request.override(tools=[])  # final call: must answer in text
        return await handler(request)

    async def aafter_model(self, state: AgentState[Any],
                           runtime: Runtime[TurnContext]) -> dict[str, Any] | None:
        """Turn unparseable tool calls into normal ones carrying the raw string, so the
        registry answers "invalid_json" to the model instead of the call being dropped
        (which would leave an unanswered tool_call_id and break the next request)."""
        last = state["messages"][-1]
        if not isinstance(last, AIMessage) or not last.invalid_tool_calls:
            return None
        fixed = last.model_copy(update={
            "tool_calls": [*last.tool_calls, *[
                {"name": c.get("name") or "unknown", "id": c.get("id") or f"invalid_{i}",
                 "args": {RAW_ARGS_KEY: c.get("args") or ""}, "type": "tool_call"}
                for i, c in enumerate(last.invalid_tool_calls)]],
            "invalid_tool_calls": [],
        })
        return {"messages": [fixed]}

    async def awrap_tool_call(
        self, request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        ctx = _turn(request.runtime)
        call = request.tool_call
        name, call_id = call["name"], call["id"] or ""
        args: Any = call.get("args") or {}
        raw: str | dict[str, Any] = args[RAW_ARGS_KEY] if isinstance(args, dict) and \
            RAW_ARGS_KEY in args else args
        write = get_stream_writer()
        write(tool_start_event(call_id, name, raw))
        result = await ctx.guard.call(name, raw)
        write(tool_end_event(call_id, name, result))
        return ToolMessage(content=result.for_model(), tool_call_id=call_id, name=name,
                           status="success" if result.ok else "error")


def _schema_only_tools(registry: ToolRegistry) -> list[BaseTool]:
    async def _never(**_: Any) -> str:  # execution is always intercepted by the middleware
        raise RuntimeError("tool executed outside JarvisGuardrails")

    return [
        StructuredTool.from_function(coroutine=_never, name=t["name"],
                                     description=t["description"],
                                     args_schema=t["input_schema"])
        for t in registry.describe(caller="agent")
    ]


def build_chat_openai(settings: Settings, http_client: Any | None = None) -> BaseChatModel:
    from langchain_openai import ChatOpenAI

    if not settings.openai_configured:
        raise LLMError("provider_not_configured", "No OpenAI API key is configured on the server.")
    assert settings.openai_api_key is not None
    return ChatOpenAI(
        model=settings.chat_model,
        reasoning_effort="none" if settings.chat_model == "gpt-6-luna" else None,
        use_responses_api=False if settings.chat_model == "gpt-6-luna" else None,
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        timeout=settings.openai_timeout_s,
        max_retries=settings.openai_max_retries,
        max_completion_tokens=settings.max_output_tokens,
        stream_usage=True,
        streaming=True,
        http_async_client=http_client,
    )


class LangGraphEngine:
    name = "langgraph"

    def __init__(self, settings: Settings, model: BaseChatModel, registry: ToolRegistry,
                 model_name: str) -> None:
        self.s = settings
        self.model = model_name
        self.chat_model = model
        self.graph = create_agent(
            model=model,
            tools=_schema_only_tools(registry),
            middleware=[JarvisGuardrails()],
            context_schema=TurnContext,
            name="jarvis",
        )

    async def stream(self, system: str, history: list[dict[str, Any]],
                     guard: TurnGuard) -> AsyncIterator[AgentEvent]:
        msgs: list[BaseMessage] = [
            HumanMessage(content=m["content"]) if m["role"] == "user"
            else AIMessage(content=m["content"]) for m in history
        ]
        ctx = TurnContext(guard=guard, max_model_calls=self.s.max_tool_iterations)
        # Each model call + tool round is a few supersteps; this is only a backstop since
        # the middleware already forces an answer on the last allowed model call.
        config: RunnableConfig = {"recursion_limit": self.s.max_tool_iterations * 4 + 10}
        state = cast(Any, {"messages": [SystemMessage(content=system), *msgs]})
        try:
            async for mode, payload in self.graph.astream(
                state, config=config, context=ctx, stream_mode=["messages", "custom"],
            ):
                if mode == "custom":
                    if isinstance(payload, AgentEvent):
                        yield payload
                    continue
                chunk, _meta = cast(tuple[Any, dict[str, Any]], payload)
                if not isinstance(chunk, AIMessageChunk):
                    continue  # ToolMessages etc. are reported via custom events
                if chunk.text:
                    yield AgentEvent("token", {"text": chunk.text})
                if chunk.usage_metadata:
                    yield AgentEvent("usage", {
                        "input_tokens": chunk.usage_metadata.get("input_tokens", 0),
                        "output_tokens": chunk.usage_metadata.get("output_tokens", 0)})
                reason = (chunk.response_metadata or {}).get("finish_reason")
                if reason:
                    yield AgentEvent("finish", {"reason": reason})
        except openai.OpenAIError as exc:
            raise map_openai_error(exc) from exc
        except GraphRecursionError as exc:
            raise LLMError("agent_loop_limit", "The assistant took too many steps. Try a "
                           "simpler request.") from exc


def describe_graph(engine: LangGraphEngine) -> str:
    """Mermaid source of the compiled graph (handy for docs and debugging)."""
    return str(engine.graph.get_graph().draw_mermaid())


__all__ = ["LangGraphEngine", "build_chat_openai", "describe_graph"]
