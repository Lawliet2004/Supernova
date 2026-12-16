"""Atomic paid admission for supported deployment databases (SQLite and PostgreSQL)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import LOCAL_USER_ID, Database, PaidAdmissionLock, UsageRecord


class BudgetExceededError(Exception):
    def __init__(self, scope: str = "deployment") -> None:
        super().__init__(scope)
        self.scope = scope


def today_utc() -> datetime:
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


@asynccontextmanager
async def _gate(db: Database, kind: str) -> AsyncIterator[AsyncSession]:
    # Local lock also isolates tests and local use with a shared in-memory SQLite connection.
    # The database row is the coordination point for separate connections and worker processes.
    async with db.paid_admission_lock, db.sessionmaker.begin() as session:
        dialect = db.engine.dialect.name
        if dialect == "sqlite":
            sqlite_stmt = (sqlite_insert(PaidAdmissionLock).values(kind=kind)
                           .on_conflict_do_nothing())
            await session.execute(sqlite_stmt)
        elif dialect == "postgresql":
            pg_stmt = postgres_insert(PaidAdmissionLock).values(kind=kind).on_conflict_do_nothing()
            await session.execute(pg_stmt)
        else:
            raise RuntimeError("Paid admission requires SQLite or PostgreSQL")
        await session.execute(update(PaidAdmissionLock).where(
            PaidAdmissionLock.kind == kind).values(kind=kind))
        yield session


async def reserve_chat(db: Database, settings: Settings, user_id: str, model: str) -> str:
    """Hold admission headroom for one turn; provider input/retries are not exact bounds."""
    async with _gate(db, "chat") as session:
        start = today_utc()
        # Active holds are deliberately conservative. If a worker crashes, its hold remains
        # through the UTC day. Old holds are pruned on the next admission, not reported as usage.
        await session.execute(delete(UsageRecord).where(UsageRecord.kind == "chat_hold",
                                                      UsageRecord.created_at < start))
        base = select(func.coalesce(func.sum(
            UsageRecord.input_tokens + UsageRecord.output_tokens + UsageRecord.units), 0)
        ).where(UsageRecord.kind.in_(("chat", "chat_hold")), UsageRecord.created_at >= start)
        active = select(func.count()).select_from(UsageRecord).where(
            UsageRecord.kind == "chat_hold", UsageRecord.created_at >= start)
        if (await session.scalar(active) or 0) >= 8:
            raise BudgetExceededError()
        if (await session.scalar(active.where(UsageRecord.user_id == user_id)) or 0) >= 1:
            raise BudgetExceededError("user")
        hold = (settings.history_max_chars
                + settings.max_tool_iterations * settings.max_output_tokens)
        if settings.daily_token_budget:
            remaining = settings.daily_token_budget - int(await session.scalar(base) or 0)
            if remaining <= 0:
                raise BudgetExceededError()
            hold = min(hold, remaining)
        if settings.user_daily_token_budget and user_id != LOCAL_USER_ID:
            per_user = base.where(UsageRecord.user_id == user_id)
            remaining = settings.user_daily_token_budget - int(await session.scalar(per_user) or 0)
            if remaining <= 0:
                raise BudgetExceededError("user")
            hold = min(hold, remaining)
        hold_id = uuid4().hex
        session.add(UsageRecord(kind="chat_hold", user_id=user_id, model=model, units=hold,
                                conversation_id=hold_id))
        return hold_id


async def release_chat(db: Database, hold_id: str) -> None:
    async with _gate(db, "chat") as session:
        await session.execute(delete(UsageRecord).where(
            UsageRecord.conversation_id == hold_id, UsageRecord.kind == "chat_hold"))


async def reserve_voice(db: Database, kind: str, model: str, units: int, user_id: str,
                        daily_limit: int, user_limit: int) -> None:
    """Charge once before dispatch; failed or cancelled calls may already have been billed."""
    async with _gate(db, kind) as session:
        base = select(func.coalesce(func.sum(UsageRecord.units), 0)).where(
            UsageRecord.kind == kind, UsageRecord.created_at >= today_utc())
        if daily_limit and int(await session.scalar(base) or 0) + units > daily_limit:
            raise BudgetExceededError()
        if user_limit and user_id != LOCAL_USER_ID:
            per_user = base.where(UsageRecord.user_id == user_id)
            if int(await session.scalar(per_user) or 0) + units > user_limit:
                raise BudgetExceededError("user")
        session.add(UsageRecord(kind=kind, model=model, units=units, user_id=user_id))
