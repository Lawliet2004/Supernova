from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.agent.llm import Finish, LLMError, TextDelta
from app.agent.runner import AgentRunner, BudgetExceededError
from app.agent.runner_events import AgentEvent
from app.config import Settings
from app.db import Database, Message, UsageRecord
from app.services import build_engine, build_registry
from app.tools.base import ToolContext
from tests.conftest import ScriptedLLM, text_turn, tool_turn


@pytest.fixture(params=["langgraph", "native"])
def engine_name(request: pytest.FixtureRequest) -> str:
    """Every test in this module runs against both agent engines."""
    return str(request.param)


def make_runner(settings: Settings, db: Database, llm: ScriptedLLM,
                http: httpx.AsyncClient) -> AgentRunner:
    registry = build_registry(settings)
    return AgentRunner(settings, db, registry, build_engine(settings, registry, llm),
                       ToolContext(http=http, user_agent="t"))


async def collect(runner: AgentRunner, conv: str, **kw: Any) -> list[AgentEvent]:
    return [e async for e in runner.run(conv, **kw)]


async def messages(db: Database, conv: str) -> list[Message]:
    async with db.sessionmaker() as s:
        return list((await s.scalars(select(Message).where(Message.conversation_id == conv)
                                     .order_by(Message.id))).all())


async def test_plain_answer_streams_and_persists(settings, db, http) -> None:
    llm = ScriptedLLM([[TextDelta("Hel"), TextDelta("lo"), Finish("stop")]])
    r = make_runner(settings, db, llm, http)
    conv = await r.prepare(None, "hi")
    evs = await collect(r, conv)
    assert [e.type for e in evs] == ["meta", "token", "token", "done"]
    msgs = await messages(db, conv)
    assert [(m.role, m.content) for m in msgs] == [("user", "hi"), ("assistant", "Hello")]
    assert msgs[1].meta and msgs[1].meta["prompt_version"] == settings.prompt_version
    assert llm.calls[0]["messages"][0]["role"] == "system"
    assert llm.calls[0]["tools"], "tools must be offered to the model"


async def test_tool_roundtrip(settings, db, http) -> None:
    llm = ScriptedLLM([tool_turn(("calculator", {"expression": "6*7"})),
                       text_turn("It is 42.")])
    r = make_runner(settings, db, llm, http)
    conv = await r.prepare(None, "what is 6 times 7")
    evs = await collect(r, conv)
    end = next(e for e in evs if e.type == "tool_end")
    assert end.data["ok"] and end.data["data"]["result"] == 42
    second = llm.calls[1]["messages"]
    assert second[-2]["role"] == "assistant"
    assert second[-2]["tool_calls"][0]["function"]["name"] == "calculator"
    assert second[-1]["role"] == "tool" and json.loads(second[-1]["content"])["ok"] is True
    assert [m.role for m in await messages(db, conv)] == ["user", "tool", "assistant"]
    done = evs[-1]
    assert done.type == "done" and done.data["usage"]["input_tokens"] == 30


async def test_empty_args_are_rejected_and_reported_to_model(settings, db, http) -> None:
    llm = ScriptedLLM([tool_turn(("cash_runway", "{}")),
                       text_turn("What is your cash balance?")])
    r = make_runner(settings, db, llm, http)
    conv = await r.prepare(None, "how long is my runway")
    evs = await collect(r, conv)
    end = next(e for e in evs if e.type == "tool_end")
    assert end.data["ok"] is False and end.data["error"]["code"] == "invalid_arguments"
    tool_msg = json.loads(llm.calls[1]["messages"][-1]["content"])
    assert "cash_balance" in tool_msg["error"]["message"]


