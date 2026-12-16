"""Security Lab policy: ownership verification, operator allowlist, rate limits, audit log.

Tiers (see docs/SECURITY.md):
* 0 PUBLIC_RECORDS: reads public DNS via a resolver; never contacts the target's servers.
* 1 PASSIVE: one normal HTTPS visit to read response headers and the TLS certificate.
* 2 ACTIVE: TCP connection attempts to a fixed list of common ports.

Rules enforced by ``authorize`` (every attempt is written to ``security_audit_log``):
* tier 2: verified ownership AND operator allowlist AND explicit confirmation, UI only.
* tier 1: verified ownership AND operator allowlist (configurable, on by default).
* tier 0: any public domain.
* all tiers: per-minute caps and per-target cooldowns.

Ownership proofs belong to the account that made them (``owner``): with per-user sign-in,
another user's verified domain does not unlock checks for you.

No tool here exploits, brute-forces, fuzzes or floods anything.
"""

from __future__ import annotations

import ipaddress
import secrets
import time
from collections import OrderedDict, defaultdict, deque
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import delete, func, select

from app.config import Settings
from app.db import LOCAL_USER_ID, Database, SecurityAuditLog, VerifiedDomain
from app.tools.base import ToolError, TransientToolError
from app.tools.netsafe import normalize_domain, resolve_public

PUBLIC_RECORDS, PASSIVE, ACTIVE = 0, 1, 2
TIER_PER_MINUTE = {PUBLIC_RECORDS: 30, PASSIVE: 10, ACTIVE: 3}
TIER_COOLDOWN_S = {PUBLIC_RECORDS: 0, PASSIVE: 30, ACTIVE: 300}
CHALLENGE_PREFIX = "_jarvis-challenge"
TOKEN_PREFIX = "jarvis-site-verification="  # noqa: S105 - DNS record prefix, not a secret
WELL_KNOWN_PATH = "/.well-known/jarvis-verification.txt"
MAX_DOMAINS = 50  # per owner


def client_net(ip: str | None) -> str | None:
    if not ip:
        return None
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    prefix = 24 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{ip}/{prefix}", strict=False))


def _covers(domain: str, entries: list[str]) -> bool:
    return any(domain == e or domain.endswith("." + e) for e in entries)


async def doh_query(http: httpx.AsyncClient, doh_url: str, name: str, rtype: str) -> list[str]:
    """DNS-over-HTTPS JSON query. Returns record data strings ([] for NXDOMAIN/no data)."""
    try:
        resp = await http.get(doh_url, params={"name": name, "type": rtype},
                              headers={"accept": "application/dns-json"})
    except (httpx.TimeoutException, httpx.NetworkError) as exc:
        raise TransientToolError("DNS resolver unreachable.") from exc
    if resp.status_code >= 500 or resp.status_code == 429:
        raise TransientToolError("DNS resolver unavailable.")
    if resp.status_code >= 400:
        raise ToolError("DNS resolver rejected the query.", code="upstream_error")
    data = resp.json()
    if data.get("Status") not in (0, 3):  # 0 NOERROR, 3 NXDOMAIN
        raise TransientToolError("DNS lookup failed.")
    want = {"TXT": 16, "MX": 15, "CAA": 257, "A": 1, "AAAA": 28}.get(rtype)
    out = []
    for ans in data.get("Answer") or []:
        if want is None or ans.get("type") == want:
            text = str(ans.get("data", ""))
            if rtype == "TXT":  # '"part1" "part2"' -> 'part1part2'
                text = "".join(p for p in text.split('"') if p.strip() and p != " ") \
                    if text.startswith('"') else text
            out.append(text)
    return out


