from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.agent.llm import Finish, LLMError, LLMEvent, TextDelta, ToolCallRequest, Usage
from app.config import Settings
from app.db import Database
from app.main import create_app
from app.security import RateLimiter
from app.services import Services, build_registry


class ScriptedLLM:
    """Replays one scripted list of events per ``stream`` call and records the inputs."""

    model = "scripted-model"

    def __init__(self, turns: list[list[LLMEvent | Exception]] | None = None,
                 default: list[LLMEvent] | None = None) -> None:
        self.turns = list(turns or [])
        self.default = default
        self.calls: list[dict[str, Any]] = []

    async def stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
                     max_tokens: int) -> AsyncIterator[LLMEvent]:
        self.calls.append({"messages": json.loads(json.dumps(messages)), "tools": tools,
                           "max_tokens": max_tokens})
        script = self.turns.pop(0) if self.turns else (self.default or [TextDelta("ok"),
                                                                         Finish("stop")])
        for ev in script:
            if isinstance(ev, Exception):
                raise ev
            yield ev


def text_turn(text: str, inp: int = 10, out: int = 5) -> list[LLMEvent | Exception]:
    return [TextDelta(text), Usage(inp, out), Finish("stop")]


def tool_turn(*calls: tuple[str, str | dict[str, Any]]) -> list[LLMEvent | Exception]:
    evs: list[LLMEvent | Exception] = []
    for i, (name, args) in enumerate(calls):
        evs.append(ToolCallRequest(id=f"call_{i}_{name}", name=name,
                                   arguments=args if isinstance(args, str) else json.dumps(args)))
    evs += [Usage(20, 8), Finish("tool_calls")]
    return evs


class FakeVoice:
    def __init__(self) -> None:
        self.transcribed: list[tuple[int, str, str | None]] = []

    async def transcribe(self, audio: bytes, filename: str, language: str | None) -> str:
        self.transcribed.append((len(audio), filename, language))
        return "hola Jarvis"

    async def speak(self, text: str, voice: str) -> AsyncIterator[bytes]:
        yield b"ID3fake"
        yield b"mp3data"


@pytest.fixture
def engine_name() -> str:
    """Agent engine under test. test_agent.py overrides this to run on every engine."""
    return "langgraph"


@pytest.fixture
def make_settings(tmp_path: Path, engine_name: str) -> Callable[..., Settings]:
    def _make(**overrides: Any) -> Settings:
        base: dict[str, Any] = {
            "env": "test", "agent_engine": engine_name,
            "database_url": f"sqlite+aiosqlite:///{(tmp_path / 't.db').as_posix()}",
            "auto_migrate": False, "static_dir": None, "rate_limit_per_minute": 0,
            "daily_token_budget": 0, "log_level": "WARNING",
            # Unresolvable on purpose: a test can never reach the real OpenAI API.
            "openai_base_url": "https://openai.test.invalid/v1",
        }
        base.update(overrides)
        base.setdefault("OPENAI_API_KEY", None)
        # Most tests exercise features, not sign-in: without an auth choice of their own they
        # run with auth off (auto would otherwise pick built-in accounts).
        if not {"auth_provider", "access_token", "FIREBASE_PROJECT_ID"} & overrides.keys():
            base["auth_provider"] = "none"
        base.setdefault("auth_scrypt_log_n", 10)  # fast hashing in tests
        # _env_file=None: never pick up the developer's real .env (and key) in tests.
        return Settings(_env_file=None, **base)
    return _make


@pytest.fixture
def settings(make_settings: Callable[..., Settings]) -> Settings:
    return make_settings()


@pytest.fixture
async def db(settings: Settings) -> AsyncIterator[Database]:
    d = Database(settings.database_url)
    await d.create_all()
    yield d
    await d.dispose()


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as c:
        yield c


@pytest.fixture
def llm() -> ScriptedLLM:
    return ScriptedLLM()


@pytest.fixture
async def make_client(make_settings: Callable[..., Settings], http: httpx.AsyncClient):  # type: ignore[no-untyped-def]
    """Build (client, services) for an app with the given settings overrides."""
    created: list[tuple[httpx.AsyncClient, Database]] = []

    async def _make(llm: ScriptedLLM | None = None, voice: FakeVoice | None = None,
                    no_llm: bool = False, **overrides: Any) -> tuple[httpx.AsyncClient, Services]:
        s = make_settings(**overrides)
        d = Database(s.database_url)
        await d.create_all()
        svc = Services(settings=s, db=d, registry=build_registry(s), http=http,
                       limiter=RateLimiter(s.rate_limit_per_minute),
                       llm_factory=None if no_llm else (lambda: llm or ScriptedLLM()),
                       voice_factory=(lambda: voice) if voice else None)
        app = create_app(s, services=svc)
        app.state.services = svc  # ASGITransport does not run lifespan
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                   base_url="http://test")
        created.append((client, d))
        return client, svc

    yield _make
    for client, d in created:
        await client.aclose()
        await d.dispose()


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in body.strip().split("\n\n"):
        etype, data = "message", ""
        for line in block.splitlines():
            if line.startswith("event: "):
                etype = line[7:]
            elif line.startswith("data: "):
                data += line[6:]
        if data:
            events.append((etype, json.loads(data)))
    return events


def with_token(token: str = "t" * 32) -> dict[str, Any]:
    return {"access_token": SecretStr(token)}


__all__ = ["FakeVoice", "LLMError", "ScriptedLLM", "parse_sse", "text_turn", "tool_turn",
           "with_token"]