async def test_parallel_tool_calls(settings, db, http) -> None:
    llm = ScriptedLLM([tool_turn(("calculator", {"expression": "1+1"}),
                                 ("get_current_time", {"timezone": "Asia/Kolkata"})),
                       text_turn("done")])
    r = make_runner(settings, db, llm, http)
    conv = await r.prepare(None, "x")
    ends = [e for e in await collect(r, conv) if e.type == "tool_end"]
    assert {e.data["name"] for e in ends} == {"calculator", "get_current_time"}
    assert all(e.data["ok"] for e in ends)


async def test_iteration_cap_forces_final_answer_without_tools(make_settings, db, http) -> None:
    s = make_settings(max_tool_iterations=3)
    llm = ScriptedLLM([tool_turn(("calculator", {"expression": f"{i}+1"})) for i in range(2)]
                      + [text_turn("final")])
    r = make_runner(s, db, llm, http)
    conv = await r.prepare(None, "loop")
    evs = await collect(r, conv)
    assert len(llm.calls) == 3
    assert llm.calls[-1]["tools"] is None
    assert evs[-1].type == "done"


async def test_duplicate_calls_refused(settings, db, http) -> None:
    same = ("calculator", {"expression": "2+2"})
    llm = ScriptedLLM([tool_turn(same), tool_turn(same), tool_turn(same), text_turn("4")])
    r = make_runner(settings, db, llm, http)
    conv = await r.prepare(None, "x")
    ends = [e for e in await collect(r, conv) if e.type == "tool_end"]
    assert [e.data["ok"] for e in ends] == [True, True, False]
    assert ends[-1].data["error"]["code"] == "duplicate_call"


async def test_tool_call_limit(make_settings, db, http) -> None:
    s = make_settings(max_tool_calls_per_turn=2)
    llm = ScriptedLLM([tool_turn(*[("calculator", {"expression": f"{i}*2"}) for i in range(4)]),
                       text_turn("ok")])
    r = make_runner(s, db, llm, http)
    conv = await r.prepare(None, "x")
    ends = [e for e in await collect(r, conv) if e.type == "tool_end"]
    codes = sorted((e.data["error"] or {}).get("code", "ok") for e in ends)
    assert codes == ["ok", "ok", "tool_limit", "tool_limit"]


async def test_unknown_tool_from_model(settings, db, http) -> None:
    llm = ScriptedLLM([tool_turn(("delete_database", {})), text_turn("sorry")])
    r = make_runner(settings, db, llm, http)
    conv = await r.prepare(None, "x")
    end = next(e for e in await collect(r, conv) if e.type == "tool_end")
    assert end.data["error"]["code"] == "unknown_tool"


async def test_provider_failure_mid_stream(settings, db, http) -> None:
    llm = ScriptedLLM([[TextDelta("partial "),
                        LLMError("provider_timeout", "slow", retryable=True)]])
    r = make_runner(settings, db, llm, http)
    conv = await r.prepare(None, "x")
    evs = await collect(r, conv)
    assert evs[-1].type == "error" and evs[-1].data["code"] == "provider_timeout"
    assert evs[-1].data["retryable"] is True
    assert not any(e.type == "done" for e in evs)
    last = (await messages(db, conv))[-1]
    assert last.role == "assistant" and last.content == "partial "
    assert last.meta and last.meta["error"] == "provider_timeout"


async def test_client_disconnect_persists_partial(settings, db, http) -> None:
    gate = asyncio.Event()

    class Slow(ScriptedLLM):
        async def stream(self, messages, tools, max_tokens):  # type: ignore[override]
            yield TextDelta("half")
            await gate.wait()
            yield Finish("stop")

    r = make_runner(settings, db, Slow(), http)
    conv = await r.prepare(None, "x")
    gen = r.run(conv)
    assert (await anext(gen)).type == "meta"
    assert (await anext(gen)).type == "token"
    await gen.aclose()  # what Starlette does when the client goes away
    last = (await messages(db, conv))[-1]
    assert last.content == "half" and last.meta and last.meta["interrupted"] is True


