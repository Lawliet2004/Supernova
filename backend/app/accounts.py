"""Built-in accounts: email + password sign-in stored in Jarvis's own database.

Used when ``JARVIS_AUTH_PROVIDER`` resolves to ``local``, which is the default when neither
Firebase nor a shared access token is configured. See docs/AUTH.md.

* **Passwords** are hashed with scrypt (stdlib ``hashlib.scrypt``; N=2**16, r=8, p=1, 16-byte
  random salt). The parameters are stored with each hash, so the cost can be raised later:
  older hashes are upgraded at the user's next sign-in.
* **Sessions** are 256-bit random bearer tokens (``jls_...``). The database keeps only their
  SHA-256, so a copy of the database cannot be replayed as a sign-in.
* **Real time**: every API request looks its session up, so signing out, "sign out
  everywhere", a password change or a disabled account takes effect on the very next request.
  The browser's heartbeat turns that into an immediate sign-out for idle tabs too.
* **Brute force**: sign-in attempts are rate-limited per IP (``JARVIS_AUTH_RATE_LIMIT_PER_MINUTE``)
  and per email address (10 failures in 15 minutes). An unknown email costs the same hashing
  work as a wrong password, so response times do not reveal which addresses have accounts.

Admin commands (run them in ``backend/``):

    python -m app.accounts list
    python -m app.accounts create you@example.com --name "Your Name"
    python -m app.accounts set-password you@example.com
    python -m app.accounts disable you@example.com       # also signs them out everywhere
    python -m app.accounts enable you@example.com
    python -m app.accounts sign-out you@example.com
    python -m app.accounts claim-local-data you@example.com
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import getpass
import hashlib
import hmac
import re
import secrets
import sys
import time
import uuid
from collections import OrderedDict, deque
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app.auth import AuthError, Principal
from app.config import Settings
from app.db import (
    LOCAL_USER_ID,
    AuthSession,
    Conversation,
    Database,
    LocalCredential,
    SecurityAuditLog,
    Task,
    UsageRecord,
    User,
    VerifiedDomain,
)

TOKEN_PREFIX = "jls_"  # noqa: S105 - marks session tokens, not a secret
MAX_PASSWORD_BYTES = 1024
EMAIL_RE = re.compile(r"[^@\s]{1,64}@[^@\s]{1,252}\.[^@\s.]{2,63}")
TOUCH_EVERY_S = 300  # write last_used_at at most every 5 minutes per session
FAIL_WINDOW_S = 900
FAIL_LIMIT = 10
COMMON_PASSWORDS = frozenset({
    "password", "password1", "password123", "12345678", "123456789", "1234567890", "qwerty123",
    "qwertyuiop", "iloveyou", "11111111", "00000000", "abc12345", "abcd1234", "letmein123",
    "welcome1", "welcome123", "changeme", "admin123", "passw0rd", "sunshine", "football",
    "baseball", "princess", "superman", "trustno1", "starwars", "whatever",
})

INVALID_SESSION = ("invalid_token", "Your session is invalid. Please sign in again.")
SIGNED_OUT = ("token_revoked", "You were signed out. Please sign in again.")
BAD_LOGIN = ("invalid_credentials",
             "That email and password don't match. Try again, or ask your administrator to "
             "reset your password.")


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime) -> datetime:
    """SQLite hands back naive datetimes; they were written in UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _token_id(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.b64decode(s + "=" * (-len(s) % 4))


def normalize_email(email: str) -> str:
    e = (email or "").strip().lower()
    if len(e) > 320 or not EMAIL_RE.fullmatch(e):
        raise AuthError("invalid_email", "Enter a valid email address.", 400)
    return e


# --------------------------------------------------------------------------- passwords
class PasswordHasher:
    """scrypt with the parameters stored in the hash: ``scrypt$log_n$r$p$salt$key``."""

    def __init__(self, log_n: int = 16, r: int = 8, p: int = 1) -> None:
        self.log_n, self.r, self.p = log_n, r, p

    @staticmethod
    def _derive(password: str, salt: bytes, log_n: int, r: int, p: int) -> bytes:
        n = 1 << log_n
        maxmem = 128 * r * (n + 2) + 128 * r * p + (1 << 20)
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=maxmem,
                              dklen=32)

    def hash(self, password: str) -> str:
        salt = secrets.token_bytes(16)
        key = self._derive(password, salt, self.log_n, self.r, self.p)
        return f"scrypt${self.log_n}${self.r}${self.p}${_b64(salt)}${_b64(key)}"

    def verify(self, password: str, stored: str) -> bool:
        try:
            alg, log_n, r, p, salt, key = stored.split("$")
            if alg != "scrypt" or not 10 <= int(log_n) <= 20:
                return False
            derived = self._derive(password, _unb64(salt), int(log_n), int(r), int(p))
        except (ValueError, TypeError):
            return False
        return hmac.compare_digest(derived, _unb64(key))

    def needs_rehash(self, stored: str) -> bool:
        return not stored.startswith(f"scrypt${self.log_n}${self.r}${self.p}$")


