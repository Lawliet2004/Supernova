from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from app.config import Settings
from app.logging_setup import JsonFormatter, redact
from tests.conftest import FakeVoice, ScriptedLLM, parse_sse, text_turn, tool_turn, with_token

TOKEN = "t" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


async def test_health_and_ready(make_client) -> None:
    c, _ = await make_client()
    assert (await c.get("/healthz")).json() == {"status": "ok"}
    r = await c.get("/readyz")
    assert r.status_code == 200 and r.json()["database"] is True
    assert r.json()["openai_configured"] is False


async def test_security_headers(make_client) -> None:
    c, _ = await make_client()
    r = await c.get("/api/config", headers={"X-Request-ID": "abc123"})
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-request-id"] == "abc123"
    assert r.headers["cache-control"] == "no-store"
    bad = await c.get("/api/config", headers={"X-Request-ID": "<script>"})
    assert bad.headers["x-request-id"] != "<script>"


async def test_auth_required_when_token_set(make_client) -> None:
    c, _ = await make_client(**with_token(TOKEN))
    assert (await c.get("/api/config")).json()["auth_required"] is True  # public
    assert (await c.get("/api/tools")).status_code == 401
    assert (await c.get("/api/tools", headers={"Authorization": "Bearer wrong"})).status_code \
        == 401
    assert (await c.get("/api/tools", headers=AUTH)).status_code == 200


async def test_tools_listing(make_client) -> None:
    c, _ = await make_client()
    tools = (await c.get("/api/tools")).json()
    runway = next(t for t in tools if t["name"] == "cash_runway")
    assert "cash_balance" in runway["input_schema"]["required"]


async def test_run_tool_endpoint(make_client) -> None:
    c, _ = await make_client()
    ok = await c.post("/api/tools/customer_economics/run", json={
        "arpa_monthly": 100, "gross_margin_pct": 80, "monthly_churn_pct": 2, "cac": 1000})
    assert ok.status_code == 200 and ok.json()["data"]["ltv"] == 4000
    missing = await c.post("/api/tools/cash_runway/run", json={})
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "invalid_arguments"
    assert (await c.post("/api/tools/nope/run", json={})).status_code == 404


