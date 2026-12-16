"""Live tests against the real OpenAI API. Costs a fraction of a cent per run.

Run with:  JARVIS_LIVE_TESTS=1 pytest -m live
Uses OPENAI_API_KEY from the environment or the repo-root .env file.
"""

from __future__ import annotations

import os

import httpx
import pytest

from app.agent.llm import OpenAIChatClient
from app.agent.runner import AgentRunner
from app.config import Settings
from app.db import Database
from app.services import build_engine, build_registry
from app.tools.base import ToolContext
from app.voice import OpenAIVoice

pytestmark = pytest.mark.live


def _live_settings(tmp_path, **kw) -> Settings:  # type: ignore[no-untyped-def]
    if os.environ.get("JARVIS_LIVE_TESTS") != "1":
        pytest.skip("set JARVIS_LIVE_TESTS=1 to run live OpenAI tests")
    s = Settings(env="test", database_url=f"sqlite+aiosqlite:///{(tmp_path / 'l.db').as_posix()}",
                 auto_migrate=False, static_dir=None, daily_token_budget=0, **kw)
    if not s.openai_configured:
        pytest.skip("OPENAI_API_KEY not configured")
    return s


@pytest.mark.parametrize("engine", ["langgraph", "native"])
async def test_live_agent_uses_tool(tmp_path, engine: str) -> None:  # type: ignore[no-untyped-def]
    s = _live_settings(tmp_path, agent_engine=engine)
    db = Database(s.database_url)
    await db.create_all()
    reg = build_registry(s)
    async with httpx.AsyncClient() as http:
        runner = AgentRunner(s, db, reg, build_engine(s, reg),
                             ToolContext(http=http, user_agent="test"))
        conv = await runner.prepare(None, "Use the calculator: what is 1234 * 5678?")
        events = [e async for e in runner.run(conv)]
    await db.dispose()
    types = [e.type for e in events]
    assert "error" not in types, events
    ends = [e for e in events if e.type == "tool_end"]
    assert ends and ends[0].data["name"] == "calculator" and ends[0].data["ok"]
    text = "".join(e.data["text"] for e in events if e.type == "token").replace(",", "")
    assert "7006652" in text
    assert events[-1].type == "done" and events[-1].data["usage"]["input_tokens"] > 0


@pytest.mark.parametrize("engine", ["langgraph", "native"])
async def test_live_asks_instead_of_guessing(tmp_path, engine: str) -> None:  # type: ignore[no-untyped-def]
    """Missing required inputs: the model must not run the tool with invented values."""
    s = _live_settings(tmp_path, agent_engine=engine)
    db = Database(s.database_url)
    await db.create_all()
    reg = build_registry(s)
    async with httpx.AsyncClient() as http:
        runner = AgentRunner(s, db, reg, build_engine(s, reg),
                             ToolContext(http=http, user_agent="test"))
        conv = await runner.prepare(None, "What's my cash runway?")
        events = [e async for e in runner.run(conv)]
    await db.dispose()
    ok_runway = [e for e in events if e.type == "tool_end" and e.data["name"] == "cash_runway"
                 and e.data["ok"]]
    assert not ok_runway, "model invented financial inputs"


async def test_live_tts_then_stt_roundtrip(tmp_path) -> None:  # type: ignore[no-untyped-def]
    s = _live_settings(tmp_path)
    voice = OpenAIVoice(s, OpenAIChatClient(s).raw)
    audio = b"".join([c async for c in voice.speak("Good morning, Jarvis.", "alloy")])
    assert len(audio) > 1000
    text = await voice.transcribe(audio, "speech.mp3", "en")
    assert "morning" in text.lower()
