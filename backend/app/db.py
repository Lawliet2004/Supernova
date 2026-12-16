"""Database engine, session factory and ORM models.

SQLite by default (zero-ops, fine for a single instance). Switch ``JARVIS_DATABASE_URL`` to
``postgresql+asyncpg://...`` when you need multiple app instances; schema changes go through
Alembic migrations in ``backend/alembic``.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    func,
    select,
)
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _uuid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(UTC)


# Owner of rows created without per-user auth (JARVIS_AUTH_PROVIDER none or token). With
# Firebase or built-in accounts, rows belong to that account's uid instead.
LOCAL_USER_ID = "local"


class Base(DeclarativeBase):
    pass


class User(Base):
    """A signed-in account. ``id`` is the Firebase uid (profile mirrors the ID token) or, for
    built-in accounts, a random id (see ``LocalCredential``)."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True, index=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    photo_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    sign_in_provider: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class LocalCredential(Base):
    """Built-in email + password sign-in (``JARVIS_AUTH_PROVIDER=local``). One row per account;
    the profile itself lives in ``users``. Passwords are stored only as scrypt hashes."""

    __tablename__ = "local_credentials"

    email: Mapped[str] = mapped_column(String(320), primary_key=True)  # lowercased
    user_id: Mapped[str] = mapped_column(String(128), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    password_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AuthSession(Base):
    """A signed-in browser of a built-in account. ``id`` is the SHA-256 of the bearer token,
    so a database leak does not hand out live sessions. Deleting the row signs it out."""

    __tablename__ = "auth_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    user_agent: Mapped[str | None] = mapped_column(String(200), nullable=True)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(128), default=LOCAL_USER_ID, index=True)
    title: Mapped[str] = mapped_column(String(200), default="New conversation")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now,
                                                 onupdate=_now)
    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="Message.id"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    # user | assistant | tool | error
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text, default="")
    # Tool name/args/result for role=tool; prompt version etc. for assistant.
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class UsageRecord(Base):
    __tablename__ = "usage_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now,
                                                 index=True)
    kind: Mapped[str] = mapped_column(String(16))  # chat | stt | tts
    user_id: Mapped[str] = mapped_column(String(128), default=LOCAL_USER_ID, index=True)
    model: Mapped[str] = mapped_column(String(64))
    conversation_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    # Characters for TTS, audio bytes for STT; 0 for chat.
    units: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd_estimate: Mapped[float] = mapped_column(default=0.0)


class PaidAdmissionLock(Base):
    """One coordination row per paid operation, shared across application workers."""

    __tablename__ = "paid_admission_locks"

    kind: Mapped[str] = mapped_column(String(16), primary_key=True)


class Task(Base):
    """Workspace to-dos. Created by the user or by the assistant (``source``)."""

    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(128), default=LOCAL_USER_ID, index=True)
    title: Mapped[str] = mapped_column(String(200))
    notes: Mapped[str] = mapped_column(Text, default="")
    due_date: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    priority: Mapped[str] = mapped_column(String(8), default="medium")  # low | medium | high
    status: Mapped[str] = mapped_column(String(8), default="open", index=True)  # open | done
    source: Mapped[str] = mapped_column(String(10), default="user")  # user | assistant
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VerifiedDomain(Base):
    """Security Lab ownership proofs. Each user proves ownership for themselves."""

    __tablename__ = "verified_domains"
    __table_args__ = (PrimaryKeyConstraint("user_id", "domain", name="pk_verified_domains"),)

    user_id: Mapped[str] = mapped_column(String(128), default=LOCAL_USER_ID)
    domain: Mapped[str] = mapped_column(String(253))
    token: Mapped[str] = mapped_column(String(64))
    method: Mapped[str | None] = mapped_column(String(8), nullable=True)  # dns | file
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SecurityAuditLog(Base):
    """Every Security Lab check attempt, allowed or denied."""

    __tablename__ = "security_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now,
                                                 index=True)
    tool: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(253), index=True)
    tier: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(16))  # allowed | denied
    reason: Mapped[str] = mapped_column(String(200), default="")
    caller: Mapped[str] = mapped_column(String(8), default="ui")  # ui | agent
    user_id: Mapped[str] = mapped_column(String(128), default=LOCAL_USER_ID, index=True)
    # Data minimisation: IPv4 truncated to /24, IPv6 to /48.
    client_net: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PhoneLine(Base):
    """A user's phone line: a voice platform (Vapi) calls Jarvis with ``key`` on the user's
    behalf, and only calls from ``allowed_callers`` (E.164 numbers) are answered. The key is
    stored as its SHA-256, like session tokens; ``key_hint`` is its last 4 characters."""

    __tablename__ = "phone_lines"

    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    key_hint: Mapped[str] = mapped_column(String(8))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    allowed_callers: Mapped[list[str]] = mapped_column(JSON, default=list)
    # The most recent refused caller, so the settings page can offer to allow it.
    last_refused: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_refused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                             nullable=True)
    last_call_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Database:
    def __init__(self, url: str) -> None:
        if url.startswith("sqlite") and ":///" in url:
            path = url.split(":///", 1)[1]
            if path and path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.engine: AsyncEngine = create_async_engine(url, pool_pre_ping=True)
        self.paid_admission_lock = asyncio.Lock()
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

    async def create_all(self) -> None:
        """Used by tests only; real deployments run ``alembic upgrade head``."""
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.sessionmaker() as s:
            yield s

    async def ping(self) -> bool:
        try:
            async with self.sessionmaker() as s:
                await s.execute(select(1))
            return True
        except Exception:
            return False

    async def tokens_used_today(self, user_id: str | None = None) -> int:
        """Chat tokens since 00:00 UTC, for the whole deployment or one user."""
        start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        q = select(func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens),
                                 0)).where(UsageRecord.created_at >= start)
        if user_id is not None:
            q = q.where(UsageRecord.user_id == user_id)
        async with self.sessionmaker() as s:
            total = await s.scalar(q)
        return int(total or 0)

    async def dispose(self) -> None:
        await self.engine.dispose()