async def test_chat_sse_end_to_end(make_client) -> None:
    llm = ScriptedLLM([tool_turn(("calculator", {"expression": "2*21"})),
                       text_turn("The answer is 42.")])
    c, _ = await make_client(llm=llm)
    r = await c.post("/api/chat", json={"message": "what is 2*21?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(r.text)
    types = [t for t, _ in events]
    assert types[0] == "meta" and types[-1] == "done"
    assert "tool_start" in types and "tool_end" in types
    text = "".join(d["text"] for t, d in events if t == "token")
    assert text == "The answer is 42."
    conv_id = events[0][1]["conversation_id"]

    convs = (await c.get("/api/conversations")).json()
    assert convs[0]["id"] == conv_id and convs[0]["title"] == "what is 2*21?"
    detail = (await c.get(f"/api/conversations/{conv_id}")).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "tool", "assistant"]
    assert detail["messages"][1]["tool"] == "calculator"

    usage = (await c.get("/api/usage/today")).json()
    assert usage["input_tokens"] == 30

    assert (await c.delete(f"/api/conversations/{conv_id}")).status_code == 204
    assert (await c.get(f"/api/conversations/{conv_id}")).status_code == 404
    assert (await c.delete(f"/api/conversations/{conv_id}")).status_code == 404


async def test_chat_validation(make_client) -> None:
    c, _ = await make_client(max_user_message_chars=100)
    assert (await c.post("/api/chat", json={"message": "x" * 101})).status_code == 422
    assert (await c.post("/api/chat", json={"message": "   "})).status_code == 422
    assert (await c.post("/api/chat", json={})).status_code == 422
    r = await c.post("/api/chat", json={"message": "hi", "conversation_id": "a" * 32})
    assert r.status_code == 404
    bad_id = await c.post("/api/chat", json={"message": "hi", "conversation_id": "../etc"})
    assert bad_id.status_code == 422


async def test_chat_without_openai_key(make_client) -> None:
    c, _ = await make_client(no_llm=True)
    r = await c.post("/api/chat", json={"message": "hi"})
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "provider_not_configured"


async def test_daily_budget_returns_429(make_client) -> None:
    c, _ = await make_client(llm=ScriptedLLM([text_turn("a", inp=60, out=60)]),
                             daily_token_budget=100)
    assert (await c.post("/api/chat", json={"message": "hi"})).status_code == 200
    r = await c.post("/api/chat", json={"message": "again"})
    assert r.status_code == 429 and r.json()["detail"]["code"] == "daily_budget_exceeded"


async def test_rate_limit(make_client) -> None:
    c, _ = await make_client(rate_limit_per_minute=2)
    for _ in range(2):
        assert (await c.post("/api/chat", json={"message": "hi"})).status_code == 200
    r = await c.post("/api/chat", json={"message": "hi"})
    assert r.status_code == 429 and "retry-after" in r.headers
    assert (await c.get("/api/tools")).status_code == 200  # cheap routes not limited


async def test_voice_endpoints(make_client) -> None:
    voice = FakeVoice()
    c, _ = await make_client(voice=voice)
    r = await c.post("/api/voice/transcribe",
                     files={"audio": ("a.webm", b"\x1aE\xdf\xa3data", "audio/webm;codecs=opus")},
                     data={"language": "es"})
    assert r.status_code == 200 and r.json() == {"text": "hola Jarvis"}
    assert voice.transcribed == [(8, "speech.webm", "es")]

    bad = await c.post("/api/voice/transcribe",
                       files={"audio": ("a.exe", b"MZ", "application/x-msdownload")})
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "unsupported_audio"

    s = await c.post("/api/voice/speak", json={"text": "hello"})
    assert s.status_code == 200 and s.headers["content-type"] == "audio/mpeg"
    assert s.content == b"ID3fakemp3data"


async def test_audio_size_limit(make_client) -> None:
    c, _ = await make_client(voice=FakeVoice(), max_audio_bytes=1024)
    r = await c.post("/api/voice/transcribe",
                     files={"audio": ("a.webm", b"0" * 2048, "audio/webm")})
    assert r.status_code == 413


# ----------------------------------------------------------------------- config/logging
def test_production_requires_access_token_and_key() -> None:
    with pytest.raises(ValidationError, match="ACCESS_TOKEN"):
        Settings(_env_file=None, env="production", OPENAI_API_KEY="sk-test",
                 auth_provider="none")
    # Default in production: built-in accounts, which is a valid setup.
    assert Settings(_env_file=None, env="production",
                    OPENAI_API_KEY="sk-test").resolved_auth_provider == "local"
    with pytest.raises(ValidationError, match="OPENAI_API_KEY"):
        Settings(_env_file=None, env="production", OPENAI_API_KEY=None,
                 access_token=SecretStr("x" * 32))
    ok = Settings(_env_file=None, env="production", OPENAI_API_KEY="sk-test",
                  access_token=SecretStr("x" * 32))
    assert ok.openai_configured


def test_secrets_not_in_repr() -> None:
    s = Settings(_env_file=None, OPENAI_API_KEY="sk-supersecretvalue123")
    assert "supersecret" not in repr(s)


def test_log_redaction() -> None:
    assert "sk-abc" not in redact("key=sk-abcdefghijklmnop123")
    assert redact("Authorization: Bearer abcdefgh12345") == "Authorization: Bearer [REDACTED]"
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "using sk-abcdefghijklmnopq", None, None)
    rec.fields = {"api_key": "plain", "nested": {"password": "p"}}  # type: ignore[attr-defined]
    out = JsonFormatter().format(rec)
    assert "sk-abcdefghij" not in out and "plain" not in out and '"p"' not in out


def test_alembic_migrations_apply(tmp_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{(tmp_path / 'm.db').as_posix()}"
    code = ("from app.main import run_migrations; import sys; run_migrations(sys.argv[1]);"
            "import sqlite3; c=sqlite3.connect(sys.argv[2]);"
            "print(sorted(r[0] for r in c.execute(\"select name from sqlite_master where "
            "type='table'\")))")
    out = subprocess.run([sys.executable, "-c", code, url, str(tmp_path / "m.db")],
                         capture_output=True, text=True, check=True,
                         cwd=Path(__file__).parents[1])
    for t in ("alembic_version", "conversations", "messages", "usage_records", "phone_lines"):
        assert t in out.stdout


async def test_spa_fallback_and_asset_caching(make_client, tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<div id=root></div>")
    (dist / "assets" / "app-abc123.js").write_text("console.log(1)")
    c, _ = await make_client(static_dir=dist)
    for path in ("/", "/app", "/app/security"):
        r = await c.get(path)
        assert r.status_code == 200 and "root" in r.text, path
    asset = await c.get("/assets/app-abc123.js")
    assert "immutable" in asset.headers["cache-control"]
    assert (await c.get("/assets/missing.js")).status_code == 404
    assert (await c.get("/api/nope")).status_code in (401, 404)  # API never falls back to HTML
