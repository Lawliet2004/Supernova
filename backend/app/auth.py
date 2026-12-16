"""Authentication: who is calling, and are they still allowed in.

Providers (``JARVIS_AUTH_PROVIDER``, see docs/AUTH.md):

* ``none``: development only. Every request is the ``local`` user.
* ``token``: one shared bearer token (``JARVIS_ACCESS_TOKEN``). Every request is ``local``.
* ``firebase``: per-user accounts (email/password and Google) via Firebase Authentication.
* ``local``: per-user email + password accounts stored by Jarvis itself (``app.accounts``).

Firebase flow: the browser signs in with the Firebase JS SDK and sends its short-lived ID
token (``Authorization: Bearer <id token>``). ``FirebaseAuthenticator.verify``:

1. checks the RS256 signature against Google's published certificates (cached for as long as
   Google's ``Cache-Control`` allows; refetched on an unknown key id), and the ``aud``,
   ``iss``, ``exp``, ``iat``, ``sub`` and ``auth_time`` claims, as Firebase documents;
2. applies the deployment's policy: no anonymous accounts, verified email for password
   accounts, optional allowed email domains / addresses;
3. when a service account is configured, asks Firebase (Identity Toolkit ``accounts:lookup``)
   whether the account was disabled, deleted or had its sessions revoked. The answer is cached
   per user for ``JARVIS_AUTH_SESSION_CHECK_TTL_S`` seconds, so these changes lock the user
   out of the API within that window rather than when the ID token expires (up to an hour).

No Google SDK is needed: PyJWT does the signature work, and the service-account OAuth grant
(RFC 7523 JWT bearer) is a single signed POST.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.x509 import load_pem_x509_certificate
from fastapi import HTTPException, Request, status

from app.config import Settings
from app.db import LOCAL_USER_ID, Database
from app.logging_setup import log

logger = logging.getLogger("jarvis.auth")

GOOGLE_CERTS_URL = ("https://www.googleapis.com/robot/v1/metadata/x509/"
                    "securetoken@system.gserviceaccount.com")
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - URL, not a secret
IDENTITY_TOOLKIT = "https://identitytoolkit.googleapis.com/v1"
ADMIN_SCOPES = ("https://www.googleapis.com/auth/identitytoolkit "
                "https://www.googleapis.com/auth/cloud-platform")
_MAX_AGE = re.compile(r"max-age=(\d+)")
# Codes that mean "this session is over": the browser signs the user out when it sees one.
SESSION_ENDED = frozenset({"token_revoked", "user_disabled", "account_not_found"})


class AuthError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    def http(self) -> HTTPException:
        headers = {"WWW-Authenticate": "Bearer"} if self.status_code == 401 else None
        return HTTPException(self.status_code, {"code": self.code, "message": self.message},
                             headers=headers)


@dataclass(frozen=True)
class Principal:
    """The caller of one request."""

    uid: str
    provider: str  # none | token | password | google.com | ...
    email: str | None = None
    email_verified: bool = False
    name: str | None = None
    picture: str | None = None
    auth_time: int | None = None
    issued_at: int | None = None
    expires_at: int | None = None

    @property
    def is_local(self) -> bool:
        return self.uid == LOCAL_USER_ID

    def public(self) -> dict[str, Any]:
        return {"uid": self.uid, "email": self.email, "email_verified": self.email_verified,
                "name": self.name, "picture": self.picture, "provider": self.provider,
                "expires_at": self.expires_at}


LOCAL_PRINCIPAL = Principal(uid=LOCAL_USER_ID, provider="none")


class Authenticator(Protocol):
    async def verify(self, id_token: str) -> Principal: ...

    async def revoke_sessions(self, uid: str) -> None: ...

    @property
    def can_revoke(self) -> bool: ...


# ----------------------------------------------------------------------- certificates
class GoogleCertCache:
    """Google's rotating token-signing certificates, keyed by ``kid``."""

    def __init__(self, http: httpx.AsyncClient, url: str = GOOGLE_CERTS_URL) -> None:
        self.http = http
        self.url = url
        self._keys: dict[str, RSAPublicKey] = {}
        self._expires = 0.0
        self._last_fetch = 0.0
        self._lock = asyncio.Lock()

    async def key(self, kid: str) -> RSAPublicKey | None:
        now = time.monotonic()
        if now >= self._expires:
            await self._refresh(force=False)
        elif kid not in self._keys and now - self._last_fetch > 30:
            await self._refresh(force=True)  # keys rotated early; at most every 30 s
        return self._keys.get(kid)

    async def _refresh(self, *, force: bool) -> None:
        async with self._lock:
            if not force and time.monotonic() < self._expires:
                return  # another request refreshed while we waited
            try:
                resp = await self.http.get(self.url, timeout=5.0)
                resp.raise_for_status()
                data = resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                self._last_fetch = time.monotonic()
                if self._keys:  # keep serving the last good keys
                    log(logger, logging.WARNING, "cert refresh failed; using cached keys")
                    return
                raise AuthError("auth_unavailable", "Sign-in service is unreachable. Try "
                                "again shortly.", 503) from exc
            keys: dict[str, RSAPublicKey] = {}
            for kid, pem in data.items():
                pub = load_pem_x509_certificate(pem.encode()).public_key()
                if isinstance(pub, RSAPublicKey):
                    keys[kid] = pub
            m = _MAX_AGE.search(resp.headers.get("cache-control", ""))
            ttl = min(int(m.group(1)), 86_400) if m else 3600
            self._keys = keys
            self._last_fetch = time.monotonic()
            self._expires = self._last_fetch + ttl


