"""Bounded local checks of the request admission controls (no live services)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from app import security
from app.security import RateLimiter, RequestAdmissionMiddleware
from tests.conftest import FakeVoice
from tests.test_phone import URL, auth, line


def test_limiter_bounds_keys_without_evicting_active_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = SimpleNamespace(tick=100.0)
    monkeypatch.setattr(security, "time", SimpleNamespace(monotonic=lambda: clock.tick))
    limit = RateLimiter(per_minute=1, max_keys=2)
    assert limit.check("first") is None
    clock.tick = 110.0
    assert limit.check("second") is None
    assert limit.check("third") == 50.0
    assert limit.check("first") == 50.0
    clock.tick = 160.0
    assert limit.check("third") is None  # a stale key expired without being visited again
    assert limit.check("second") == 10.0


async def test_declared_body_limit_rejects_before_read(
    make_client: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(RequestAdmissionMiddleware, "JSON_LIMIT", 12)
    client, _ = await make_client()

    async def unused_body() -> AsyncIterator[bytes]:
        pytest.fail("Oversized declared body was read")
        yield b""

    response = await client.post("/api/chat", content=unused_body(),
                                 headers={"Content-Length": "13"})
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "too_large"


async def test_streamed_json_body_limit_without_declared_length(
    make_client: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(RequestAdmissionMiddleware, "JSON_LIMIT", 16)
    client, _ = await make_client()

    async def body() -> AsyncIterator[bytes]:
        yield b'{"message": "'
        yield b'hello"}'

    response = await client.post("/api/chat", content=body(),
                                 headers={"Content-Type": "application/json"})
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "too_large"


async def test_streamed_multipart_limit_before_provider(
    make_client: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(RequestAdmissionMiddleware, "MULTIPART_ALLOWANCE", 128)
    voice = FakeVoice()
    client, _ = await make_client(voice=voice, max_audio_bytes=8)

    async def body() -> AsyncIterator[bytes]:
        yield (b'--test\r\nContent-Disposition: form-data; name="audio"; filename="a.webm"\r\n'
               b'Content-Type: audio/webm\r\n\r\n')
        yield b"x" * 48
        yield b"\r\n--test--\r\n"

    response = await client.post("/api/voice/transcribe", content=body(),
                                 headers={"Content-Type": "multipart/form-data; boundary=test"})
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "too_large"
    assert voice.transcribed == []


async def test_phone_admission_before_line_auth(
    make_client: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(RequestAdmissionMiddleware, "PHONE_REQUESTS_PER_SOURCE", 1)
    client, _ = await make_client()
    first = await client.post(URL, json={})
    second = await client.post(URL, json={})
    assert first.status_code == 401
    assert second.status_code == 429
    assert "Retry-After" in second.headers
    assert (await client.get("/healthz")).status_code == 200


async def test_phone_counts_body_without_declared_length(
    make_client: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(RequestAdmissionMiddleware, "JSON_LIMIT", 32)
    client, _ = await make_client()
    key = await line(client)

    async def body() -> AsyncIterator[bytes]:
        yield b'{"model": "jarvis", '
        yield b'"messages": [{"role": "user", "content": "Hello"}]}'

    response = await client.post(URL, content=body(),
                                 headers={**auth(key), "Content-Type": "application/json"})
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "too_large"
