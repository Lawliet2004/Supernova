"""Built-in email + password accounts (JARVIS_AUTH_PROVIDER=local): sign-up, sign-in, live
session checks, sign-out everywhere, password changes, admin actions and data isolation."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from app.accounts import FailureTracker, LocalAccounts, PasswordHasher
from app.auth import AuthError
from app.db import AuthSession, Conversation, LocalCredential, Task, User

LOCAL: dict[str, Any] = {"auth_provider": "local"}
PW = "correct horse battery"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def signup(c: Any, email: str = "alice@acme.com", password: str = PW,
                 name: str = "Alice") -> str:
    r = await c.post("/api/auth/signup", json={"email": email, "password": password,
                                                "name": name})
    assert r.status_code == 201, r.text
    return str(r.json()["token"])


def test_password_hasher_roundtrip_and_upgrade() -> None:
    h = PasswordHasher(log_n=10)
    stored = h.hash("s3cret pass")
    assert stored.startswith("scrypt$10$8$1$") and "s3cret" not in stored
    assert h.verify("s3cret pass", stored)
    assert not h.verify("s3cret pas", stored)
    assert not h.verify("x", "garbage") and not h.verify("x", "scrypt$99$8$1$a$b")
    assert h.hash("same") != h.hash("same")  # salted
    assert not h.needs_rehash(stored) and PasswordHasher(log_n=11).needs_rehash(stored)


def test_failure_tracker_window() -> None:
    t = FailureTracker(limit=2, window_s=60)
    t.add("a")
    assert not t.blocked("a")
    t.add("a")
    assert t.blocked("a") and not t.blocked("b")
    t.clear("a")
    assert not t.blocked("a")


def test_failure_tracker_expires_entries_and_caps_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 10.0
    monkeypatch.setattr("app.accounts.time", SimpleNamespace(monotonic=lambda: now))
    t = FailureTracker(limit=1, window_s=5, max_keys=2)
    assert not t.blocked("never-seen")
    assert not t._fails
    for key in ("a", "b", "c"):
        t.add(key)
    assert list(t._fails) == ["b", "c"]
    assert t.blocked("b")
    now += 6.0
    assert not t.blocked("b")
    assert not t._fails


async def test_auto_picks_local_and_config_advertises_it(make_client) -> None:
    c, svc = await make_client(auth_provider="auto")
    assert isinstance(svc.auth, LocalAccounts)
    cfg = (await c.get("/api/config")).json()
    assert cfg["auth_required"] is True
    assert cfg["auth"] == {"provider": "local", "methods": ["password"],
                           "require_verified_email": False, "can_revoke_sessions": True,
                           "signup_enabled": True, "password_min_length": 8,
                           "session_check_s": 0}
    assert (await c.get("/api/conversations")).status_code == 401


async def test_signup_signin_and_me(make_client) -> None:
    c, svc = await make_client(**LOCAL)
    r = await c.post("/api/auth/signup", json={"email": " Alice@Acme.com ", "password": PW,
                                                "name": "Alice"})
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["token"].startswith("jls_")
    assert body["user"]["email"] == "alice@acme.com" and body["user"]["name"] == "Alice"
    me = (await c.get("/api/me", headers=bearer(body["token"]))).json()
    assert me["uid"] == body["user"]["uid"] and me["provider"] == "password"
    assert me["usage_today"]["token_budget"] == svc.settings.user_daily_token_budget

    r = await c.post("/api/auth/login", json={"email": "ALICE@acme.com", "password": PW})
    assert r.status_code == 200 and r.json()["token"] != body["token"]
    async with svc.db.sessionmaker() as s:
        cred = await s.get(LocalCredential, "alice@acme.com")
        assert cred is not None and PW not in cred.password_hash
        ids = (await s.execute(select(AuthSession.id))).scalars().all()
    assert len(ids) == 2 and body["token"] not in ids  # only hashes are stored


async def test_signup_validation(make_client) -> None:
    c, _ = await make_client(**LOCAL)
    await signup(c)
    cases = [({"email": "alice@acme.com", "password": PW}, 409, "email_exists"),
             ({"email": "not-an-email", "password": PW}, 400, "invalid_email"),
             ({"email": "b@acme.com", "password": "short"}, 400, "weak_password"),
             ({"email": "b@acme.com", "password": "password123"}, 400, "weak_password")]
    for payload, status, code in cases:
        r = await c.post("/api/auth/signup", json=payload)
        assert (r.status_code, r.json()["detail"]["code"]) == (status, code), payload


async def test_wrong_password_and_unknown_email_look_the_same(make_client) -> None:
    c, _ = await make_client(**LOCAL)
    await signup(c)
    wrong = await c.post("/api/auth/login", json={"email": "alice@acme.com", "password": "x" * 9})
    unknown = await c.post("/api/auth/login", json={"email": "bob@acme.com", "password": PW})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["detail"]["code"] == "invalid_credentials"


async def test_per_email_lockout(make_client) -> None:
    c, svc = await make_client(**LOCAL)
    await signup(c)
    assert isinstance(svc.auth, LocalAccounts)
    svc.auth.failures = FailureTracker(limit=3)
    for _ in range(3):
        r = await c.post("/api/auth/login",
                         json={"email": "alice@acme.com", "password": "nope-nope"})
        assert r.status_code == 401
    r = await c.post("/api/auth/login", json={"email": "alice@acme.com", "password": PW})
    assert r.status_code == 429 and r.json()["detail"]["code"] == "too_many_attempts"


async def test_ip_rate_limit_on_auth_routes(make_client) -> None:
    c, _ = await make_client(**LOCAL, auth_rate_limit_per_minute=2)
    for _ in range(2):
        await c.post("/api/auth/login", json={"email": "a@b.co", "password": "whatever1"})
    r = await c.post("/api/auth/login", json={"email": "a@b.co", "password": "whatever1"})
    assert r.status_code == 429 and "retry-after" in r.headers


async def test_logout_ends_only_this_session(make_client) -> None:
    c, _ = await make_client(**LOCAL)
    t1 = await signup(c)
    t2 = (await c.post("/api/auth/login", json={"email": "alice@acme.com", "password": PW})
          ).json()["token"]
    assert (await c.post("/api/auth/logout", headers=bearer(t1))).status_code == 204
    r = await c.get("/api/me", headers=bearer(t1))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "token_revoked"
    assert (await c.get("/api/me", headers=bearer(t2))).status_code == 200


async def test_sign_out_everywhere_is_immediate(make_client) -> None:
    c, _ = await make_client(**LOCAL)
    t1 = await signup(c)
    t2 = (await c.post("/api/auth/login", json={"email": "alice@acme.com", "password": PW})
          ).json()["token"]
    assert (await c.post("/api/auth/revoke", headers=bearer(t1))).status_code == 204
    for t in (t1, t2):
        assert (await c.get("/api/me", headers=bearer(t))).status_code == 401


async def test_change_password_keeps_this_session_only(make_client) -> None:
    c, _ = await make_client(**LOCAL)
    t1 = await signup(c)
    t2 = (await c.post("/api/auth/login", json={"email": "alice@acme.com", "password": PW})
          ).json()["token"]
    bad = await c.post("/api/auth/password", headers=bearer(t1),
                       json={"current_password": "wrong-one", "new_password": "a new passphrase"})
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "wrong_password"
    ok = await c.post("/api/auth/password", headers=bearer(t1),
                      json={"current_password": PW, "new_password": "a new passphrase"})
    assert ok.status_code == 204
    assert (await c.get("/api/me", headers=bearer(t1))).status_code == 200
    assert (await c.get("/api/me", headers=bearer(t2))).status_code == 401
    old = await c.post("/api/auth/login", json={"email": "alice@acme.com", "password": PW})
    assert old.status_code == 401
    new = await c.post("/api/auth/login",
                       json={"email": "alice@acme.com", "password": "a new passphrase"})
    assert new.status_code == 200


async def test_session_issuance_requires_current_password_hash(make_client) -> None:
    c, svc = await make_client(**LOCAL)
    original_token = await signup(c)
    assert isinstance(svc.auth, LocalAccounts)
    async with svc.db.sessionmaker() as s:
        cred = await s.get(LocalCredential, "alice@acme.com")
        assert cred is not None
        uid, old_hash = cred.user_id, cred.password_hash
    await svc.auth.set_password("alice@acme.com", "another valid passphrase")

    # A stale credential snapshot must not issue a session or persist a rehash.
    with pytest.raises(AuthError, match="don't match"):
        await svc.auth._start_session(uid, "alice@acme.com", "Alice", None,
                                      expected_hash=old_hash, new_hash="unused")
    assert (await c.get("/api/me", headers=bearer(original_token))).status_code == 401
    async with svc.db.sessionmaker() as s:
        assert (await s.execute(select(AuthSession))).scalars().all() == []
    login = await c.post("/api/auth/login", json={"email": "alice@acme.com",
                                                "password": "another valid passphrase"})
    assert login.status_code == 200


async def test_disabled_account_is_locked_out_at_once(make_client) -> None:
    c, svc = await make_client(**LOCAL)
    token = await signup(c)
    assert isinstance(svc.auth, LocalAccounts)
    async with svc.db.sessionmaker() as s:  # disable without the helper's session cleanup
        cred = await s.get(LocalCredential, "alice@acme.com")
        assert cred is not None
        cred.disabled = True
        await s.commit()
    r = await c.get("/api/me", headers=bearer(token))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "user_disabled"
    r = await c.post("/api/auth/login", json={"email": "alice@acme.com", "password": PW})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "user_disabled"
    await svc.auth.set_disabled("alice@acme.com", False)
    r = await c.post("/api/auth/login", json={"email": "alice@acme.com", "password": PW})
    assert r.status_code == 200


async def test_expired_and_forged_tokens(make_client) -> None:
    c, svc = await make_client(**LOCAL)
    token = await signup(c)
    async with svc.db.sessionmaker() as s:
        sess = (await s.execute(select(AuthSession))).scalar_one()
        sess.expires_at = sess.created_at.replace(year=2000)
        await s.commit()
    r = await c.get("/api/me", headers=bearer(token))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "token_expired"
    for forged in ("jls_" + "A" * 43, "not-a-session", "jls_" + "x" * 200):
        r = await c.get("/api/me", headers=bearer(forged))
        assert r.status_code == 401


async def test_signup_disabled_and_allow_list(make_client) -> None:
    c, _ = await make_client(**LOCAL, auth_signup_enabled=False)
    r = await c.post("/api/auth/signup", json={"email": "a@acme.com", "password": PW})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "signup_disabled"
    assert (await c.get("/api/config")).json()["auth"]["signup_enabled"] is False

    c2, _ = await make_client(**LOCAL, auth_allowed_email_domains=["acme.com"])
    r = await c2.post("/api/auth/signup", json={"email": "eve@evil.com", "password": PW})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "account_not_allowed"
    await signup(c2, "bob@acme.com")


async def test_accounts_only_see_their_own_data(make_client) -> None:
    c, svc = await make_client(**LOCAL)
    alice, bob = await signup(c), await signup(c, "bob@acme.com", name="Bob")
    r = await c.post("/api/tasks", headers=bearer(alice), json={"title": "Alice's task"})
    assert r.status_code == 201, r.text
    assert (await c.get("/api/tasks", headers=bearer(bob))).json() == []
    assert [t["title"] for t in (await c.get("/api/tasks", headers=bearer(alice))).json()] == [
        "Alice's task"]
    async with svc.db.sessionmaker() as s:
        users = (await s.execute(select(User.email))).scalars().all()
    assert sorted(u for u in users if u) == ["alice@acme.com", "bob@acme.com"]


async def test_admin_helpers_and_claim_local_data(make_client) -> None:
    c, svc = await make_client(**LOCAL)
    accounts = svc.auth
    assert isinstance(accounts, LocalAccounts)
    uid = await accounts.create_account("Admin@Acme.com", PW, "Admin")
    async with svc.db.sessionmaker() as s:
        s.add(Conversation(title="old chat"))  # created before sign-in existed: owner local
        s.add(Task(title="old task"))
        await s.commit()
    moved = await accounts.claim_local_data("admin@acme.com")
    assert moved["conversations"] == 1 and moved["tasks"] == 1
    async with svc.db.sessionmaker() as s:
        owners = (await s.execute(select(Task.user_id))).scalars().all()
    assert owners == [uid]

    token = (await c.post("/api/auth/login", json={"email": "admin@acme.com", "password": PW})
             ).json()["token"]
    await accounts.set_password("admin@acme.com", "brand new secret")
    assert (await c.get("/api/me", headers=bearer(token))).status_code == 401
    rows = await accounts.list_accounts()
    assert rows[0]["email"] == "admin@acme.com" and rows[0]["sessions"] == 0
    with pytest.raises(Exception, match="No account"):
        await accounts.set_disabled("nobody@acme.com", True)


async def test_routes_absent_for_other_providers(make_client) -> None:
    c, _ = await make_client()  # auth none
    r = await c.post("/api/auth/login", json={"email": "a@b.co", "password": PW})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_supported"


def test_session_lookup_is_fast_enough() -> None:
    # Guards the default cost: a hash should take well under a second on a normal machine.
    h = PasswordHasher(log_n=16)
    start = time.perf_counter()
    stored = h.hash("timing check")
    assert h.verify("timing check", stored)
    assert time.perf_counter() - start < 5