# -------------------------------------------------------------------- service account
@dataclass(frozen=True)
class ServiceAccount:
    client_email: str
    private_key: str
    token_uri: str = GOOGLE_TOKEN_URL

    @classmethod
    def from_settings(cls, s: Settings) -> ServiceAccount | None:
        if s.firebase_service_account_file is not None:
            data = json.loads(s.firebase_service_account_file.read_text(encoding="utf-8"))
            return cls(client_email=data["client_email"], private_key=data["private_key"],
                       token_uri=data.get("token_uri") or GOOGLE_TOKEN_URL)
        if s.firebase_client_email and s.firebase_private_key is not None:
            # .env files usually hold the PEM on one line with literal "\n" sequences.
            key = s.firebase_private_key.get_secret_value().strip().strip('"')
            return cls(client_email=s.firebase_client_email, private_key=key.replace("\\n", "\n"))
        return None


class FirebaseAdmin:
    """The two Identity Toolkit admin calls Jarvis needs, over plain HTTPS."""

    def __init__(self, project_id: str, account: ServiceAccount, http: httpx.AsyncClient,
                 base_url: str = IDENTITY_TOOLKIT) -> None:
        self.project_id = project_id
        self.account = account
        self.http = http
        self.base_url = base_url
        self._token: tuple[str, float] | None = None
        self._lock = asyncio.Lock()

    async def _access_token(self) -> str:
        async with self._lock:
            if self._token and time.time() < self._token[1] - 60:
                return self._token[0]
            now = int(time.time())
            assertion = jwt.encode({"iss": self.account.client_email, "scope": ADMIN_SCOPES,
                                    "aud": self.account.token_uri, "iat": now, "exp": now + 3600},
                                   self.account.private_key, algorithm="RS256")
            resp = await self.http.post(self.account.token_uri, data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion}, timeout=8.0)
            if resp.status_code != 200:
                log(logger, logging.ERROR, "service account token refused",
                    status=resp.status_code)
                raise AuthError("auth_unavailable", "Sign-in service is misconfigured.", 503)
            body = resp.json()
            self._token = (body["access_token"], time.time() + int(body.get("expires_in", 3600)))
            return self._token[0]

    async def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        token = await self._access_token()
        resp = await self.http.post(f"{self.base_url}/projects/{self.project_id}/{path}",
                                    json=payload, headers={"Authorization": f"Bearer {token}"},
                                    timeout=8.0)
        if resp.status_code != 200:
            log(logger, logging.WARNING, "identity toolkit error", path=path,
                status=resp.status_code)
            raise AuthError("auth_unavailable", "Sign-in service is unavailable.", 503)
        data: dict[str, Any] = resp.json()
        return data

    async def lookup(self, uid: str) -> dict[str, Any] | None:
        """The account record, or None when it no longer exists."""
        users = (await self._post("accounts:lookup", {"localId": [uid]})).get("users") or []
        return users[0] if users else None

    async def revoke_sessions(self, uid: str) -> None:
        """Invalidate every refresh token and every ID token issued before now."""
        await self._post("accounts:update", {"localId": uid, "validSince": str(int(time.time()))})


