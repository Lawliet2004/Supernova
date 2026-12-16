"""LangGraph-specific checks. Behavioural parity with the native engine lives in
test_agent.py, which runs every test against both engines."""

from __future__ import annotations

import pytest

from app.agent.engines.langgraph_engine import LangGraphEngine, describe_graph
from app.agent.lc_adapter import LLMClientChatModel
from app.agent.llm import LLMError
from app.config import Settings
from app.services import build_engine, build_registry
from tests.conftest import ScriptedLLM


def test_graph_shape(settings: Settings) -> None:
    reg = build_registry(settings)
    engine = build_engine(settings, reg, ScriptedLLM())
    assert isinstance(engine, LangGraphEngine)
    mermaid = describe_graph(engine)
    assert "model" in mermaid and "tools" in mermaid


def test_production_engine_uses_chat_openai(make_settings) -> None:
    from langchain_openai import ChatOpenAI

    s = make_settings(OPENAI_API_KEY="sk-test-not-real", max_output_tokens=321,
                      openai_max_retries=4, chat_model="gpt-4.1-mini")
    engine = build_engine(s, build_registry(s))
    assert isinstance(engine, LangGraphEngine) and engine.model == "gpt-4.1-mini"
    chat = engine.chat_model
    assert isinstance(chat, ChatOpenAI)
    assert chat.model_name == "gpt-4.1-mini"
    assert chat.max_tokens == 321  # sent as max_completion_tokens
    assert chat.stream_usage is True and chat.streaming is True
    assert chat.max_retries == 4
    assert "sk-test-not-real" not in repr(chat)


def test_no_key_means_clear_error(settings: Settings) -> None:
    with pytest.raises(LLMError) as e:
        build_engine(settings, build_registry(settings))
    assert e.value.code == "provider_not_configured"


def test_native_engine_selectable(make_settings) -> None:
    from app.agent.engines.native import NativeEngine

    s = make_settings(agent_engine="native")
    assert isinstance(build_engine(s, build_registry(s), ScriptedLLM()), NativeEngine)


async def test_adapter_is_async_only() -> None:
    m = LLMClientChatModel(client=ScriptedLLM())
    with pytest.raises(NotImplementedError):
        m.invoke("hi")
