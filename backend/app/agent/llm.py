"""LLM provider abstraction.

The agent talks to ``LLMClient``; ``OpenAIChatClient`` is the production implementation and
``ScriptedLLM`` (in tests) replays canned responses. Provider exceptions are normalised into
``LLMError`` with a user-safe message so nothing provider-specific leaks to the UI.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

import openai

from app.config import Settings


@dataclass
class TextDelta:
    text: str


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: str


@dataclass
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass
class Finish:
    reason: str


LLMEvent = TextDelta | ToolCallRequest | Usage | Finish


class LLMError(Exception):
    def __init__(self, code: str, user_message: str, *, retryable: bool = False) -> None:
        super().__init__(user_message)
        self.code = code
        self.user_message = user_message
        self.retryable = retryable


class LLMClient(Protocol):
    model: str

    def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        max_tokens: int,
    ) -> AsyncIterator[LLMEvent]: ...


def map_openai_error(exc: Exception) -> LLMError:
    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
        return LLMError("provider_auth", "The AI provider rejected the API key. Check "
                        "OPENAI_API_KEY on the server.")
    if isinstance(exc, openai.RateLimitError):
        return LLMError("provider_rate_limited", "The AI provider is rate limiting or the "
                        "account is out of credit. Try again shortly.", retryable=True)
    if isinstance(exc, openai.APITimeoutError):
        return LLMError("provider_timeout", "The AI provider took too long to respond.",
                        retryable=True)
    if isinstance(exc, openai.APIConnectionError):
        return LLMError("provider_unreachable", "Could not reach the AI provider.",
                        retryable=True)
    if isinstance(exc, openai.BadRequestError):
        return LLMError("provider_bad_request", "The AI provider rejected the request.")
    if isinstance(exc, openai.InternalServerError):
        return LLMError("provider_unavailable", "The AI provider is having problems.",
                        retryable=True)
    return LLMError("provider_error", "The AI provider returned an unexpected error.")


class OpenAIChatClient:
    def __init__(self, settings: Settings, http_client: Any | None = None) -> None:
        if not settings.openai_configured:
            raise LLMError("provider_not_configured",
                           "No OpenAI API key is configured on the server.")
        assert settings.openai_api_key is not None
        self.model = settings.chat_model
        self._client = openai.AsyncOpenAI(
            api_key=settings.openai_api_key.get_secret_value(),
            base_url=settings.openai_base_url,
            timeout=settings.openai_timeout_s,
            max_retries=settings.openai_max_retries,  # SDK retries 429/5xx with backoff
            http_client=http_client,  # injectable for tests (SDK 3.x uses httpx2)
        )

    @property
    def raw(self) -> openai.AsyncOpenAI:
        return self._client

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        max_tokens: int,
    ) -> AsyncIterator[LLMEvent]:
        kwargs: dict[str, Any] = {
            "model": self.model, "messages": messages, "stream": True,
            "stream_options": {"include_usage": True}, "max_completion_tokens": max_tokens,
        }
        if self.model == "gpt-6-luna":
            # Chat Completions supports Luna tool calling with reasoning disabled.
            kwargs["reasoning_effort"] = "none"
        if tools:
            kwargs["tools"] = tools
            kwargs["parallel_tool_calls"] = True
        try:
            stream = await self._client.chat.completions.create(**kwargs)
            calls: dict[int, dict[str, str]] = {}
            finish = "stop"
            async for chunk in stream:
                if chunk.usage:
                    yield Usage(chunk.usage.prompt_tokens, chunk.usage.completion_tokens)
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                delta = choice.delta
                if delta and delta.content:
                    yield TextDelta(delta.content)
                for tc in (delta.tool_calls or []) if delta else []:
                    slot = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name:
                        slot["name"] += tc.function.name
                    if tc.function and tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
                if choice.finish_reason:
                    finish = choice.finish_reason
            for i in sorted(calls):
                c = calls[i]
                yield ToolCallRequest(id=c["id"] or f"call_{i}", name=c["name"],
                                      arguments=c["arguments"])
            yield Finish(finish)
        except openai.OpenAIError as exc:
            raise map_openai_error(exc) from exc