# ------------------------------------------------------------------------ verifier
@dataclass
class _AccountState:
    disabled: bool
    valid_since: int
    exists: bool
    checked_at: float


class FirebaseAuthenticator:
    def __init__(self, settings: Settings, http: httpx.AsyncClient,
                 certs: GoogleCertCache | None = None, admin: FirebaseAdmin | None = None
                 ) -> None:
        assert settings.firebase_project_id
        self.s = settings
        self.project_id = settings.firebase_project_id
        self.issuer = f"https://securetoken.google.com/{self.project_id}"
        self.certs = certs or GoogleCertCache(http)
        if admin is None and settings.auth_check_revoked:
            account = ServiceAccount.from_settings(settings)
            admin = FirebaseAdmin(self.project_id, account, http) if account else None
        self.admin = admin
        self._states: OrderedDict[str, _AccountState] = OrderedDict()
        self._inflight: dict[str, asyncio.Task[_AccountState]] = {}

    @property
    def can_revoke(self) -> bool:
        return self.admin is not None

    async def verify(self, id_token: str) -> Principal:
        claims = await self._decode(id_token)
        principal = self._principal(claims)
        self._check_policy(principal)
        if self.admin is not None and self.s.auth_check_revoked:
            await self._check_session(principal)
        return principal

    async def revoke_sessions(self, uid: str) -> None:
        if self.admin is None:
            raise AuthError("not_configured", "Signing out other devices needs the Firebase "
                            "service account on the server.", 503)
        await self.admin.revoke_sessions(uid)
        self._states.pop(uid, None)

    # -- 1. token -----------------------------------------------------------------
    async def _decode(self, token: str) -> dict[str, Any]:
        invalid = AuthError("invalid_token", "Your session is invalid. Please sign in again.")
        if not token or len(token) > 8192 or token.count(".") != 2:
            raise invalid
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise invalid from exc
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise invalid
        key = await self.certs.key(header["kid"])
        if key is None:
            raise invalid
        try:
            claims: dict[str, Any] = jwt.decode(
                token, key, algorithms=["RS256"], audience=self.project_id, issuer=self.issuer,
                leeway=self.s.auth_clock_skew_s,
                options={"require": ["exp", "iat", "aud", "iss", "sub", "auth_time"]})
        except jwt.ExpiredSignatureError as exc:
            raise AuthError("token_expired", "Your session expired. Please sign in "
                            "again.") from exc
        except jwt.PyJWTError as exc:
            raise invalid from exc
        sub = claims.get("sub")
        auth_time = claims.get("auth_time")
        if not isinstance(sub, str) or not 0 < len(sub) <= 128:
            raise invalid
        if not isinstance(auth_time, int) or auth_time > time.time() + self.s.auth_clock_skew_s:
            raise invalid
        return claims

    @staticmethod
    def _principal(c: dict[str, Any]) -> Principal:
        raw = c.get("firebase")
        fb: dict[str, Any] = raw if isinstance(raw, dict) else {}
        email = c.get("email")
        return Principal(
            uid=c["sub"], provider=str(fb.get("sign_in_provider") or "unknown"),
            email=email.lower() if isinstance(email, str) else None,
            email_verified=c.get("email_verified") is True,
            name=str(c["name"])[:200] if c.get("name") else None,
            picture=str(c["picture"])[:2048] if c.get("picture") else None,
            auth_time=int(c["auth_time"]), issued_at=int(c["iat"]), expires_at=int(c["exp"]))

    # -- 2. policy ----------------------------------------------------------------
    def _check_policy(self, p: Principal) -> None:
        if p.provider == "anonymous":
            raise AuthError("account_not_allowed", "Guest accounts cannot use Jarvis. "
                            "Sign in with Google or email.", 403)
        if self.s.auth_require_verified_email and p.provider == "password" \
                and not p.email_verified:
            raise AuthError("email_not_verified", "Confirm your email address first: open "
                            "the link we sent you.", 403)
        domains, emails = self.s.auth_allowed_email_domains, self.s.auth_allowed_emails
        if domains or emails:
            # Only a verified address proves membership of an allowed domain.
            allowed = p.email is not None and p.email_verified and (
                p.email in emails or p.email.rsplit("@", 1)[-1] in domains)
            if not allowed:
                raise AuthError("account_not_allowed", "This account is not allowed on this "
                                "workspace. Ask the administrator for access.", 403)

    # -- 3. real-time account state -------------------------------------------------
    async def _check_session(self, p: Principal) -> None:
        state = await self._state(p.uid)
        if not state.exists:
            raise AuthError("account_not_found", "This account no longer exists.")
        if state.disabled:
            raise AuthError("user_disabled", "This account has been disabled.")
        # Same rule as the Firebase Admin SDK: tokens issued before validSince are revoked.
        if p.issued_at is not None and p.issued_at < state.valid_since:
            raise AuthError("token_revoked", "You were signed out. Please sign in again.")

    async def _state(self, uid: str) -> _AccountState:
        cached = self._states.get(uid)
        ttl = self.s.auth_session_check_ttl_s
        if cached and time.monotonic() - cached.checked_at < ttl:
            return cached
        task = self._inflight.get(uid)
        if task is None:  # one lookup per user at a time, however many requests arrive
            task = asyncio.ensure_future(self._fetch_state(uid))
            self._inflight[uid] = task
            task.add_done_callback(lambda _: self._inflight.pop(uid, None))
        try:
            state = await asyncio.shield(task)
        except AuthError:
            if cached and time.monotonic() - cached.checked_at < 600:
                return cached  # Firebase briefly unreachable: trust a recent answer
            raise
        self._states[uid] = state
        self._states.move_to_end(uid)
        while len(self._states) > 10_000:
            self._states.popitem(last=False)
        return state

    async def _fetch_state(self, uid: str) -> _AccountState:
        assert self.admin is not None
        try:
            rec = await self.admin.lookup(uid)
        except httpx.HTTPError as exc:
            raise AuthError("auth_unavailable", "Sign-in service is unreachable.", 503) from exc
        now = time.monotonic()
        if rec is None:
            return _AccountState(disabled=True, valid_since=0, exists=False, checked_at=now)
        return _AccountState(disabled=bool(rec.get("disabled")),
                             valid_since=int(rec.get("validSince") or 0), exists=True,
                             checked_at=now)


