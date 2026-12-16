"""Rate limiting and security headers. Authentication lives in ``app.auth``."""

from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable

from fastapi import HTTPException, Request, status
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings
from app.logging_setup import request_id_var

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; "
       "font-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; "
       "form-action 'self'")


def build_csp(settings: Settings) -> str:
    """The base policy, widened just enough for Firebase Auth when it is enabled: its REST
    endpoints, Google's sign-in helper script, the auth-domain iframe, and profile photos."""
    if settings.resolved_auth_provider != "firebase":
        return CSP
    auth_domain = settings.firebase_auth_domain or f"{settings.firebase_project_id}.firebaseapp.com"
    return ("default-src 'self'; script-src 'self' https://apis.google.com; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https://*.googleusercontent.com; media-src 'self' blob:; "
            "connect-src 'self' https://identitytoolkit.googleapis.com "
            "https://securetoken.googleapis.com; "
            f"frame-src https://{auth_domain}; "
            "font-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; "
            "form-action 'self'")


def client_ip(request: Request, trust_proxy: bool) -> str:
    if trust_proxy:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """Sliding-window limiter, in process memory.

    Correct for a single instance. When running more than one instance, replace with a shared
    store (e.g. Redis) or enforce at the proxy; see docs/PLAN.md.
    """

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> float | None:
        """Returns seconds to wait if limited, else None (and records the hit)."""
        if self.per_minute <= 0:
            return None
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.per_minute:
            return max(0.0, 60 - (now - q[0]))
        q.append(now)
        if len(self._hits) > 10_000:  # bound memory under IP churn
            for k in [k for k, v in self._hits.items() if not v][:5000]:
                del self._hits[k]
        return None


def rate_limit_key(request: Request, settings: Settings) -> str:
    """Signed-in users are limited per account (several people can share an office IP);
    everyone else per client IP."""
    principal = getattr(request.state, "principal", None)
    if principal is not None and not principal.is_local:
        return f"user:{principal.uid}"
    return f"ip:{client_ip(request, settings.trust_proxy_headers)}"


def rate_limit(settings: Settings, limiter: RateLimiter) -> Callable[[Request], Awaitable[None]]:
    async def dep(request: Request) -> None:
        wait = limiter.check(rate_limit_key(request, settings))
        if wait is not None:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                "Too many requests. Slow down.",
                                headers={"Retry-After": str(int(wait) + 1)})

    return dep


class SecurityHeadersMiddleware:
    """Pure ASGI middleware (safe with streaming responses): request id + security headers."""

    def __init__(self, app: ASGIApp, production: bool, csp: str = CSP,
                 allow_popups: bool = False) -> None:
        self.app = app
        self.production = production
        self.csp = csp
        # Google sign-in runs in a popup that must be able to report back to this window.
        self.coop = "same-origin-allow-popups" if allow_popups else "same-origin"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        incoming = Headers(scope=scope).get("x-request-id", "")
        rid = incoming if incoming.isalnum() and len(incoming) <= 64 else uuid.uuid4().hex[:16]

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h["X-Request-ID"] = rid
                h["X-Content-Type-Options"] = "nosniff"
                h["Referrer-Policy"] = "no-referrer"
                h["X-Frame-Options"] = "DENY"
                h["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
                h["Cross-Origin-Opener-Policy"] = self.coop
                if not path.startswith("/docs"):
                    h["Content-Security-Policy"] = self.csp
                if self.production:
                    h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
                if path.startswith("/api"):
                    h["Cache-Control"] = "no-store"
            await send(message)

        token = request_id_var.set(rid)
        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            request_id_var.reset(token)