async def test_history_included_and_trimmed(make_settings, db, http) -> None:
    s = make_settings(history_max_chars=1000)
    llm = ScriptedLLM([text_turn("first answer"), text_turn("second answer"),
                       text_turn("third")])
    r = make_runner(s, db, llm, http)
    conv = await r.prepare(None, "first question")
    await collect(r, conv)
    await r.prepare(conv, "second question")
    await collect(r, conv)
    sent = [(m["role"], m["content"]) for m in llm.calls[1]["messages"][1:]]
    assert sent == [("user", "first question"), ("assistant", "first answer"),
                    ("user", "second question")]
    # A long new message pushes older turns out of the char budget.
    await r.prepare(conv, "y" * 990)
    await collect(r, conv)
    assert llm.calls[2]["messages"][1:] == [{"role": "user", "content": "y" * 990}]


async def test_voice_mode_prompt(settings, db, http) -> None:
    llm = ScriptedLLM([text_turn("ok")])
    r = make_runner(settings, db, llm, http)
    conv = await r.prepare(None, "x")
    await collect(r, conv, voice=True)
    assert "Voice mode" in llm.calls[0]["messages"][0]["content"]


async def test_usage_recorded_and_budget_enforced(make_settings, db, http) -> None:
    s = make_settings(daily_token_budget=100, price_input_per_mtok=0.40,
                      price_output_per_mtok=1.60)
    r = make_runner(s, db, ScriptedLLM([text_turn("a", inp=80, out=30)]), http)
    await r.check_budget()
    conv = await r.prepare(None, "x")
    await collect(r, conv)
    async with db.sessionmaker() as sess:
        rec = (await sess.scalars(select(UsageRecord))).one()
    assert (rec.input_tokens, rec.output_tokens) == (80, 30)
    assert rec.cost_usd_estimate == pytest.approx(80 / 1e6 * 0.40 + 30 / 1e6 * 1.60)
    with pytest.raises(BudgetExceededError):
        await r.check_budget()


async def test_meta_reports_engine(settings, db, http, engine_name) -> None:
    r = make_runner(settings, db, ScriptedLLM([text_turn("ok")]), http)
    conv = await r.prepare(None, "x")
    meta = (await collect(r, conv))[0]
    assert meta.type == "meta" and meta.data["engine"] == engine_name


async def test_model_sees_exact_registry_schemas(settings, db, http) -> None:
    """Both engines must offer the model exactly the registry's tool schemas, including the
    `required` lists that the empty-arguments regression depended on."""
    llm = ScriptedLLM([text_turn("ok")])
    r = make_runner(settings, db, llm, http)
    conv = await r.prepare(None, "x")
    await collect(r, conv)
    sent = {t["function"]["name"]: t["function"] for t in llm.calls[0]["tools"]}
    expected = {t["function"]["name"]: t["function"] for t in r.registry.openai_specs()}
    assert sent.keys() == expected.keys()
    for name, spec in expected.items():
        assert sent[name]["parameters"]["required"] == spec["parameters"]["required"], name
        assert sent[name]["parameters"]["properties"].keys() == \
            spec["parameters"]["properties"].keys(), name


async def test_malformed_json_args_are_answered_not_dropped(settings, db, http) -> None:
    llm = ScriptedLLM([tool_turn(("calculator", '{"expression": "1+')),
                       text_turn("Let me fix that.")])
    r = make_runner(settings, db, llm, http)
    conv = await r.prepare(None, "x")
    evs = await collect(r, conv)
    end = next(e for e in evs if e.type == "tool_end")
    assert end.data["ok"] is False
    assert end.data["error"]["code"] in {"invalid_json", "invalid_arguments"}
    # The follow-up request must answer the tool_call_id, or OpenAI would reject it.
    second = llm.calls[1]["messages"]
    call_id = second[-2]["tool_calls"][0]["id"]
    assert second[-1]["role"] == "tool" and second[-1]["tool_call_id"] == call_id
    assert evs[-1].type == "done"