def build_authenticator(settings: Settings, http: httpx.AsyncClient,
                        db: Database | None = None) -> Authenticator | None:
    provider = settings.resolved_auth_provider
    if provider == "local":
        assert db is not None
        from app.accounts import LocalAccounts

        return LocalAccounts(settings, db)
    if provider != "firebase":
        return None
    return FirebaseAuthenticator(settings, http)


# --------------------------------------------------------------------- dependency
def bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def require_user(settings: Settings) -> Callable[[Request], Awaitable[Principal]]:
    """FastAPI dependency: authenticate the request and store the caller on
    ``request.state.principal``."""
    provider = settings.resolved_auth_provider

    async def dep(request: Request) -> Principal:
        if provider == "none":
            principal = LOCAL_PRINCIPAL
        elif provider == "token":
            assert settings.access_token is not None
            expected = settings.access_token.get_secret_value().encode()
            if not hmac.compare_digest(bearer(request).encode(), expected):
                raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                    {"code": "invalid_token",
                                     "message": "Missing or invalid access token."},
                                    headers={"WWW-Authenticate": "Bearer"})
            principal = Principal(uid=LOCAL_USER_ID, provider="token")
        else:
            svc = request.app.state.services
            token = bearer(request)
            if not token:
                raise AuthError("not_signed_in", "Please sign in.").http()
            try:
                principal = await svc.auth.verify(token)
            except AuthError as exc:
                if exc.code not in {"token_expired", "not_signed_in"}:
                    log(logger, logging.INFO, "auth refused", code=exc.code,
                        token=hashlib.sha256(token.encode()).hexdigest()[:12])
                raise exc.http() from exc
            await svc.users.touch(principal)
        request.state.principal = principal
        return principal

    return dep


def current_principal(request: Request) -> Principal:
    """The authenticated caller (set by ``require_user``)."""
    p: Principal | None = getattr(request.state, "principal", None)
    if p is None:
        raise AuthError("not_signed_in", "Please sign in.").http()
    return p
