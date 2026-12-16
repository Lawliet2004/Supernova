"""Production clients (ChatOpenAI for LangGraph, OpenAIChatClient for native) against a mocked
OpenAI HTTP API. Exercises the real SDK request/stream parsing without a key or network."""

from __future__ import annotations

import json
from typing import Any

import httpx
import httpx2
import pytest

from app.agent.runner import AgentRunner
from app.agent.runner_events import AgentEvent
from app.config import Settings
from app.db import Database
from app.services import build_engine, build_registry
from app.tools.base import ToolContext


class MockOpenAI:
    """httpx2 transport standing in for the OpenAI API (SDK 3.x uses httpx2, not httpx)."""

    def __init__(self, *responses: httpx2.Response) -> None:
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        assert request.url.path.endswith("/chat/completions")
        self.requests.append(request)
        return self.responses.pop(0)

    def client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler))

    def body(self, i: int) -> dict[str, Any]:
        return json.loads(self.requests[i].content)


@pytest.fixture(params=["langgraph", "native"])
def engine_name(request: pytest.FixtureRequest) -> str:
    return str(request.param)


def sse(*chunks: dict[str, Any]) -> httpx2.Response:
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})


def chunk(delta: dict[str, Any] | None = None, finish: str | None = None,
          usage: dict[str, int] | None = None) -> dict[str, Any]:
    c: dict[str, Any] = {"id": "chatcmpl-1", "object": "chat.completion.chunk", "created": 1,
                         "model": "gpt-4.1-mini", "choices": []}
    if delta is not None or finish is not None:
        c["choices"] = [{"index": 0, "delta": delta or {}, "finish_reason": finish}]
    if usage is not None:
        c["usage"] = {**usage, "total_tokens": sum(usage.values())}
    return c


def tool_call_response() -> httpx2.Response:
    return sse(
        chunk({"role": "assistant", "content": None, "tool_calls": [{
            "index": 0, "id": "call_abc", "type": "function",
            "function": {"name": "calculator", "arguments": ""}}]}),
        chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"expression": '}}]}),
        chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"6*7"}'}}]}),
        chunk(finish="tool_calls"),
        chunk(usage={"prompt_tokens": 50, "completion_tokens": 12}),
    )


def text_response(*parts: str) -> httpx2.Response:
    return sse(chunk({"role": "assistant", "content": ""}),
               *[chunk({"content": p}) for p in parts], chunk(finish="stop"),
               chunk(usage={"prompt_tokens": 70, "completion_tokens": 5}))


async def run_turn(settings: Settings, db: Database, http: httpx.AsyncClient,
                   text: str, api: MockOpenAI) -> list[AgentEvent]:
    reg = build_registry(settings)
    engine = build_engine(settings, reg, openai_http_client=api.client())
    runner = AgentRunner(settings, db, reg, engine,
                         ToolContext(http=http, user_agent="t"))
    conv = await runner.prepare(None, text)
    return [e async for e in runner.run(conv)]


@pytest.fixture
def live_like(make_settings) -> Settings:
    return make_settings(OPENAI_API_KEY="sk-test-not-real", openai_max_retries=0)


@pytest.mark.parametrize("model,input_price,output_price", [
    ("gpt-4.1-mini", 0.40, 1.60),
    ("gpt-6-luna", 0.10, 0.50),
])
async def test_tool_call_roundtrip_over_http(live_like: Settings, db: Database,
                                             http: httpx.AsyncClient, model: str,
                                             input_price: float, output_price: float) -> None:
    live_like = live_like.model_copy(update={"chat_model": model,
                                             "price_input_per_mtok": input_price,
                                             "price_output_per_mtok": output_price})
    api = MockOpenAI(tool_call_response(), text_response("It is ", "42."))
    events = await run_turn(live_like, db, http, "what is 6*7", api)
    types = [e.type for e in events]
    assert "error" not in types, events
    end = next(e for e in events if e.type == "tool_end")
    assert end.data["ok"] and end.data["data"]["result"] == 42
    assert "".join(e.data["text"] for e in events if e.type == "token") == "It is 42."
    assert events[-1].data["usage"] == {"input_tokens": 120, "output_tokens": 17,
                                        "cost_usd_estimate": pytest.approx(
                                            120 / 1e6 * input_price + 17 / 1e6 * output_price)}

    assert len(api.requests) == 2
    first = api.body(0)
    assert first["model"] == model and first["stream"] is True
    if model == "gpt-6-luna":
        assert all(api.body(i)["reasoning_effort"] == "none" for i in range(2))
    else:
        assert "reasoning_effort" not in first
    assert first["stream_options"] == {"include_usage": True}
    assert first["max_completion_tokens"] == live_like.max_output_tokens
    calc = next(t for t in first["tools"] if t["function"]["name"] == "calculator")
    assert calc["function"]["parameters"]["required"] == ["expression"]
    assert api.requests[0].headers["authorization"] == "Bearer sk-test-not-real"

    second = api.body(1)["messages"]
    assert second[-2]["role"] == "assistant"
    assert second[-2]["tool_calls"][0]["id"] == "call_abc"
    assert second[-1] == {"role": "tool", "tool_call_id": "call_abc",
                          "content": second[-1]["content"]}
    assert json.loads(second[-1]["content"])["data"]["result"] == 42


@pytest.mark.parametrize("status,code", [(401, "provider_auth"),
                                         (429, "provider_rate_limited"),
                                         (500, "provider_unavailable")])
async def test_provider_errors_are_mapped(live_like: Settings, db: Database,
                                          http: httpx.AsyncClient, status: int,
                                          code: str) -> None:
    api = MockOpenAI(httpx2.Response(status, json={"error": {"message": "nope", "type": "x",
                                                             "code": "x"}}))
    events = await run_turn(live_like, db, http, "hi", api)
    assert events[-1].type == "error" and events[-1].data["code"] == code
    assert "nope" not in events[-1].data["message"]  # provider text never leaks to users
