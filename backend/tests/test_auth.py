"""Firebase authentication: token verification, policy, real-time session checks, and
per-user data isolation. Tokens are real RS256 JWTs signed by a throwaway key; Google's
certificate, OAuth and Identity Toolkit endpoints are mocked with respx."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
import respx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import HTTPException, Request
from pydantic import SecretStr, ValidationError

from app.auth import (
    GOOGLE_CERTS_URL,
    GOOGLE_TOKEN_URL,
    IDENTITY_TOOLKIT,
    ServiceAccount,
    current_principal,
    require_user,
)
from app.config import Settings
from app.db import Task, User
from tests.conftest import ScriptedLLM, parse_sse, text_turn

PROJECT = "jarvis-test"
ISSUER = f"https://securetoken.google.com/{PROJECT}"
LOOKUP = f"{IDENTITY_TOOLKIT}/projects/{PROJECT}/accounts:lookup"
UPDATE = f"{IDENTITY_TOOLKIT}/projects/{PROJECT}/accounts:update"


async def test_principal_requires_auth_dependency_even_in_none_mode() -> None:
    request = Request({"type": "http"})
    with pytest.raises(HTTPException) as error:
        current_principal(request)
    assert error.value.status_code == 401
    principal = await require_user(Settings(env="test", auth_provider="none"))(request)
    assert principal.is_local
    assert current_principal(request) == principal


def _keypair() -> tuple[rsa.RSAPrivateKey, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "securetoken")])
    now = datetime.now(UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
            .sign(key, hashes.SHA256()))
    return key, cert.public_bytes(serialization.Encoding.PEM).decode()


SIGNING_KEY, SIGNING_CERT = _keypair()
OTHER_KEY, _ = _keypair()
SA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption()).decode()


def id_token(uid: str = "alice", *, email: str | None = "alice@acme.com", verified: bool = True,
             provider: str = "google.com", key: Any = SIGNING_KEY, kid: str = "k1",
             **override: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": ISSUER, "aud": PROJECT, "sub": uid, "iat": now - 5, "exp": now + 3600,
        "auth_time": now - 5, "email": email, "email_verified": verified, "name": uid.title(),
        "firebase": {"sign_in_provider": provider, "identities": {}},
    }
    claims.update(override)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def firebase(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"FIREBASE_PROJECT_ID": PROJECT, "FIREBASE_WEB_API_KEY": "web-key",
                            "auth_check_revoked": False}
    base.update(extra)
    return base


def with_service_account(**extra: Any) -> dict[str, Any]:
    return firebase(auth_check_revoked=True, FIREBASE_CLIENT_EMAIL="sa@x.iam.gserviceaccount.com",
                    FIREBASE_PRIVATE_KEY=SecretStr(SA_KEY.replace("\n", "\\n")), **extra)


class Accounts:
    """Mock Identity Toolkit: account state + call counters."""

    def __init__(self) -> None:
        self.state: dict[str, dict[str, Any]] = {}
        self.lookups = 0
        self.updates: list[dict[str, Any]] = []

    def lookup(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer sa-token"
        self.lookups += 1
        uid = json.loads(request.content)["localId"][0]
        rec = self.state.get(uid, {"localId": uid})
        return httpx.Response(200, json={"users": [rec]} if rec is not None else {})

    def update(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.updates.append(body)
        self.state.setdefault(body["localId"], {"localId": body["localId"]})["validSince"] = \
            str(int(body["validSince"]) + 1)  # strictly after tokens minted this second
        return httpx.Response(200, json={"localId": body["localId"]})


@pytest.fixture
def google() -> Any:
    with respx.mock(assert_all_called=False) as mock:
        accounts = Accounts()
        mock.get(GOOGLE_CERTS_URL).respond(
            json={"k1": SIGNING_CERT}, headers={"Cache-Control": "public, max-age=3600"})

        def token(request: httpx.Request) -> httpx.Response:
            form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
            claims = jwt.decode(form["assertion"], options={"verify_signature": False})
            assert claims["iss"] == "sa@x.iam.gserviceaccount.com"
            return httpx.Response(200, json={"access_token": "sa-token", "expires_in": 3600})

        mock.post(GOOGLE_TOKEN_URL).mock(side_effect=token)
        mock.post(LOOKUP).mock(side_effect=accounts.lookup)
        mock.post(UPDATE).mock(side_effect=accounts.update)
        mock.accounts = accounts  # type: ignore[attr-defined]
        yield mock


# ------------------------------------------------------------------ verification
async def test_valid_token_signs_in_and_creates_user(make_client, google) -> None:
    c, svc = await make_client(**firebase())
    r = await c.get("/api/me", headers=bearer(id_token()))
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["uid"] == "alice" and me["email"] == "alice@acme.com"
    assert me["provider"] == "google.com" and me["usage_today"]["token_budget"] == 200_000
    async with svc.db.sessionmaker() as s:
        user = await s.get(User, "alice")
    assert user is not None and user.email == "alice@acme.com" and user.email_verified


@pytest.mark.parametrize("token,code", [
    (lambda: id_token(aud="other-project"), "invalid_token"),
    (lambda: id_token(iss="https://securetoken.google.com/other"), "invalid_token"),
    (lambda: id_token(exp=int(time.time()) - 120), "token_expired"),
    (lambda: id_token(key=OTHER_KEY), "invalid_token"),               # forged signature
    (lambda: id_token(kid="unknown"), "invalid_token"),
    (lambda: id_token(auth_time=int(time.time()) + 3600), "invalid_token"),
    (lambda: id_token(sub=""), "invalid_token"),
    (lambda: id_token(auth_time=None), "invalid_token"),
    (lambda: jwt.encode({"sub": "alice", "aud": PROJECT, "iss": ISSUER}, "s" * 32,
                        algorithm="HS256", headers={"kid": "k1"}), "invalid_token"),
    (lambda: id_token().rsplit(".", 1)[0] + ".", "invalid_token"),    # alg none / stripped sig
    (lambda: "not-a-jwt", "invalid_token"),
    (lambda: "", "not_signed_in"),
])
async def test_bad_tokens_are_refused(make_client, google, token, code) -> None:
    c, _ = await make_client(**firebase())
    r = await c.get("/api/conversations", headers=bearer(token()))
    assert r.status_code == 401 and r.json()["detail"]["code"] == code
    assert r.headers["www-authenticate"] == "Bearer"


async def test_public_routes_stay_public(make_client, google) -> None:
    c, _ = await make_client(**firebase())
    assert (await c.get("/healthz")).status_code == 200
    assert (await c.get("/api/config")).status_code == 200
    assert (await c.get("/api/tools")).status_code == 401


async def test_policy_anonymous_unverified_and_allowlist(make_client, google) -> None:
    c, _ = await make_client(**firebase(auth_allowed_email_domains=["@Acme.com"]))
    anon = await c.get("/api/me", headers=bearer(id_token("g1", email=None,
                                                          provider="anonymous")))
    assert anon.status_code == 403 and anon.json()["detail"]["code"] == "account_not_allowed"
    unverified = await c.get("/api/me", headers=bearer(id_token(provider="password",
                                                                verified=False)))
    assert unverified.json()["detail"]["code"] == "email_not_verified"
    outsider = await c.get("/api/me", headers=bearer(id_token("bob", email="bob@gmail.com")))
    assert outsider.json()["detail"]["code"] == "account_not_allowed"
    # an unverified address never proves membership of an allowed domain
    spoof = await c.get("/api/me", headers=bearer(id_token("eve", email="eve@acme.com",
                                                           verified=False)))
    assert spoof.status_code == 403
    ok = await c.get("/api/me", headers=bearer(id_token(provider="password")))
    assert ok.status_code == 200


async def test_unknown_kid_refetches_rotated_keys_once(make_client, google) -> None:
    c, _ = await make_client(**firebase())
    assert (await c.get("/api/me", headers=bearer(id_token()))).status_code == 200
    new_key, new_cert = _keypair()
    google.get(GOOGLE_CERTS_URL).respond(json={"k1": SIGNING_CERT, "k2": new_cert})
    svc_certs = c._transport.app.state.services.auth.certs  # type: ignore[attr-defined]
    svc_certs._last_fetch -= 60  # outside the 30 s refetch guard
    r = await c.get("/api/me", headers=bearer(id_token(key=new_key, kid="k2")))
    assert r.status_code == 200


# ------------------------------------------------------------ real-time sessions
async def test_disabled_deleted_and_revoked_accounts_are_locked_out(make_client, google) -> None:
    accounts: Accounts = google.accounts
    c, _ = await make_client(**with_service_account(auth_session_check_ttl_s=0))
    tok = id_token()
    assert (await c.get("/api/me", headers=bearer(tok))).status_code == 200

    accounts.state["alice"] = {"localId": "alice", "disabled": True}
    r = await c.get("/api/me", headers=bearer(tok))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "user_disabled"

    accounts.state["alice"] = {"localId": "alice", "validSince": str(int(time.time()) + 10)}
    r = await c.get("/api/me", headers=bearer(tok))
    assert r.json()["detail"]["code"] == "token_revoked"

    accounts.state["alice"] = None  # type: ignore[assignment]  # deleted in the console
    r = await c.get("/api/me", headers=bearer(tok))
    assert r.json()["detail"]["code"] == "account_not_found"


async def test_session_checks_are_cached_per_user(make_client, google) -> None:
    accounts: Accounts = google.accounts
    c, _ = await make_client(**with_service_account(auth_session_check_ttl_s=60))
    for _ in range(5):
        assert (await c.get("/api/me", headers=bearer(id_token()))).status_code == 200
    assert accounts.lookups == 1
    await c.get("/api/me", headers=bearer(id_token("bob", email="bob@acme.com")))
    assert accounts.lookups == 2


async def test_sign_out_everywhere_revokes_existing_tokens(make_client, google) -> None:
    accounts: Accounts = google.accounts
    c, _ = await make_client(**with_service_account(auth_session_check_ttl_s=60))
    tok = id_token()
    assert (await c.post("/api/auth/revoke", headers=bearer(tok))).status_code == 204
    assert accounts.updates[0]["localId"] == "alice"
    # The cached "valid" state was dropped, so the old token fails immediately, not in 60 s.
    r = await c.get("/api/me", headers=bearer(tok))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "token_revoked"


async def test_revoke_needs_service_account(make_client, google) -> None:
    c, _ = await make_client(**firebase())
    r = await c.post("/api/auth/revoke", headers=bearer(id_token()))
    assert r.status_code == 503 and r.json()["detail"]["code"] == "not_configured"


async def test_firebase_outage_uses_recent_answer_then_fails_closed(make_client, google) -> None:
    c, _ = await make_client(**with_service_account(auth_session_check_ttl_s=0))
    assert (await c.get("/api/me", headers=bearer(id_token()))).status_code == 200
    google.post(LOOKUP).respond(503)
    assert (await c.get("/api/me", headers=bearer(id_token()))).status_code == 200
    r = await c.get("/api/me", headers=bearer(id_token("bob", email="bob@acme.com")))
    assert r.status_code == 503 and r.json()["detail"]["code"] == "auth_unavailable"


# ------------------------------------------------------------------- isolation
async def test_users_never_see_each_others_data(make_client, google) -> None:
    llm = ScriptedLLM(default=text_turn("Hi Alice"))
    c, svc = await make_client(llm=llm, **firebase())
    alice, bob = bearer(id_token()), bearer(id_token("bob", email="bob@acme.com"))

    r = await c.post("/api/chat", json={"message": "hello"}, headers=alice)
    conv_id = parse_sse(r.text)[0][1]["conversation_id"]
    task = (await c.post("/api/tasks", json={"title": "Alice's task"}, headers=alice)).json()
    await c.post("/api/security/domains", json={"domain": "alice.com"}, headers=alice)

    assert (await c.get("/api/conversations", headers=bob)).json() == []
    assert (await c.get(f"/api/conversations/{conv_id}", headers=bob)).status_code == 404
    assert (await c.delete(f"/api/conversations/{conv_id}", headers=bob)).status_code == 404
    r = await c.post("/api/chat", json={"message": "x", "conversation_id": conv_id},
                     headers=bob)
    assert r.status_code == 404
    assert (await c.get("/api/tasks", headers=bob)).json() == []
    assert (await c.patch(f"/api/tasks/{task['id']}", json={"status": "done"},
                          headers=bob)).status_code == 404
    assert (await c.delete(f"/api/tasks/{task['id']}", headers=bob)).status_code == 404
    assert (await c.get("/api/security/domains", headers=bob)).json()["domains"] == []
    assert (await c.get("/api/security/audit", headers=bob)).json() == []
    assert (await c.get("/api/usage/today", headers=bob)).json()["input_tokens"] == 0

    # Alice still has everything, and the agent's task tools are scoped too.
    assert len((await c.get("/api/conversations", headers=alice)).json()) == 1
    assert len((await c.get("/api/tasks", headers=alice)).json()) == 1
    r = await c.post("/api/tools/task_list/run", json={}, headers=bob)
    assert r.json()["data"]["count"] == 0
    async with svc.db.sessionmaker() as s:
        t = await s.get(Task, task["id"])
    assert t is not None and t.user_id == "alice"


async def test_other_users_domain_proof_does_not_unlock_checks(make_client, google) -> None:
    from app.db import VerifiedDomain

    c, svc = await make_client(security_allowed_domains=["owned.com"], **firebase())
    async with svc.db.sessionmaker() as s:
        s.add(VerifiedDomain(user_id="alice", domain="owned.com", token="t", method="dns",
                             verified_at=datetime.now(UTC)))
        await s.commit()
    assert await svc.security.is_verified("owned.com", "alice")  # type: ignore[union-attr]
    r = await c.post("/api/tools/website_security_check/run", json={"domain": "owned.com"},
                     headers=bearer(id_token("bob", email="bob@acme.com")))
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_verified"


async def test_per_user_daily_budget(make_client, google) -> None:
    llm = ScriptedLLM(default=text_turn("ok", inp=60, out=50))
    c, _ = await make_client(llm=llm, user_daily_token_budget=100, **firebase())
    alice, bob = bearer(id_token()), bearer(id_token("bob", email="bob@acme.com"))
    assert (await c.post("/api/chat", json={"message": "a"}, headers=alice)).status_code == 200
    r = await c.post("/api/chat", json={"message": "b"}, headers=alice)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "user_budget_exceeded"
    assert (await c.post("/api/chat", json={"message": "c"}, headers=bob)).status_code == 200


async def test_rate_limit_is_per_account(make_client, google) -> None:
    c, _ = await make_client(rate_limit_per_minute=2, **firebase())
    alice, bob = bearer(id_token()), bearer(id_token("bob", email="bob@acme.com"))
    for _ in range(2):
        assert (await c.post("/api/tools/calculator/run", json={"expression": "1+1"},
                             headers=alice)).status_code == 200
    assert (await c.post("/api/tools/calculator/run", json={"expression": "1+1"},
                         headers=alice)).status_code == 429
    assert (await c.post("/api/tools/calculator/run", json={"expression": "1+1"},
                         headers=bob)).status_code == 200


# ------------------------------------------------------------- config + headers
async def test_client_config_and_headers(make_client, google) -> None:
    c, _ = await make_client(**with_service_account(FIREBASE_APP_ID="1:2:web:3"))
    r = await c.get("/api/config")
    auth = r.json()["auth"]
    assert r.json()["auth_required"] is True
    assert auth["provider"] == "firebase" and auth["methods"] == ["google", "password"]
    assert auth["firebase"] == {"apiKey": "web-key", "projectId": PROJECT, "appId": "1:2:web:3",
                                "authDomain": f"{PROJECT}.firebaseapp.com"}
    assert auth["can_revoke_sessions"] is True
    assert "BEGIN PRIVATE KEY" not in r.text and "sa@x" not in r.text
    csp = r.headers["content-security-policy"]
    assert "https://apis.google.com" in csp and f"frame-src https://{PROJECT}.firebaseapp.com" \
        in csp and "https://identitytoolkit.googleapis.com" in csp
    assert r.headers["cross-origin-opener-policy"] == "same-origin-allow-popups"


async def test_token_provider_config_unchanged(make_client) -> None:
    c, _ = await make_client(access_token=SecretStr("t" * 32))
    r = await c.get("/api/config")
    assert r.json()["auth"] == {"provider": "token"}
    assert r.headers["cross-origin-opener-policy"] == "same-origin"
    assert "apis.google.com" not in r.headers["content-security-policy"]


def _settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, **kw)


def test_settings_resolution_and_production_guards(tmp_path: Path) -> None:
    assert _settings().resolved_auth_provider == "local"
    assert _settings(auth_provider="none").resolved_auth_provider == "none"
    assert _settings(access_token=SecretStr("x" * 30)).resolved_auth_provider == "token"
    assert _settings(FIREBASE_PROJECT_ID=PROJECT,
                     access_token=SecretStr("x" * 30)).resolved_auth_provider == "firebase"
    assert _settings(FIREBASE_PROJECT_ID="  ").resolved_auth_provider == "local"
    # blank .env lines (KEY=) mean "not set"
    blank = _settings(access_token="", FIREBASE_CLIENT_EMAIL="", FIREBASE_PRIVATE_KEY="",
                      FIREBASE_SERVICE_ACCOUNT_FILE="")
    assert blank.resolved_auth_provider == "local"
    assert not blank.firebase_service_account_configured
    with pytest.raises(ValidationError, match="FIREBASE_PROJECT_ID"):
        _settings(auth_provider="firebase")
    with pytest.raises(ValidationError, match="looks wrong"):
        _settings(FIREBASE_PROJECT_ID="Bad Project!")
    with pytest.raises(ValidationError, match="host name"):
        _settings(FIREBASE_PROJECT_ID=PROJECT, FIREBASE_AUTH_DOMAIN="x.com; script-src *")
    with pytest.raises(ValidationError, match="both"):
        _settings(FIREBASE_CLIENT_EMAIL="sa@x")
    prod = {"env": "production", "OPENAI_API_KEY": "sk-test", "FIREBASE_PROJECT_ID": PROJECT}
    with pytest.raises(ValidationError, match="FIREBASE_WEB_API_KEY"):
        _settings(**prod)
    with pytest.raises(ValidationError, match="service account"):
        _settings(**prod, FIREBASE_WEB_API_KEY="k")
    assert _settings(**prod, FIREBASE_WEB_API_KEY="k", auth_check_revoked=False)
    sa = tmp_path / "sa.json"
    sa.write_text(json.dumps({"client_email": "sa@x", "private_key": SA_KEY}))
    s = _settings(**prod, FIREBASE_WEB_API_KEY="k", FIREBASE_SERVICE_ACCOUNT_FILE=str(sa))
    assert ServiceAccount.from_settings(s) == ServiceAccount("sa@x", SA_KEY)
    assert "BEGIN" not in repr(_settings(FIREBASE_CLIENT_EMAIL="a", FIREBASE_PRIVATE_KEY=SA_KEY))


def test_private_key_from_env_with_escaped_newlines() -> None:
    s = _settings(FIREBASE_CLIENT_EMAIL="sa@x",
                  FIREBASE_PRIVATE_KEY='"' + SA_KEY.replace("\n", "\\n") + '"')
    acct = ServiceAccount.from_settings(s)
    assert acct is not None and acct.private_key.strip() == SA_KEY.strip()


def test_migration_0004_keeps_existing_rows_as_local(tmp_path: Path) -> None:
    db = tmp_path / "m.db"
    url = f"sqlite+aiosqlite:///{db.as_posix()}"
    code = """
import sqlite3, sys
from alembic import command
from alembic.config import Config
from app.main import BACKEND_DIR
cfg = Config(str(BACKEND_DIR / "alembic.ini"))
cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
cfg.set_main_option("sqlalchemy.url", sys.argv[1])
command.upgrade(cfg, "0003")
c = sqlite3.connect(sys.argv[2])
c.execute("insert into verified_domains values ('a.com','tok','dns','2026-01-01',NULL)")
c.execute("insert into tasks (id,title,notes,priority,status,source,created_at) "
          "values ('t1','x','','low','open','user','2026-01-01')")
c.commit()
command.upgrade(cfg, "head")
print(list(c.execute("select user_id, domain, token from verified_domains")))
print(list(c.execute("select user_id from tasks")))
command.downgrade(cfg, "0003")
print(list(c.execute("select domain, token from verified_domains")))
"""
    out = subprocess.run([sys.executable, "-c", code, url, str(db)], capture_output=True,
                         text=True, check=True, cwd=Path(__file__).parents[1]).stdout
    rows = [ln for ln in out.splitlines() if ln.startswith("[")]
    assert rows == ["[('local', 'a.com', 'tok')]", "[('local',)]",
                                "[('a.com', 'tok')]"]
