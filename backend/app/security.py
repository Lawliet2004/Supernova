"""Request admission, rate limiting and security headers. Authentication lives in ``app.auth``."""

from __future__ import annotations

import time
import uuid
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable

from fastapi import HTTPException, Request, status
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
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

    WINDOW_SECONDS = 60.0
    MAX_KEYS = 10_000

    def __init__(self, per_minute: int, *, max_keys: int = MAX_KEYS) -> None:
        if max_keys < 1:
            raise ValueError("max_keys must be positive")
        self.per_minute = per_minute
        self.max_keys = max_keys
        # Oldest last accepted hit first. Rejected requests do not extend a bucket's life.
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def check(self, key: str) -> float | None:
        """Returns seconds to wait if limited, else None (and records the hit)."""
        if self.per_minute <= 0:
            return None
        now = time.monotonic()
        cutoff = now - self.WINDOW_SECONDS
        while self._hits:
            oldest = next(iter(self._hits.values()))
            if oldest[-1] > cutoff:
                break
            self._hits.popitem(last=False)

        hits = self._hits.get(key)
        if hits is None:
            if len(self._hits) >= self.max_keys:
                # Fail closed for new keys rather than evicting an active rate limit.
                oldest = next(iter(self._hits.values()))
                return oldest[-1] - cutoff
            hits = self._hits[key] = deque()
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= self.per_minute:
            return hits[0] - cutoff
        hits.append(now)
        self._hits.move_to_end(key)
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


class RequestAdmissionMiddleware:
    """Limit inbound API bodies, including streamed/chunked and multipart requests."""

    JSON_LIMIT = 2_000_000
    MULTIPART_ALLOWANCE = 64 * 1024
    PHONE_PATH = "/phone/vapi/chat/completions"
    PHONE_REQUESTS_PER_SOURCE = 120
    PHONE_REQUESTS_TOTAL = 600

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        # Separate from the per-account phone quota. Providers may share egress IPs.
        self.phone_source_limiter = RateLimiter(self.PHONE_REQUESTS_PER_SOURCE)
        self.phone_total_limiter = RateLimiter(self.PHONE_REQUESTS_TOTAL, max_keys=1)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # This service mounts its routers at the root, or under ASGI root_path on a proxy.
        path: str = scope["path"]
        root: str = scope.get("root_path", "")
        if root and (path == root or path.startswith(f"{root}/")):
            path = path[len(root):]
        path = path.rstrip("/")
        phone = path == self.PHONE_PATH and scope["method"] == "POST"
        if not phone and not (path == "/api" or path.startswith("/api/")):
            await self.app(scope, receive, send)
            return

        async def reject(code: int, detail: dict[str, str],
                         extra: dict[str, str] | None = None) -> None:
            response = JSONResponse(
                {"detail": detail}, status_code=code,
                headers={"Cache-Control": "no-store", **(extra or {})},
            )
            await response(scope, receive, send)

        if phone:
            source = client_ip(Request(scope), self.settings.trust_proxy_headers)
            wait = self.phone_source_limiter.check(source)
            if wait is None:
                wait = self.phone_total_limiter.check("phone")
            if wait is not None:
                await reject(429, {"code": "rate_limited", "message": "Too many requests."},
                             {"Retry-After": str(int(wait) + 1)})
                return

        limit = self.JSON_LIMIT
        if path == "/api/voice/transcribe":
            limit = self.settings.max_audio_bytes + self.MULTIPART_ALLOWANCE
        detail = {"code": "too_large", "message": "Request body is too large."}
        lengths = Headers(scope=scope).getlist("content-length")
        if lengths:
            length = lengths[0]
            if (len(lengths) != 1 or len(length) > 32
                    or not (length.isascii() and length.isdecimal())):
                await reject(400, {"code": "invalid_request", "message": "Invalid length."})
                return
            if int(length) > limit:
                await reject(413, detail)
                return
        seen = 0

        async def limited_receive() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    # FastAPI's exception handler preserves 413 through body parsing.
                    raise HTTPException(413, detail)
            return message

        await self.app(scope, limited_receive, send)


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
