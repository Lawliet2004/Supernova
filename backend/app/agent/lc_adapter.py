"""Expose any ``LLMClient`` as a LangChain chat model.

Production uses ``langchain_openai.ChatOpenAI`` directly. This adapter lets the LangGraph
engine run on the same scripted fakes as the native engine, so both engines are held to one
behavioural test suite, and lets non-OpenAI ``LLMClient`` implementations plug in later.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.language_models.chat_models import agenerate_from_stream
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ConfigDict

from app.agent.llm import Finish, LLMClient, TextDelta, ToolCallRequest, Usage


def to_openai_messages(messages: Sequence[BaseMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if isinstance(m, SystemMessage):
            out.append({"role": "system", "content": m.text})
        elif isinstance(m, HumanMessage):
            out.append({"role": "user", "content": m.text})
        elif isinstance(m, AIMessage):
            msg: dict[str, Any] = {"role": "assistant", "content": m.text or None}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {"id": tc["id"], "type": "function",
                     "function": {"name": tc["name"], "arguments": json.dumps(tc["args"])}}
                    for tc in m.tool_calls
                ]
            out.append(msg)
        elif isinstance(m, ToolMessage):
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.text})
    return out


class LLMClientChatModel(BaseChatModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    client: Any  # LLMClient (Protocol; not a pydantic-validatable type)
    max_tokens: int = 1024
    bound_tools: list[dict[str, Any]] | None = None

    @property
    def _llm_type(self) -> str:
        return "jarvis-llmclient"

    @property
    def model_name(self) -> str:
        return str(getattr(self.client, "model", "unknown"))

    def bind_tools(
        self, tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *, tool_choice: str | None = None, **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        specs = [convert_to_openai_tool(t) for t in tools]
        return self.model_copy(update={"bound_tools": specs or None})

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None,
                  run_manager: CallbackManagerForLLMRun | None = None,
                  **kwargs: Any) -> ChatResult:
        raise NotImplementedError("LLMClientChatModel is async-only")

    def _stream(self, messages: list[BaseMessage], stop: list[str] | None = None,
                run_manager: CallbackManagerForLLMRun | None = None,
                **kwargs: Any) -> Iterator[ChatGenerationChunk]:
        raise NotImplementedError("LLMClientChatModel is async-only")

    async def _agenerate(self, messages: list[BaseMessage], stop: list[str] | None = None,
                         run_manager: AsyncCallbackManagerForLLMRun | None = None,
                         **kwargs: Any) -> ChatResult:
        return await agenerate_from_stream(self._astream(messages, stop, run_manager, **kwargs))

    async def _astream(self, messages: list[BaseMessage], stop: list[str] | None = None,
                       run_manager: AsyncCallbackManagerForLLMRun | None = None,
                       **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        client: LLMClient = self.client
        index = 0
        async for ev in client.stream(to_openai_messages(messages), self.bound_tools,
                                      self.max_tokens):
            if isinstance(ev, TextDelta):
                chunk = AIMessageChunk(content=ev.text)
            elif isinstance(ev, ToolCallRequest):
                chunk = AIMessageChunk(content="", tool_call_chunks=[
                    {"name": ev.name, "args": ev.arguments, "id": ev.id, "index": index}])
                index += 1
            elif isinstance(ev, Usage):
                chunk = AIMessageChunk(content="", usage_metadata={
                    "input_tokens": ev.input_tokens, "output_tokens": ev.output_tokens,
                    "total_tokens": ev.input_tokens + ev.output_tokens})
            elif isinstance(ev, Finish):
                chunk = AIMessageChunk(content="",
                                       response_metadata={"finish_reason": ev.reason})
            else:
                continue
            gen = ChatGenerationChunk(message=chunk)
            if run_manager and isinstance(ev, TextDelta):
                await run_manager.on_llm_new_token(ev.text, chunk=gen)
            yield gen
