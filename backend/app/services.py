"""Process-wide service container, built once in the app lifespan."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import openai

from app.agent.engine import AgentEngine
from app.agent.llm import LLMClient, LLMError, OpenAIChatClient
from app.auth import Authenticator, build_authenticator
from app.config import Settings
from app.db import Database
from app.security import RateLimiter
from app.security_lab import SecurityService
from app.tools.base import ToolContext
from app.tools.builtin import BUILTIN_TOOLS
from app.tools.registry import ToolRegistry
from app.tools.search import SearchProvider, build_search_provider
from app.users import UserStore
from app.voice import OpenAIVoice, VoiceProvider, VoiceService


def build_registry(settings: Settings) -> ToolRegistry:
    reg = ToolRegistry()
    for cls in BUILTIN_TOOLS:
        reg.register(cls())
    reg.load_entry_points()
    reg.filter(settings.tools_enabled, settings.tools_disabled)
    return reg


def build_engine(settings: Settings, registry: ToolRegistry, llm: LLMClient | None = None,
                 openai_http_client: Any | None = None) -> AgentEngine:
    """``llm`` given: drive the engine with that client (tests, custom providers).
    Otherwise the LangGraph engine uses LangChain's ChatOpenAI. ``openai_http_client`` (an
    ``httpx2.AsyncClient``) overrides the OpenAI SDK's transport, e.g. for HTTP-level tests."""
    if settings.agent_engine == "native":
        from app.agent.engines.native import NativeEngine

        return NativeEngine(settings, llm or OpenAIChatClient(settings, openai_http_client))

    from app.agent.engines.langgraph_engine import LangGraphEngine, build_chat_openai

    if llm is not None:
        from app.agent.lc_adapter import LLMClientChatModel

        model = LLMClientChatModel(client=llm, max_tokens=settings.max_output_tokens)
        return LangGraphEngine(settings, model, registry, llm.model)
    return LangGraphEngine(settings, build_chat_openai(settings, openai_http_client), registry,
                           settings.chat_model)


@dataclass
class Services:
    settings: Settings
    db: Database
    registry: ToolRegistry
    http: httpx.AsyncClient
    limiter: RateLimiter
    # Factories let tests inject fakes without monkeypatching.
    llm_factory: Callable[[], LLMClient] | None = None
    voice_factory: Callable[[], VoiceProvider] | None = None
    search: SearchProvider | None = None
    security: SecurityService | None = None
    # Verifies sign-ins: Firebase ID tokens or built-in account sessions. None when the
    # provider is none or token.
    auth: Authenticator | None = None
    users: UserStore = field(init=False)
    # Sign-in / sign-up attempts per client IP (built-in accounts).
    auth_limiter: RateLimiter = field(init=False)
    _llm: LLMClient | None = field(default=None, repr=False)
    _engine: AgentEngine | None = field(default=None, repr=False)
    _voice: VoiceService | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.users = UserStore(self.db)
        self.auth_limiter = RateLimiter(self.settings.auth_rate_limit_per_minute)
        if self.auth is None:
            self.auth = build_authenticator(self.settings, self.http, self.db)
        if self.security is None:
            self.security = SecurityService(self.settings, self.db, self.http)
        if self.search is None:
            raw = None
            if self.llm_factory is None and self.settings.openai_configured:
                raw = OpenAIChatClient(self.settings).raw
            self.search = build_search_provider(self.settings, self.http, raw)
        if self.search is None:
            self.registry.remove("web_search")  # never offer the model a dead tool

    def tool_context(self, client_ip: str | None = None, conversation_id: str | None = None,
                     user_id: str = "local") -> ToolContext:
        return ToolContext(http=self.http, user_agent=self.settings.http_user_agent,
                           conversation_id=conversation_id, client_ip=client_ip,
                           user_id=user_id,
                           db=self.db, search=self.search, security=self.security,
                           extras=self._tool_secrets())

    def _tool_secrets(self) -> dict[str, str]:
        """Optional API keys for research tools. Never logged or returned to clients."""
        s = self.settings
        pairs = {"github_token": s.github_token, "openalex_api_key": s.openalex_api_key}
        return {k: v.get_secret_value() for k, v in pairs.items()
                if v is not None and v.get_secret_value()}

    def llm(self) -> LLMClient:
        if self._llm is None:
            self._llm = self.llm_factory() if self.llm_factory else OpenAIChatClient(self.settings)
        return self._llm

    def engine(self) -> AgentEngine:
        if self._engine is None:
            self._engine = build_engine(self.settings, self.registry,
                                        self.llm() if self.llm_factory or
                                        self.settings.agent_engine == "native" else None)
        return self._engine

    def voice(self) -> VoiceService:
        if self._voice is None:
            if self.voice_factory:
                provider = self.voice_factory()
            else:
                llm = self.llm()
                raw = getattr(llm, "raw", None)
                if not isinstance(raw, openai.AsyncOpenAI):
                    raise LLMError("provider_not_configured", "Voice needs an OpenAI client.")
                provider = OpenAIVoice(self.settings, raw)
            self._voice = VoiceService(self.settings, self.db, provider)
        return self._voice

    async def close(self) -> None:
        await self.http.aclose()
        await self.db.dispose()
