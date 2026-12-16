"""Agent-facing task tools. Deliberately no delete tool: a prompt-injected model can add or
complete tasks (both visible and reversible in the Tasks tab) but cannot destroy data."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from app.tasks import StatusFilter, TaskStore
from app.tools.base import Tool, ToolContext, ToolInput, ToolOutput


class TaskRecord(ToolOutput):
    id: str
    title: str
    notes: str
    due_date: str | None
    priority: str
    status: str
    source: str
    overdue: bool
    created_at: str
    completed_at: str | None


def _store(ctx: ToolContext) -> TaskStore:
    return TaskStore(ctx.need("db"), ctx.user_id)


class TaskCreateInput(ToolInput):
    title: str = Field(min_length=1, max_length=200, description="Short action, e.g. "
                                                                 "'Send Q3 invoice to Acme'.")
    due_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$",
                                 description="Due date YYYY-MM-DD, if the user gave one.")
    priority: Literal["low", "medium", "high"] = Field(default="medium", description="Priority.")
    notes: str = Field(default="", max_length=2000, description="Optional details.")


class TaskCreateTool(Tool[TaskCreateInput, TaskRecord]):
    name = "task_create"
    description = ("Add a task to the user's task list when they ask you to remember, remind "
                   "them of, or track something. Convert relative dates to YYYY-MM-DD.")
    input_model = TaskCreateInput
    output_model = TaskRecord
    category = "productivity"

    async def run(self, args: TaskCreateInput, ctx: ToolContext) -> TaskRecord:
        source = "assistant" if ctx.caller == "agent" else "user"
        rec: dict[str, Any] = await _store(ctx).create(
            args.title, notes=args.notes, due_date=args.due_date, priority=args.priority,
            source=source)
        return TaskRecord(**rec)


class TaskListInput(ToolInput):
    status: StatusFilter = Field(default="open", description="open, done or all.")
    limit: int = Field(default=25, ge=1, le=100, description="Maximum tasks to return.")


class TaskListOutput(ToolOutput):
    tasks: list[TaskRecord]
    count: int


class TaskListTool(Tool[TaskListInput, TaskListOutput]):
    name = "task_list"
    description = ("List the user's tasks (open by default), sorted by due date and priority, "
                   "with overdue flags.")
    input_model = TaskListInput
    output_model = TaskListOutput
    category = "productivity"

    async def run(self, args: TaskListInput, ctx: ToolContext) -> TaskListOutput:
        rows = await _store(ctx).list(args.status, args.limit)
        return TaskListOutput(tasks=[TaskRecord(**r) for r in rows], count=len(rows))


class TaskCompleteInput(ToolInput):
    task_id: str = Field(pattern=r"^[a-f0-9]{32}$",
                         description="The task id from task_list (32 hex characters).")


class TaskCompleteTool(Tool[TaskCompleteInput, TaskRecord]):
    name = "task_complete"
    description = "Mark a task as done. Call task_list first to get its id."
    input_model = TaskCompleteInput
    output_model = TaskRecord
    category = "productivity"

    async def run(self, args: TaskCompleteInput, ctx: ToolContext) -> TaskRecord:
        return TaskRecord(**await _store(ctx).update(args.task_id, status="done"))
