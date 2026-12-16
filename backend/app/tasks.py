"""Task store shared by the agent tools and the REST API."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal

from sqlalchemy import case, func, select

from app.db import LOCAL_USER_ID, Database, Task
from app.tools.base import ToolError

Priority = Literal["low", "medium", "high"]
StatusFilter = Literal["open", "done", "all"]
MAX_OPEN_TASKS = 500


def task_dict(t: Task) -> dict[str, Any]:
    today = date.today().isoformat()
    return {"id": t.id, "title": t.title, "notes": t.notes, "due_date": t.due_date,
            "priority": t.priority, "status": t.status, "source": t.source,
            "overdue": t.status == "open" and t.due_date is not None and t.due_date < today,
            "created_at": t.created_at.isoformat(),
            "completed_at": t.completed_at.isoformat() if t.completed_at else None}


class TaskStore:
    """Tasks of one owner. Every query is scoped to ``user_id``."""

    def __init__(self, db: Database, user_id: str = LOCAL_USER_ID) -> None:
        self.db = db
        self.user_id = user_id

    async def _get(self, s: Any, task_id: str) -> Task | None:
        t: Task | None = await s.get(Task, task_id)
        return t if t is not None and t.user_id == self.user_id else None

    async def create(self, title: str, *, notes: str = "", due_date: str | None = None,
                     priority: Priority = "medium", source: str = "user") -> dict[str, Any]:
        _check_date(due_date)
        async with self.db.sessionmaker() as s:
            open_count = await s.scalar(select(func.count()).select_from(Task)
                                        .where(Task.status == "open",
                                               Task.user_id == self.user_id))
            if (open_count or 0) >= MAX_OPEN_TASKS:
                raise ToolError("Too many open tasks; complete or delete some first.",
                                code="limit_reached")
            t = Task(user_id=self.user_id, title=title.strip(), notes=notes.strip(),
                     due_date=due_date, priority=priority, source=source)
            s.add(t)
            await s.commit()
            return task_dict(t)

    async def list(self, status: StatusFilter = "open", limit: int = 100) -> list[dict[str, Any]]:
        prio = case((Task.priority == "high", 0), (Task.priority == "medium", 1), else_=2)
        q = select(Task).where(Task.user_id == self.user_id)
        if status != "all":
            q = q.where(Task.status == status)
        q = q.order_by(Task.status, Task.due_date.is_(None), Task.due_date, prio,
                       Task.created_at).limit(limit)
        async with self.db.sessionmaker() as s:
            return [task_dict(t) for t in (await s.scalars(q)).all()]

    async def update(self, task_id: str, **changes: Any) -> dict[str, Any]:
        if "due_date" in changes:
            _check_date(changes["due_date"])
        async with self.db.sessionmaker() as s:
            t = await self._get(s, task_id)
            if t is None:
                raise ToolError("No task with that id.", code="not_found")
            for key in ("title", "notes", "due_date", "priority"):
                if key in changes:
                    setattr(t, key, changes[key])
            if "status" in changes and changes["status"] != t.status:
                t.status = changes["status"]
                t.completed_at = datetime.now(UTC) if t.status == "done" else None
            await s.commit()
            return task_dict(t)

    async def delete(self, task_id: str) -> bool:
        async with self.db.sessionmaker() as s:
            t = await self._get(s, task_id)
            if t is None:
                return False
            await s.delete(t)
            await s.commit()
            return True


def _check_date(d: str | None) -> None:
    if d is None:
        return
    try:
        date.fromisoformat(d)
    except ValueError as exc:
        raise ToolError("due_date must be YYYY-MM-DD.", code="invalid_arguments") from exc