class FailureTracker:
    """Failed sign-ins per email address, in process memory (see RateLimiter's caveat)."""

    def __init__(self, limit: int = FAIL_LIMIT, window_s: float = FAIL_WINDOW_S,
                 max_keys: int = 50_000) -> None:
        self.limit, self.window_s = limit, window_s
        self.max_keys = max(1, max_keys)
        self._fails: OrderedDict[str, deque[float]] = OrderedDict()

    def _recent(self, key: str, now: float) -> deque[float]:
        cutoff = now - self.window_s
        while self._fails and next(iter(self._fails.values()))[-1] < cutoff:
            self._fails.popitem(last=False)
        q = self._fails.get(key)
        if q is None:
            return deque()
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        return len(self._recent(key, time.monotonic())) >= self.limit

    def add(self, key: str) -> None:
        now = time.monotonic()
        q = self._recent(key, now)
        if len(q) >= self.limit:
            return
        q.append(now)
        self._fails[key] = q
        self._fails.move_to_end(key)
        if len(self._fails) > self.max_keys:
            self._fails.popitem(last=False)

    def clear(self, key: str) -> None:
        self._fails.pop(key, None)


# ---------------------------------------------------------------------------- service
class LocalAccounts:
    """Sign-up, sign-in and session checks for built-in accounts. Implements the
    ``Authenticator`` protocol of ``app.auth``, so the rest of the API treats these accounts
    exactly like Firebase ones."""

    def __init__(self, settings: Settings, db: Database) -> None:
        self.s = settings
        self.db = db
        self.hasher = PasswordHasher(settings.auth_scrypt_log_n)
        self.failures = FailureTracker()
        self._hash_slots = asyncio.Semaphore(4)  # bound memory: each hash uses ~64 MiB
        self._dummy: str | None = None

    @property
    def can_revoke(self) -> bool:
        return True

    # -- helpers --------------------------------------------------------------------
    async def _hash(self, password: str) -> str:
        async with self._hash_slots:
            return await asyncio.to_thread(self.hasher.hash, password)

    async def _check(self, password: str, stored: str | None) -> bool:
        if stored is None:  # unknown account: spend the same work as a real check
            if self._dummy is None:
                self._dummy = await self._hash(secrets.token_urlsafe(16))
            stored = self._dummy
        if len(password.encode()) > MAX_PASSWORD_BYTES:
            return False
        async with self._hash_slots:
            ok = await asyncio.to_thread(self.hasher.verify, password, stored)
        return ok and stored is not self._dummy

    def check_password_rules(self, password: str) -> None:
        if len(password) < self.s.auth_password_min_length:
            raise AuthError("weak_password", f"Use at least {self.s.auth_password_min_length} "
                            "characters for your password.", 400)
        if len(password.encode()) > MAX_PASSWORD_BYTES:
            raise AuthError("weak_password", "That password is too long.", 400)
        if not password.strip() or password.lower() in COMMON_PASSWORDS:
            raise AuthError("weak_password", "That password is too easy to guess. Choose "
                            "another one.", 400)

    def check_policy(self, email: str) -> None:
        domains, emails = self.s.auth_allowed_email_domains, self.s.auth_allowed_emails
        if (domains or emails) and not (email in emails or email.rsplit("@", 1)[-1] in domains):
            raise AuthError("account_not_allowed", "This account is not allowed on this "
                            "workspace. Ask the administrator for access.", 403)

    @staticmethod
    def _profile(uid: str, email: str, name: str | None) -> dict[str, Any]:
        return {"uid": uid, "email": email, "name": name, "email_verified": False,
                "provider": "password"}

    async def _start_session(self, uid: str, email: str, name: str | None,
                             user_agent: str | None, *, expected_hash: str,
                             new_hash: str | None = None) -> dict[str, Any]:
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        now = _now()
        expires = now + timedelta(days=self.s.auth_session_days)
        async with self.db.sessionmaker() as s:
            # Lock/recheck the credential row in the same write transaction as issuance.
            # Password changes and disables write this same row before revoking sessions.
            q = update(LocalCredential).where(LocalCredential.user_id == uid,
                                              LocalCredential.disabled.is_(False),
                                              LocalCredential.password_hash == expected_hash)
            result = await s.execute(q.values(
                password_hash=new_hash if new_hash is not None else LocalCredential.password_hash)
                .execution_options(synchronize_session=False))
            if getattr(result, "rowcount", 0) != 1:
                raise AuthError(*BAD_LOGIN)
            await s.execute(delete(AuthSession).where(AuthSession.user_id == uid,
                                                      AuthSession.expires_at <= now))
            s.add(AuthSession(id=_token_id(token), user_id=uid, created_at=now,
                              last_used_at=now, expires_at=expires,
                              user_agent=(user_agent or "")[:200] or None))
            await s.commit()
        return {"token": token, "expires_at": int(expires.timestamp()),
                "user": self._profile(uid, email, name)}

    # -- account lifecycle ----------------------------------------------------------
    async def create_account(self, email: str, password: str, name: str | None = None) -> str:
        """Create an account and return its uid. No sign-up or allow-list checks (admin use)."""
        uid, _ = await self._create_account(email, password, name)
        return uid

    async def _create_account(self, email: str, password: str,
                              name: str | None) -> tuple[str, str]:
        email = normalize_email(email)
        self.check_password_rules(password)
        password_hash = await self._hash(password)
        uid = uuid.uuid4().hex
        name = (name or "").strip()[:200] or None
        async with self.db.sessionmaker() as s:
            s.add(LocalCredential(email=email, user_id=uid, password_hash=password_hash))
            s.add(User(id=uid, email=email, email_verified=False, display_name=name,
                       sign_in_provider="password"))
            try:
                await s.commit()
            except IntegrityError as exc:
                raise AuthError("email_exists", "An account with this email already exists. "
                                "Sign in instead.", 409) from exc
        return uid, password_hash

    async def sign_up(self, email: str, password: str, name: str | None,
                      user_agent: str | None) -> dict[str, Any]:
        if not self.s.auth_signup_enabled:
            raise AuthError("signup_disabled", "New accounts can't be created here. Ask the "
                            "administrator to create one for you.", 403)
        email = normalize_email(email)
        self.check_policy(email)
        uid, password_hash = await self._create_account(email, password, name)
        return await self._start_session(uid, email, (name or "").strip()[:200] or None,
                                         user_agent, expected_hash=password_hash)

    async def sign_in(self, email: str, password: str,
                      user_agent: str | None) -> dict[str, Any]:
        email = normalize_email(email)
        if self.failures.blocked(email):
            raise AuthError("too_many_attempts", "Too many failed sign-ins for this account. "
                            "Wait 15 minutes, then try again.", 429)
        async with self.db.sessionmaker() as s:
            cred = await s.get(LocalCredential, email)
            user = await s.get(User, cred.user_id) if cred else None
        if not await self._check(password, cred.password_hash if cred else None) or not cred:
            self.failures.add(email)
            raise AuthError(*BAD_LOGIN)
        if cred.disabled:
            raise AuthError("user_disabled", "This account has been disabled. Contact your "
                            "administrator.", 403)
        self.check_policy(email)
        new_hash = (await self._hash(password)
                    if self.hasher.needs_rehash(cred.password_hash) else None)
        session = await self._start_session(cred.user_id, email,
                                            user.display_name if user else None, user_agent,
                                            expected_hash=cred.password_hash, new_hash=new_hash)
        self.failures.clear(email)
        return session

    async def change_password(self, uid: str, current: str, new: str, keep_token: str) -> None:
        """Change the password and sign out every other session of this account."""
        async with self.db.sessionmaker() as s:
            cred = await s.scalar(select(LocalCredential).where(LocalCredential.user_id == uid))
        if cred is None:
            raise AuthError("not_supported", "This account has no password.", 400)
        if self.failures.blocked(cred.email):
            raise AuthError("too_many_attempts", "Too many failed attempts. Wait 15 minutes, "
                            "then try again.", 429)
        if not await self._check(current, cred.password_hash):
            self.failures.add(cred.email)
            raise AuthError("wrong_password", "Your current password isn't right.", 400)
        self.check_password_rules(new)
        await self._set_password(cred.email, new, keep=_token_id(keep_token),
                                 expected_hash=cred.password_hash)

    async def _set_password(self, email: str, password: str, keep: str | None = None,
                            *, expected_hash: str | None = None) -> None:
        uid = await self._uid(email)
        password_hash = await self._hash(password)
        async with self.db.sessionmaker() as s:
            update_cred = update(LocalCredential).where(LocalCredential.user_id == uid)
            if expected_hash is not None:
                update_cred = update_cred.where(LocalCredential.disabled.is_(False),
                                               LocalCredential.password_hash == expected_hash)
            result = await s.execute(update_cred.values(password_hash=password_hash,
                                                        password_changed_at=_now())
                                     .execution_options(synchronize_session=False))
            if getattr(result, "rowcount", 0) != 1:
                if expected_hash is not None:
                    raise AuthError("credentials_changed", "Account changed. Sign in again.",
                                    409)
                raise AuthError("account_not_found", f"No account for {email}.", 404)
            q = delete(AuthSession).where(AuthSession.user_id == uid)
            if keep:
                q = q.where(AuthSession.id != keep)
            await s.execute(q)
            await s.commit()

    # -- sessions (Authenticator protocol) --------------------------------------------
    async def verify(self, id_token: str) -> Principal:
        if not id_token.startswith(TOKEN_PREFIX) or len(id_token) > 100:
            raise AuthError(*INVALID_SESSION)
        sid = _token_id(id_token)
        now = _now()
        async with self.db.sessionmaker() as s:
            row = (await s.execute(
                select(AuthSession, LocalCredential, User)
                .join(LocalCredential, LocalCredential.user_id == AuthSession.user_id)
                .outerjoin(User, User.id == AuthSession.user_id)
                .where(AuthSession.id == sid))).first()
            if row is None:
                raise AuthError(*SIGNED_OUT)
            sess, cred, user = row
            if _aware(sess.expires_at) <= now:
                await s.delete(sess)
                await s.commit()
                raise AuthError("token_expired", "Your session expired. Please sign in again.")
            if cred.disabled:
                raise AuthError("user_disabled", "This account has been disabled.")
            if (now - _aware(sess.last_used_at)).total_seconds() > TOUCH_EVERY_S:
                sess.last_used_at = now
                await s.commit()
        self.check_policy(cred.email)
        created = _aware(sess.created_at)
        return Principal(uid=cred.user_id, provider="password", email=cred.email,
                         email_verified=False, name=user.display_name if user else None,
                         auth_time=int(created.timestamp()), issued_at=int(created.timestamp()),
                         expires_at=int(_aware(sess.expires_at).timestamp()))

    async def sign_out(self, token: str) -> None:
        async with self.db.sessionmaker() as s:
            await s.execute(delete(AuthSession).where(AuthSession.id == _token_id(token)))
            await s.commit()

    async def revoke_sessions(self, uid: str) -> None:
        async with self.db.sessionmaker() as s:
            await s.execute(delete(AuthSession).where(AuthSession.user_id == uid))
            await s.commit()

    # -- admin --------------------------------------------------------------------------
    async def _uid(self, email: str) -> str:
        async with self.db.sessionmaker() as s:
            cred = await s.get(LocalCredential, normalize_email(email))
        if cred is None:
            raise AuthError("account_not_found", f"No account for {email}.", 404)
        return cred.user_id

    async def set_disabled(self, email: str, disabled: bool) -> None:
        uid = await self._uid(email)
        async with self.db.sessionmaker() as s:
            await s.execute(update(LocalCredential).where(LocalCredential.user_id == uid)
                            .values(disabled=disabled))
            if disabled:
                await s.execute(delete(AuthSession).where(AuthSession.user_id == uid))
            await s.commit()

    async def set_password(self, email: str, password: str) -> None:
        self.check_password_rules(password)
        await self._set_password(normalize_email(email), password)

    async def list_accounts(self) -> list[dict[str, Any]]:
        now = _now()
        async with self.db.sessionmaker() as s:
            rows = (await s.execute(
                select(LocalCredential, User).outerjoin(User, User.id == LocalCredential.user_id)
                .order_by(LocalCredential.created_at))).all()
            live = (await s.execute(select(AuthSession.user_id)
                                    .where(AuthSession.expires_at > now))).scalars().all()
        return [{"email": c.email, "uid": c.user_id, "name": u.display_name if u else None,
                 "disabled": c.disabled, "sessions": live.count(c.user_id),
                 "created_at": _aware(c.created_at).isoformat(timespec="seconds"),
                 "last_seen_at": _aware(u.last_seen_at).isoformat(timespec="seconds")
                 if u else None} for c, u in rows]

    async def claim_local_data(self, email: str) -> dict[str, int]:
        """Give data created before sign-in existed (owner ``local``) to this account."""
        uid = await self._uid(email)
        moved: dict[str, int] = {}
        async with self.db.sessionmaker() as s:
            for model in (Conversation, Task, UsageRecord, SecurityAuditLog):
                res = await s.execute(update(model).where(model.user_id == LOCAL_USER_ID)
                                      .values(user_id=uid))
                moved[model.__tablename__] = res.rowcount or 0  # type: ignore[attr-defined]
            mine = set((await s.execute(select(VerifiedDomain.domain)
                                        .where(VerifiedDomain.user_id == uid))).scalars())
            q = update(VerifiedDomain).where(VerifiedDomain.user_id == LOCAL_USER_ID)
            if mine:
                q = q.where(VerifiedDomain.domain.not_in(mine))
            res = await s.execute(q.values(user_id=uid))
            moved["verified_domains"] = res.rowcount or 0  # type: ignore[attr-defined]
            await s.commit()
        return moved


