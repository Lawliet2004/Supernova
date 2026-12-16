"""Phone line: the voice platform's Custom LLM endpoint and the line settings API."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.accounts import LocalAccounts
from app.phone import (
    SAY_DISABLED,
    SAY_GREETING,
    SAY_REFUSED,
    SAY_UNKNOWN_CALLER,
    SAY_WAIT,
    normalize_number,
)
from tests.conftest import ScriptedLLM, text_turn, tool_turn

URL = "/phone/vapi/chat/completions"
ME = "+14155550100"


def chunks(body: str) -> tuple[str, list[dict[str, Any]], bool]:
    """(spoken text, chunk objects, ended with [DONE])."""
    objs, done = [], False
    for line in body.splitlines():
        if not line.startswith("data: "):
            continue
        data = line[6:]
        if data == "[DONE]":
            done = True
            continue
        objs.append(json.loads(data))
    text = "".join(o["choices"][0]["delta"].get("content", "") for o in objs)
    return text, objs, done


def turn(*messages: tuple[str, str], caller: str | None = ME, call: str = "call-1",
         stream: bool = True) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": "jarvis", "stream": stream,
        "messages": [{"role": "system", "content": "Vapi prompt"}]
        + [{"role": r, "content": c} for r, c in messages],
        "call": {"id": call},
    }
    if caller is not None:
        body["customer"] = {"number": caller}
    return body


async def line(client: httpx.AsyncClient, callers: list[str] | None = None) -> str:
    r = await client.post("/api/phone/key")
    assert r.status_code == 200
    key = r.json()["key"]
    if callers is not None:
        r = await client.patch("/api/phone", json={"allowed_callers": callers})
        assert r.status_code == 200, r.text
    return key


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


async def test_unknown_key_is_rejected(make_client: Any) -> None:
    client, _ = await make_client()
    assert (await client.post(URL, json=turn(("user", "hi")))).status_code == 401
    r = await client.post(URL, json=turn(("user", "hi")), headers=auth("jph_nope"))
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "invalid_line_key"


async def test_caller_not_allowed_hears_refusal_and_is_recorded(make_client: Any) -> None:
    llm = ScriptedLLM()
    client, _ = await make_client(llm=llm)
    key = await line(client, callers=[])
    r = await client.post(URL, json=turn(("user", "hi"), caller="+447700900123"),
                          headers=auth(key))
    text, _, done = chunks(r.text)
    assert r.status_code == 200 and text == SAY_REFUSED and done
    assert llm.calls == []  # the model never ran
    got = (await client.get("/api/phone")).json()
    assert got["last_refused"] == "+447700900123"
    # Allowing the refused number clears the notice.
    r = await client.patch("/api/phone", json={"allowed_callers": ["+447700900123"]})
    assert r.json()["last_refused"] is None


async def test_missing_caller_number_is_refused(make_client: Any) -> None:
    client, _ = await make_client()
    key = await line(client, callers=[ME])
    r = await client.post(URL, json=turn(("user", "hi"), caller=None), headers=auth(key))
    assert chunks(r.text)[0] == SAY_UNKNOWN_CALLER


async def test_disabled_line(make_client: Any) -> None:
    client, _ = await make_client()
    key = await line(client, callers=[ME])
    await client.patch("/api/phone", json={"enabled": False})
    r = await client.post(URL, json=turn(("user", "hi")), headers=auth(key))
    assert chunks(r.text)[0] == SAY_DISABLED


async def test_allowed_caller_gets_jarvis_streamed_as_openai_chunks(make_client: Any) -> None:
    llm = ScriptedLLM([text_turn("Hello from Jarvis."), text_turn("Still here.")])
    client, _ = await make_client(llm=llm)
    key = await line(client, callers=["+1 (415) 555-0100"])
    r = await client.post(URL, json=turn(("assistant", "Hi"), ("user", "hello")),
                          headers=auth(key))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    text, objs, done = chunks(r.text)
    assert text == "Hello from Jarvis." and done
    assert all(o["object"] == "chat.completion.chunk" for o in objs)
    assert objs[0]["choices"][0]["delta"]["role"] == "assistant"
    assert objs[-1]["choices"][0]["finish_reason"] == "stop"
    # Voice prompt; Vapi's own system prompt is not used.
    sent = llm.calls[0]["messages"]
    assert "Voice mode" in sent[0]["content"]
    assert all("Vapi prompt" not in str(m.get("content")) for m in sent)

    # Second turn of the same call: same conversation, Jarvis keeps its own history.
    r = await client.post(URL, json=turn(("assistant", "Hi"), ("user", "hello"),
                                         ("assistant", "Hello from Jarvis."),
                                         ("user", "are you there")), headers=auth(key))
    assert chunks(r.text)[0] == "Still here."
    convs = (await client.get("/api/conversations")).json()
    assert len(convs) == 1 and convs[0]["title"].startswith("Phone call")
    msgs = (await client.get(f"/api/conversations/{convs[0]['id']}")).json()["messages"]
    assert [m["content"] for m in msgs] == ["hello", "Hello from Jarvis.", "are you there",
                                            "Still here."]
    assert (await client.get("/api/phone")).json()["last_call_at"]


async def test_tool_call_says_one_moment_first(make_client: Any) -> None:
    llm = ScriptedLLM([tool_turn(("calculator", {"expression": "2*21"})),
                       text_turn("It's 42.")])
    client, _ = await make_client(llm=llm)
    key = await line(client, callers=[ME])
    r = await client.post(URL, json=turn(("user", "what is 2 times 21")), headers=auth(key))
    assert chunks(r.text)[0] == SAY_WAIT + "It's 42."


async def test_greeting_when_caller_has_not_spoken(make_client: Any) -> None:
    llm = ScriptedLLM()
    client, _ = await make_client(llm=llm)
    key = await line(client, callers=[ME])
    r = await client.post(URL, json=turn(), headers=auth(key))
    assert chunks(r.text)[0] == SAY_GREETING and llm.calls == []


async def test_non_streaming_request(make_client: Any) -> None:
    client, _ = await make_client(llm=ScriptedLLM([text_turn("Fine, thanks.")]))
    key = await line(client, callers=[ME])
    r = await client.post(URL, json=turn(("user", "how are you"), stream=False),
                          headers=auth(key))
    body = r.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"]["content"] == "Fine, thanks."


async def test_provider_error_is_spoken(make_client: Any) -> None:
    client, _ = await make_client(no_llm=True)  # no OpenAI key configured
    key = await line(client, callers=[ME])
    r = await client.post(URL, json=turn(("user", "hi")), headers=auth(key))
    text, _, done = chunks(r.text)
    assert r.status_code == 200 and text and done


async def test_settings_key_rotation_and_validation(make_client: Any) -> None:
    client, _ = await make_client()
    assert (await client.get("/api/phone")).json()["configured"] is False
    assert (await client.patch("/api/phone", json={"enabled": True})).status_code == 404
    old = await line(client)
    got = (await client.get("/api/phone")).json()
    assert got["configured"] and got["key_hint"] == old[-4:] and "key" not in got
    r = await client.patch("/api/phone", json={"allowed_callers": ["12345"]})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_number"
    await client.patch("/api/phone", json={"allowed_callers": [ME, "+1 415 555 0100"]})
    assert (await client.get("/api/phone")).json()["allowed_callers"] == [ME]

    new = (await client.post("/api/phone/key")).json()["key"]
    assert new != old
    assert (await client.post(URL, json=turn(("user", "hi")),
                              headers=auth(old))).status_code == 401
    assert (await client.get("/api/phone")).json()["allowed_callers"] == [ME]  # kept

    assert (await client.delete("/api/phone")).status_code == 204
    assert (await client.post(URL, json=turn(("user", "hi")),
                              headers=auth(new))).status_code == 401


async def test_settings_need_sign_in(make_client: Any) -> None:
    client, _ = await make_client(auth_provider="local")
    assert (await client.get("/api/phone")).status_code == 401


@pytest.mark.parametrize("raw,want", [("+91 98765-43210", "+919876543210"),
                                      ("0044 7700 900123", "+447700900123"),
                                      ("(+1) 415.555.0100", "+14155550100")])
def test_normalize_number(raw: str, want: str) -> None:
    assert normalize_number(raw) == want



async def test_suspended_owner_cannot_start_phone_turn(make_client: Any) -> None:
    llm = ScriptedLLM()
    client, svc = await make_client(llm=llm, auth_provider="local", auth_scrypt_log_n=10)
    email = "phone-owner@example.org"
    signup = await client.post("/api/auth/signup", json={
        "email": email, "password": "ordinary test password", "name": "Owner",
    })
    assert signup.status_code == 201
    client.headers.update(auth(signup.json()["token"]))
    key = await line(client, callers=[ME])
    assert isinstance(svc.auth, LocalAccounts)
    await svc.auth.set_disabled(email, True)
    result = await client.post(URL, json=turn(("user", "Hello")), headers=auth(key))
    assert chunks(result.text)[0] == SAY_DISABLED
    assert not llm.calls


async def test_phone_exposes_only_low_risk_tools(make_client: Any) -> None:
    llm = ScriptedLLM([text_turn("Hello.")])
    client, _ = await make_client(llm=llm)
    key = await line(client, callers=[ME])
    result = await client.post(URL, json=turn(("user", "Hello")), headers=auth(key))
    assert chunks(result.text)[0] == "Hello."
    assert {tool["function"]["name"] for tool in llm.calls[0]["tools"]} == {
        "calculator", "get_current_time", "business_days",
    }
