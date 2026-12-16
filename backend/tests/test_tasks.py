from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.tasks import TaskStore
from app.tools.base import ToolError
from tests.conftest import ScriptedLLM, parse_sse, text_turn, tool_turn


async def test_store_ordering_and_lifecycle(db) -> None:
    store = TaskStore(db)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    later = (date.today() + timedelta(days=7)).isoformat()
    a = await store.create("No date")
    b = await store.create("Overdue", due_date=yesterday, priority="high")
    c = await store.create("Next week", due_date=later)
    titles = [t["title"] for t in await store.list()]
    assert titles == ["Overdue", "Next week", "No date"]
    assert (await store.list())[0]["overdue"] is True

    done = await store.update(b["id"], status="done")
    assert done["status"] == "done" and done["completed_at"] and done["overdue"] is False
    assert [t["id"] for t in await store.list("done")] == [b["id"]]
    reopened = await store.update(b["id"], status="open")
    assert reopened["completed_at"] is None
    assert await store.delete(c["id"]) and not await store.delete(c["id"])
    assert {t["id"] for t in await store.list("all")} == {a["id"], b["id"]}


async def test_store_validation(db) -> None:
    store = TaskStore(db)
    with pytest.raises(ToolError):
        await store.create("x", due_date="2026-13-01")
    with pytest.raises(ToolError) as e:
        await store.update("0" * 32, status="done")
    assert e.value.code == "not_found"


async def test_tasks_api(make_client) -> None:
    c, _ = await make_client()
    r = await c.post("/api/tasks", json={"title": "Call the bank", "due_date": "2026-12-01",
                                         "priority": "high"})
    assert r.status_code == 201 and r.json()["source"] == "user"
    tid = r.json()["id"]
    assert (await c.post("/api/tasks", json={"title": "x", "due_date": "tomorrow"})).status_code \
        == 422
    r = await c.patch(f"/api/tasks/{tid}", json={"status": "done"})
    assert r.json()["status"] == "done"
    r = await c.patch(f"/api/tasks/{tid}", json={"clear_due_date": True, "status": "open"})
    assert r.json()["due_date"] is None and r.json()["status"] == "open"
    assert len((await c.get("/api/tasks")).json()) == 1
    assert (await c.delete(f"/api/tasks/{tid}")).status_code == 204
    assert (await c.delete(f"/api/tasks/{tid}")).status_code == 404
    assert (await c.patch(f"/api/tasks/{tid}", json={"status": "done"})).status_code == 404


async def test_assistant_creates_and_completes_tasks_via_chat(make_client) -> None:
    llm = ScriptedLLM([
        tool_turn(("task_create", {"title": "Send invoice to Acme", "due_date": "2026-12-05",
                                   "priority": "high"})),
        text_turn("Added: send the invoice to Acme by 5 December."),
    ])
    c, svc = await make_client(llm=llm)
    events = parse_sse((await c.post("/api/chat", json={"message": "Remind me to invoice Acme by "
                                                                   "Dec 5"})).text)
    end = next(d for t, d in events if t == "tool_end")
    assert end["ok"], end
    tasks = (await c.get("/api/tasks")).json()
    assert tasks[0]["title"] == "Send invoice to Acme" and tasks[0]["source"] == "assistant"

    tid = tasks[0]["id"]
    llm.turns = [tool_turn(("task_list", {})), tool_turn(("task_complete", {"task_id": tid})),
                 text_turn("Done.")]
    conv = events[0][1]["conversation_id"]
    events = parse_sse((await c.post("/api/chat", json={"message": "I sent it",
                                                        "conversation_id": conv})).text)
    assert [d["ok"] for t, d in events if t == "tool_end"] == [True, True]
    assert (await c.get("/api/tasks")).json() == []
    assert svc.registry.get("task_create") is not None


def test_agent_has_no_task_delete_tool() -> None:
    from app.tools.builtin import BUILTIN_TOOLS

    names = {t.name for t in BUILTIN_TOOLS}
    assert {"task_create", "task_list", "task_complete"} <= names
    assert not any("delete" in n for n in names)