# ------------------------------------------------------------------------------- CLI
def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("New password: ")
    if getpass.getpass("Repeat it: ") != first:
        raise SystemExit("The passwords don't match.")
    return first


async def _cli(args: argparse.Namespace) -> None:
    from app.config import get_settings
    from app.main import run_migrations

    settings = get_settings()
    await asyncio.to_thread(run_migrations, settings.database_url)
    db = Database(settings.database_url)
    accounts = LocalAccounts(settings, db)
    try:
        if args.cmd == "list":
            rows = await accounts.list_accounts()
            if not rows:
                print("No accounts yet.")
            for r in rows:
                flag = " [disabled]" if r["disabled"] else ""
                print(f"{r['email']}{flag}  name={r['name'] or '-'}  sessions={r['sessions']}  "
                      f"created={r['created_at']}  last_seen={r['last_seen_at'] or '-'}")
        elif args.cmd == "create":
            await accounts.create_account(args.email, _read_password(args.password_stdin),
                                          args.name)
            print(f"Created {args.email.strip().lower()}.")
        elif args.cmd == "set-password":
            await accounts.set_password(args.email, _read_password(args.password_stdin))
            print("Password changed; every session of this account was signed out.")
        elif args.cmd in {"disable", "enable"}:
            await accounts.set_disabled(args.email, args.cmd == "disable")
            print(f"Account {args.cmd}d.")
        elif args.cmd == "sign-out":
            await accounts.revoke_sessions(await accounts._uid(args.email))
            print("Signed out on every device.")
        elif args.cmd == "claim-local-data":
            moved = await accounts.claim_local_data(args.email)
            print("Moved to this account: " + ", ".join(f"{k}={v}" for k, v in moved.items()))
    except AuthError as exc:
        raise SystemExit(exc.message) from exc
    finally:
        await db.dispose()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m app.accounts",
                                description="Manage Jarvis's built-in email + password accounts.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list accounts")
    for name, text in (("create", "create an account"),
                       ("set-password", "set a new password (signs the account out everywhere)"),
                       ("disable", "block an account and sign it out everywhere"),
                       ("enable", "unblock an account"),
                       ("sign-out", "sign an account out on every device"),
                       ("claim-local-data", "give data created before sign-in to this account")):
        sp = sub.add_parser(name, help=text)
        sp.add_argument("email")
        if name in {"create", "set-password"}:
            sp.add_argument("--password-stdin", action="store_true",
                            help="read the password from the first line of stdin")
        if name == "create":
            sp.add_argument("--name", default=None)
    asyncio.run(_cli(p.parse_args(argv)))


if __name__ == "__main__":
    main()
