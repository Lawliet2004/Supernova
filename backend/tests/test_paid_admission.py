"""Concurrency and quota checks use local DBs, with no paid provider traffic."""

import asyncio

import pytest

from app.budget import BudgetExceededError, release_chat, reserve_chat, reserve_voice
from app.db import Database
from tests.conftest import FakeVoice


async def test_voice_reserves_before_dispatch_across_database_handles(tmp_path) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path / 'paid.db'}"
    first, second = Database(url), Database(url)
    try:
        await first.create_all()
        results = await asyncio.gather(
            reserve_voice(first, "tts", "test", 6, "alice", 10, 8),
            reserve_voice(second, "tts", "test", 6, "bob", 10, 8),
            return_exceptions=True,
        )
        assert sum(result is None for result in results) == 1
        assert sum(isinstance(result, BudgetExceededError) for result in results) == 1
        await reserve_voice(first, "stt", "test", 6, "alice", 10, 8)
        with pytest.raises(BudgetExceededError) as exc:
            await reserve_voice(first, "stt", "test", 3, "alice", 10, 8)
        assert exc.value.scope == "user"
    finally:
        await first.dispose()
        await second.dispose()


async def test_chat_reservation_exclusive_and_released(db, make_settings) -> None:
    cfg = make_settings(daily_token_budget=100_000, user_daily_token_budget=100_000)
    hold = await reserve_chat(db, cfg, "alice", "test")
    try:
        assert await db.tokens_used_today() == 0
        with pytest.raises(BudgetExceededError) as exc:
            await reserve_chat(db, cfg, "alice", "test")
        assert exc.value.scope == "user"
        bob_hold = await reserve_chat(db, cfg, "bob", "test")
        await release_chat(db, bob_hold)
    finally:
        await release_chat(db, hold)
    next_hold = await reserve_chat(db, cfg, "alice", "test")
    await release_chat(db, next_hold)


async def test_speech_route_does_not_dispatch_over_quota(make_client) -> None:
    voice = FakeVoice()
    client, _ = await make_client(voice=voice, daily_stt_bytes=10)
    files = {"audio": ("sample.webm", b"speech", "audio/webm")}
    first = await client.post("/api/voice/transcribe", files=files)
    second = await client.post("/api/voice/transcribe", files=files)
    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["detail"]["code"] == "voice_budget_exceeded"
    assert voice.transcribed == [(6, "speech.webm", None)]
