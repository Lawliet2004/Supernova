"""Typed, environment-based settings.

All configuration comes from environment variables (prefix ``JARVIS_``) or a local ``.env``
file. Secrets are ``SecretStr`` so they never appear in reprs or logs.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="JARVIS_",
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    # Never log user/assistant message bodies unless explicitly enabled for debugging.
    log_content: bool = False

    # --- OpenAI ---------------------------------------------------------------------------
    # Read from OPENAI_API_KEY (the standard name) as well as JARVIS_OPENAI_API_KEY.
    openai_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("OPENAI_API_KEY", "JARVIS_OPENAI_API_KEY")
    )
    openai_base_url: str | None = None
    chat_model: str = "gpt-4.1-mini"
    stt_model: str = "gpt-4o-mini-transcribe"
    tts_model: str = "gpt-4o-mini-tts"
    tts_voice: str = "alloy"
    openai_timeout_s: float = 30.0
    openai_max_retries: int = 2

    # --- Agent ------------------------------------------------------------------------------
    # langgraph: LangChain create_agent graph (default). native: hand-written loop fallback.
    agent_engine: Literal["langgraph", "native"] = "langgraph"

    # --- Agent guardrails -----------------------------------------------------------------
    max_tool_iterations: int = Field(default=6, ge=1, le=20)
    max_tool_calls_per_turn: int = Field(default=10, ge=1, le=50)
    max_output_tokens: int = Field(default=1024, ge=64, le=16384)
    history_max_messages: int = Field(default=20, ge=0, le=200)
    history_max_chars: int = Field(default=24_000, ge=1000)
    max_user_message_chars: int = Field(default=4000, ge=100)
    # Admission threshold for chat tokens across this deployment per UTC day; 0 disables it.
    daily_token_budget: int = Field(default=2_000_000, ge=0)
    # Cap per signed-in user per UTC day (Firebase accounts). 0 disables the cap.
    user_daily_token_budget: int = Field(default=200_000, ge=0)
    # USD per 1M tokens, used only for cost *estimates* in usage records.
    price_input_per_mtok: float = 0.40
    price_output_per_mtok: float = 1.60
    prompt_version: str = "v8"

    # --- Voice ----------------------------------------------------------------------------
    max_audio_bytes: int = 10 * 1024 * 1024
    max_tts_chars: int = 4000
    # Daily submitted units, not provider-billed duration or price. 0 disables a limit.
    daily_stt_bytes: int = Field(default=256 * 1024 * 1024, ge=0)
    user_daily_stt_bytes: int = Field(default=32 * 1024 * 1024, ge=0)
    daily_tts_chars: int = Field(default=200_000, ge=0)
    user_daily_tts_chars: int = Field(default=40_000, ge=0)

    # --- Authentication ---------------------------------------------------------------------
    # auto: firebase when FIREBASE_PROJECT_ID is set, else token when JARVIS_ACCESS_TOKEN is
    # set, else local (built-in email + password accounts). none (no sign-in at all) is
    # development only and must be chosen explicitly. See docs/AUTH.md.
    auth_provider: Literal["auto", "none", "token", "firebase", "local"] = "auto"
    # token provider: every /api route (except health/config) needs "Bearer <token>".
    access_token: SecretStr | None = None

    # Firebase web app config (public; served to the browser by GET /api/config).
    firebase_project_id: str | None = Field(default=None, validation_alias=AliasChoices(
        "FIREBASE_PROJECT_ID", "JARVIS_FIREBASE_PROJECT_ID"))
    firebase_web_api_key: str | None = Field(default=None, validation_alias=AliasChoices(
        "FIREBASE_WEB_API_KEY", "FIREBASE_API_KEY", "JARVIS_FIREBASE_WEB_API_KEY"))
    firebase_auth_domain: str | None = Field(default=None, validation_alias=AliasChoices(
        "FIREBASE_AUTH_DOMAIN", "JARVIS_FIREBASE_AUTH_DOMAIN"))
    firebase_app_id: str | None = Field(default=None, validation_alias=AliasChoices(
        "FIREBASE_APP_ID", "JARVIS_FIREBASE_APP_ID"))
    firebase_messaging_sender_id: str | None = Field(default=None, validation_alias=AliasChoices(
        "FIREBASE_MESSAGING_SENDER_ID", "JARVIS_FIREBASE_MESSAGING_SENDER_ID"))

    # Firebase service account (SECRET, server only). Enables real-time session checks
    # (disabled or deleted accounts, revoked sessions) and "sign out everywhere". Give either
    # a path to the downloaded JSON key, or its client_email + private_key.
    firebase_service_account_file: Path | None = Field(default=None, validation_alias=(
        AliasChoices("FIREBASE_SERVICE_ACCOUNT_FILE", "JARVIS_FIREBASE_SERVICE_ACCOUNT_FILE")))
    firebase_client_email: str | None = Field(default=None, validation_alias=AliasChoices(
        "FIREBASE_CLIENT_EMAIL", "JARVIS_FIREBASE_CLIENT_EMAIL"))
    firebase_private_key: SecretStr | None = Field(default=None, validation_alias=AliasChoices(
        "FIREBASE_PRIVATE_KEY", "JARVIS_FIREBASE_PRIVATE_KEY"))

    # Sign-in methods shown in the UI (they must also be enabled in the Firebase console).
    auth_google_enabled: bool = True
    auth_email_password_enabled: bool = True
    # Email/password accounts must confirm their address before using the API.
    auth_require_verified_email: bool = True
    # Ask Firebase whether the account is disabled/deleted or its sessions were revoked.
    # Needs the service account. Results are cached per user for this many seconds, so a
    # revocation takes effect within that window.
    auth_check_revoked: bool = True
    auth_session_check_ttl_s: int = Field(default=30, ge=0, le=3600)
    auth_clock_skew_s: int = Field(default=10, ge=0, le=300)
    # Restrict who can use the deployment. Both empty = anyone who can sign in.
    auth_allowed_email_domains: list[str] = []
    auth_allowed_emails: list[str] = []

    # Built-in accounts (provider local): email + password stored in Jarvis's own database.
    # Anyone who can reach the server may create an account unless this is false (then create
    # accounts with: python -m app.accounts create you@example.com).
    auth_signup_enabled: bool = True
    auth_password_min_length: int = Field(default=8, ge=8, le=128)
    # A session lasts this long after sign-in, then the user signs in again.
    auth_session_days: int = Field(default=30, ge=1, le=365)
    # Sign-in / sign-up attempts per client IP per minute.
    auth_rate_limit_per_minute: int = Field(default=20, ge=0)
    # scrypt cost: N = 2**log_n (16 = 64 MiB and ~0.1-0.3 s per hash). Lower only in tests.
    auth_scrypt_log_n: int = Field(default=16, ge=10, le=20)

    # --- HTTP / security ------------------------------------------------------------------
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    rate_limit_per_minute: int = Field(default=30, ge=0)  # per client IP, for costly routes
    trust_proxy_headers: bool = False
    # Generic UA for outbound calls (Wikimedia asks for one). Do not put personal data here.
    # Verify TLS against the OS certificate store instead of certifi's bundle. Needed on
    # machines where antivirus/corporate proxies re-sign HTTPS traffic; harmless elsewhere.
    use_system_trust_store: bool = True
    http_user_agent: str = "JarvisAssistant/0.1 (self-hosted; +https://example.invalid/jarvis)"
    tool_http_timeout_s: float = 8.0

    # --- Persistence ----------------------------------------------------------------------
    # Run "alembic upgrade head" on startup. Fine for a single instance; with several
    # instances, run migrations as a separate release step and set this to false.
    auto_migrate: bool = True
    database_url: str = f"sqlite+aiosqlite:///{(REPO_ROOT / 'data' / 'jarvis.db').as_posix()}"

    # --- Web search -------------------------------------------------------------------------
    # auto: Tavily if its key is set, else Brave if its key is set, else OpenAI web search.
    search_provider: Literal["auto", "openai", "tavily", "brave", "none"] = "auto"
    search_model: str = "gpt-4.1-mini"
    tavily_api_key: SecretStr | None = Field(default=None, validation_alias=AliasChoices(
        "TAVILY_API_KEY", "JARVIS_TAVILY_API_KEY"))
    brave_api_key: SecretStr | None = Field(default=None, validation_alias=AliasChoices(
        "BRAVE_API_KEY", "JARVIS_BRAVE_API_KEY"))

    # --- Research data sources (all optional; the tools work keyless with lower limits) ---
    # GitHub: 60 requests/hour per IP without a token, 5,000 with one (no scopes needed).
    github_token: SecretStr | None = Field(default=None, validation_alias=AliasChoices(
        "GITHUB_TOKEN", "JARVIS_GITHUB_TOKEN"))
    # OpenAlex: keyless calls share a small free daily budget per IP.
    openalex_api_key: SecretStr | None = Field(default=None, validation_alias=AliasChoices(
        "OPENALEX_API_KEY", "JARVIS_OPENALEX_API_KEY"))

    # --- Security Lab ------------------------------------------------------------------------
    # Operator allowlist. Passive (tier 1) and active (tier 2) checks only ever run against a
    # domain that is BOTH ownership-verified AND on this list (or a subdomain of an entry).
    security_allowed_domains: list[str] = []
    # Tier 1 (one HTTPS request to read headers/TLS) also requires verification + allowlist.
    # Setting false allows tier 1 for any public domain (still rate-limited and audited).
    security_passive_requires_verification: bool = True
    # Direct HTTP checks require an operator-managed, isolated egress path.
    security_http_checks_enabled: bool = False
    security_verification_ttl_days: int = Field(default=30, ge=1, le=365)
    doh_url: str = "https://cloudflare-dns.com/dns-query"

    # --- Tools ----------------------------------------------------------------------------
    # Empty list = all registered tools enabled.
    tools_enabled: list[str] = []
    tools_disabled: list[str] = []

    # --- Static frontend (production single-container mode) -------------------------------
    static_dir: Path | None = REPO_ROOT / "frontend" / "dist"

    @field_validator("access_token", "firebase_private_key", "firebase_service_account_file",
                     mode="before")
    @classmethod
    def _blank_secret_is_none(cls, v: object) -> object:
        """``KEY=`` in .env means "not set", not "set to an empty string"."""
        if isinstance(v, str) and not v.strip():
            return None
        if isinstance(v, SecretStr) and not v.get_secret_value().strip():
            return None
        return v

    @field_validator("auth_allowed_email_domains", "auth_allowed_emails")
    @classmethod
    def _lower(cls, v: list[str]) -> list[str]:
        return [x.strip().lower().lstrip("@") for x in v if x.strip()]

    @field_validator("firebase_project_id", "firebase_web_api_key", "firebase_auth_domain",
                     "firebase_app_id", "firebase_messaging_sender_id", "firebase_client_email")
    @classmethod
    def _blank_is_none(cls, v: str | None) -> str | None:
        return v.strip() or None if v is not None else None

    @field_validator("firebase_project_id")
    @classmethod
    def _project_id(cls, v: str | None) -> str | None:
        if v is not None and not re.fullmatch(r"[a-z0-9][a-z0-9-]{3,62}", v):
            raise ValueError("FIREBASE_PROJECT_ID looks wrong: use the project ID from the "
                             "Firebase console (lowercase letters, digits and hyphens).")
        return v

    @field_validator("firebase_auth_domain")
    @classmethod
    def _auth_domain(cls, v: str | None) -> str | None:
        if v is not None:
            v = v.removeprefix("https://").rstrip("/").lower()
            if not re.fullmatch(r"[a-z0-9.-]{3,253}(:\d{1,5})?", v):
                raise ValueError("FIREBASE_AUTH_DOMAIN must be a host name such as "
                                 "your-project.firebaseapp.com.")
        return v

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        provider = self.resolved_auth_provider
        if provider == "firebase" and not self.firebase_project_id:
            raise ValueError("JARVIS_AUTH_PROVIDER=firebase needs FIREBASE_PROJECT_ID.")
        if (self.firebase_client_email is None) != (self.firebase_private_key is None):
            raise ValueError("Set both FIREBASE_CLIENT_EMAIL and FIREBASE_PRIVATE_KEY, or "
                             "neither (or use FIREBASE_SERVICE_ACCOUNT_FILE).")
        if self.env == "production":
            if "auth_signup_enabled" not in self.model_fields_set:
                self.auth_signup_enabled = False
            if provider == "none":
                raise ValueError(
                    "Production needs authentication so the deployment cannot be used "
                    "anonymously to spend your OpenAI credits: use built-in accounts "
                    "(JARVIS_AUTH_PROVIDER=local), Firebase (FIREBASE_PROJECT_ID) or "
                    "JARVIS_ACCESS_TOKEN. See docs/AUTH.md.")
            if provider == "token" and (self.access_token is None or
                                        len(self.access_token.get_secret_value()) < 24):
                raise ValueError("JARVIS_ACCESS_TOKEN must be at least 24 characters.")
            if provider == "firebase":
                if not self.firebase_web_api_key:
                    raise ValueError("FIREBASE_WEB_API_KEY is required so the UI can sign in.")
                if self.auth_check_revoked and not self.firebase_service_account_configured:
                    raise ValueError(
                        "Production Firebase auth checks for disabled accounts and revoked "
                        "sessions, which needs a service account: set "
                        "FIREBASE_SERVICE_ACCOUNT_FILE or FIREBASE_CLIENT_EMAIL + "
                        "FIREBASE_PRIVATE_KEY (or JARVIS_AUTH_CHECK_REVOKED=false).")
            if self.openai_api_key is None:
                raise ValueError("OPENAI_API_KEY is required in production.")
            if self.log_content:
                raise ValueError("JARVIS_LOG_CONTENT must be false in production.")
        return self

    @property
    def resolved_auth_provider(self) -> Literal["none", "token", "firebase", "local"]:
        if self.auth_provider != "auto":
            return self.auth_provider
        if self.firebase_project_id:
            return "firebase"
        if self.access_token is not None:
            return "token"
        return "local"

    @property
    def firebase_service_account_configured(self) -> bool:
        return self.firebase_service_account_file is not None or (
            self.firebase_client_email is not None and self.firebase_private_key is not None)

    @property
    def openai_configured(self) -> bool:
        return self.openai_api_key is not None and bool(self.openai_api_key.get_secret_value())


@lru_cache
def get_settings() -> Settings:
    return Settings()