class SecurityService:
    def __init__(self, settings: Settings, db: Database, http: httpx.AsyncClient) -> None:
        self.s = settings
        self.db = db
        self.http = http
        self.allowlist = [normalize_domain(d) for d in settings.security_allowed_domains]
        self._tier_hits: dict[int, deque[float]] = defaultdict(deque)
        self._last: OrderedDict[tuple[str, str], float] = OrderedDict()

    # ------------------------------------------------------------------ policy
    async def authorize(self, *, tool: str, target: str, tier: int, caller: str,
                        client_ip: str | None, confirmed: bool = False,
                        owner: str = LOCAL_USER_ID) -> str:
        """Normalise ``target`` and allow or refuse the check. Always audited."""
        try:
            domain = normalize_domain(target)
        except ToolError as exc:
            await self._audit(tool, target[:253], tier, "denied", exc.code, caller, client_ip,
                              owner)
            raise
        reason = await self._deny_reason(tool, domain, tier, caller, confirmed, owner)
        await self._audit(tool, domain, tier, "denied" if reason else "allowed",
                          reason[0] if reason else "", caller, client_ip, owner)
        if reason:
            raise ToolError(reason[1], code=reason[0])
        return domain

    async def _deny_reason(self, tool: str, domain: str, tier: int, caller: str,
                           confirmed: bool, owner: str) -> tuple[str, str] | None:
        if tier >= ACTIVE and caller != "ui":
            return ("ui_only", "Active checks can only be started from the Security tab.")
        if tier >= ACTIVE and not confirmed:
            return ("confirmation_required", "Confirm that you own this domain or have "
                    "written permission to test it.")
        needs_proof = tier >= ACTIVE or (tier == PASSIVE and
                                         self.s.security_passive_requires_verification)
        if needs_proof:
            if not await self.is_verified(domain, owner):
                return ("not_verified", f"{domain} is not ownership-verified. Verify it in the "
                        "Security tab (DNS TXT record or well-known file) first.")
            if not _covers(domain, self.allowlist):
                return ("not_allowlisted", f"{domain} is verified but not on the server "
                        "operator's allowlist (JARVIS_SECURITY_ALLOWED_DOMAINS).")
        now = time.monotonic()
        while self._last and now - next(iter(self._last.values())) >= max(
            TIER_COOLDOWN_S.values()
        ):
            self._last.popitem(last=False)
        hits = self._tier_hits[tier]
        while hits and now - hits[0] > 60:
            hits.popleft()
        if len(hits) >= TIER_PER_MINUTE[tier]:
            return ("rate_limited", "Too many security checks this minute. Try again shortly.")
        last = self._last.get((tool, domain))
        cooldown = TIER_COOLDOWN_S[tier]
        if cooldown and last is not None and now - last < cooldown:
            wait = int(cooldown - (now - last)) + 1
            return ("rate_limited", f"{domain} was checked recently. Try again in {wait}s.")
        hits.append(now)
        if cooldown:
            key = (tool, domain)
            self._last[key] = now
            self._last.move_to_end(key)
        return None

    async def _audit(self, tool: str, target: str, tier: int, outcome: str, reason: str,
                     caller: str, client_ip: str | None, owner: str) -> None:
        async with self.db.sessionmaker() as s:
            s.add(SecurityAuditLog(tool=tool, target=target, tier=tier, outcome=outcome,
                                   reason=reason, caller=caller, user_id=owner,
                                   client_net=client_net(client_ip)))
            await s.commit()

    async def recent_audit(self, limit: int = 50,
                           owner: str = LOCAL_USER_ID) -> list[dict[str, Any]]:
        async with self.db.sessionmaker() as s:
            rows = (await s.scalars(select(SecurityAuditLog)
                                    .where(SecurityAuditLog.user_id == owner)
                                    .order_by(SecurityAuditLog.id.desc()).limit(limit))).all()
        return [{"at": r.created_at.isoformat(), "tool": r.tool, "target": r.target,
                 "tier": r.tier, "outcome": r.outcome, "reason": r.reason, "caller": r.caller}
                for r in rows]

    # ------------------------------------------------------------ verification
    async def is_verified(self, domain: str, owner: str = LOCAL_USER_ID) -> bool:
        candidates = [".".join(domain.split(".")[i:]) for i in range(len(domain.split(".")) - 1)]
        cutoff = datetime.now(UTC) - timedelta(days=self.s.security_verification_ttl_days)
        async with self.db.sessionmaker() as s:
            rows = (await s.scalars(select(VerifiedDomain)
                                    .where(VerifiedDomain.user_id == owner,
                                           VerifiedDomain.domain.in_(candidates)))).all()
        return any(r.verified_at is not None and _aware(r.verified_at) >= cutoff for r in rows)

    async def start_verification(self, raw: str, owner: str = LOCAL_USER_ID) -> dict[str, Any]:
        domain = normalize_domain(raw)
        async with self.db.sessionmaker() as s:
            row = await s.get(VerifiedDomain, (owner, domain))
            if row is None:
                count = await s.scalar(select(func.count()).select_from(VerifiedDomain)
                                       .where(VerifiedDomain.user_id == owner))
                if (count or 0) >= MAX_DOMAINS:
                    raise ToolError(f"You can track up to {MAX_DOMAINS} domains.",
                                    code="limit_reached")
                row = VerifiedDomain(user_id=owner, domain=domain,
                                     token=secrets.token_urlsafe(24))
                s.add(row)
                await s.commit()
            return self._describe(row)

    async def verify(self, raw: str, method: str, owner: str = LOCAL_USER_ID) -> dict[str, Any]:
        domain = normalize_domain(raw)
        async with self.db.sessionmaker() as s:
            row = await s.get(VerifiedDomain, (owner, domain))
            if row is None:
                raise ToolError("Start verification for this domain first.", code="not_found")
            ok = await (self._check_dns(domain, row.token) if method == "dns"
                        else self._check_file(domain, row.token))
            if ok:
                row.verified_at = datetime.now(UTC)
                row.method = method
                await s.commit()
            return {**self._describe(row), "checked": method, "success": ok}

    async def list_domains(self, owner: str = LOCAL_USER_ID) -> list[dict[str, Any]]:
        async with self.db.sessionmaker() as s:
            rows = (await s.scalars(select(VerifiedDomain)
                                    .where(VerifiedDomain.user_id == owner)
                                    .order_by(VerifiedDomain.domain))).all()
        return [self._describe(r) for r in rows]

    async def remove(self, raw: str, owner: str = LOCAL_USER_ID) -> bool:
        domain = normalize_domain(raw)
        async with self.db.sessionmaker() as s:
            res = await s.execute(delete(VerifiedDomain).where(VerifiedDomain.user_id == owner,
                                                               VerifiedDomain.domain == domain))
            await s.commit()
        return bool(getattr(res, "rowcount", 0))

    def _describe(self, row: VerifiedDomain) -> dict[str, Any]:
        cutoff = datetime.now(UTC) - timedelta(days=self.s.security_verification_ttl_days)
        verified = row.verified_at is not None and _aware(row.verified_at) >= cutoff
        return {
            "domain": row.domain, "verified": verified, "method": row.method,
            "verified_at": row.verified_at.isoformat() if row.verified_at else None,
            "allowlisted": _covers(row.domain, self.allowlist),
            "dns_record": {"name": f"{CHALLENGE_PREFIX}.{row.domain}", "type": "TXT",
                           "value": f"{TOKEN_PREFIX}{row.token}"},
            "file": {"url": f"https://{row.domain}{WELL_KNOWN_PATH}", "content": row.token},
        }

    async def _check_dns(self, domain: str, token: str) -> bool:
        records = await doh_query(self.http, self.s.doh_url, f"{CHALLENGE_PREFIX}.{domain}", "TXT")
        return any(r.strip() == f"{TOKEN_PREFIX}{token}" for r in records)

    def require_http_checks(self) -> None:
        if not self.s.security_http_checks_enabled:
            raise ToolError("Direct HTTP checks are disabled on this deployment.",
                            code="unavailable")

    async def _check_file(self, domain: str, token: str) -> bool:
        self.require_http_checks()
        await resolve_public(domain)
        try:
            resp = await self.http.get(f"https://{domain}{WELL_KNOWN_PATH}",
                                       follow_redirects=False, timeout=8.0)
        except httpx.HTTPError:
            return False
        return resp.status_code == 200 and resp.text[:200].strip() == token


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite returns naive datetimes
