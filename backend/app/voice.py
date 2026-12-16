"""Speech-to-text and text-to-speech via OpenAI, with size limits and usage records."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

import openai

from app.agent.llm import LLMError, map_openai_error
from app.budget import BudgetExceededError, reserve_voice
from app.config import Settings
from app.db import Database

ALLOWED_AUDIO_TYPES = {
    "audio/webm", "audio/ogg", "audio/mpeg", "audio/mp3", "audio/mp4", "audio/m4a",
    "audio/x-m4a", "audio/wav", "audio/x-wav", "audio/wave", "video/webm",
}
EXT_FOR_TYPE = {"audio/webm": "webm", "video/webm": "webm", "audio/ogg": "ogg",
                "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "mp4", "audio/m4a": "m4a",
                "audio/x-m4a": "m4a", "audio/wav": "wav", "audio/x-wav": "wav",
                "audio/wave": "wav"}


class VoiceProvider(Protocol):
    async def transcribe(self, audio: bytes, filename: str, language: str | None) -> str: ...

    def speak(self, text: str, voice: str) -> AsyncIterator[bytes]: ...


class OpenAIVoice:
    def __init__(self, settings: Settings, client: openai.AsyncOpenAI) -> None:
        self.s = settings
        self.client = client

    async def transcribe(self, audio: bytes, filename: str, language: str | None) -> str:
        try:
            kwargs: dict[str, object] = {"model": self.s.stt_model,
                                         "file": (filename, audio)}
            if language:
                kwargs["language"] = language
            result = await self.client.audio.transcriptions.create(**kwargs)  # type: ignore[call-overload]
        except openai.OpenAIError as exc:
            raise map_openai_error(exc) from exc
        return str(getattr(result, "text", "") or "").strip()

    async def speak(self, text: str, voice: str) -> AsyncIterator[bytes]:
        try:
            async with self.client.audio.speech.with_streaming_response.create(
                model=self.s.tts_model, voice=voice, input=text, response_format="mp3",
            ) as resp:
                async for chunk in resp.iter_bytes(16_384):
                    yield chunk
        except openai.OpenAIError as exc:
            raise map_openai_error(exc) from exc


class VoiceService:
    def __init__(self, settings: Settings, db: Database, provider: VoiceProvider) -> None:
        self.s = settings
        self.db = db
        self.provider = provider

    async def transcribe(self, audio: bytes, content_type: str, language: str | None,
                         user_id: str = "local") -> str:
        base_type = content_type.split(";")[0].strip().lower()
        if base_type not in ALLOWED_AUDIO_TYPES:
            raise LLMError("unsupported_audio", f"Unsupported audio type '{base_type}'.")
        if not audio:
            raise LLMError("empty_audio", "No audio received.")
        filename = f"speech.{EXT_FOR_TYPE.get(base_type, 'webm')}"
        await self._usage("stt", self.s.stt_model, len(audio), user_id,
                          self.s.daily_stt_bytes, self.s.user_daily_stt_bytes)
        return await self.provider.transcribe(audio, filename, language)

    async def speak(self, text: str, voice: str | None,
                    user_id: str = "local") -> AsyncIterator[bytes]:
        await self._usage("tts", self.s.tts_model, len(text), user_id,
                          self.s.daily_tts_chars, self.s.user_daily_tts_chars)
        async for chunk in self.provider.speak(text, voice or self.s.tts_voice):
            yield chunk

    async def _usage(self, kind: str, model: str, units: int, user_id: str,
                     daily: int, per_user: int) -> None:
        try:
            await reserve_voice(self.db, kind, model, units, user_id, daily, per_user)
        except BudgetExceededError as exc:
            raise LLMError(
                "voice_budget_exceeded",
                "Today's speech allowance is used up. It resets at midnight UTC.",
            ) from exc
