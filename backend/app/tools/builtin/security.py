"""Defensive Security Lab tools. All target checks go through ``SecurityService.authorize``.

| tool                    | tier | exposure | what it does                                        |
|-------------------------|------|----------|-----------------------------------------------------|
| email_security_check    | 0    | agent    | SPF / DMARC / MX / CAA / MTA-STS via public DNS     |
| website_security_check  | 1    | agent    | one HTTPS GET: security headers, cookies, TLS cert  |
| port_exposure_check     | 2    | ui       | TCP connect to 17 common ports, flags risky ones    |
| jwt_inspect             | -    | ui       | decodes a JWT locally and flags weak settings       |
| password_breach_range   | -    | ui       | k-anonymity lookup; password stays in the browser   |
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import ssl
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from pydantic import Field

from app.security_lab import ACTIVE, PASSIVE, PUBLIC_RECORDS, SecurityService, doh_query
from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput, TransientToolError
from app.tools.netsafe import normalize_domain, resolve_public

Severity = Literal["pass", "info", "low", "medium", "high", "critical"]
_WEIGHT = {"pass": 0, "info": 0, "low": 3, "medium": 8, "high": 18, "critical": 35}


class Finding(ToolOutput):
    check: str
    severity: Severity
    detail: str
    recommendation: str = ""


def _grade(findings: list[Finding]) -> tuple[int, str]:
    score = max(0, 100 - sum(_WEIGHT[f.severity] for f in findings))
    grade = "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 60 else \
        "D" if score >= 40 else "F"
    return score, grade


def _security(ctx: ToolContext) -> SecurityService:
    svc: SecurityService = ctx.need("security")
    return svc


# ------------------------------------------------------------------------ email (tier 0)
class DomainInput(ToolInput):
    domain: str = Field(min_length=3, max_length=253,
                        description="Domain name, e.g. example.com (no path).")


class EmailSecurityOutput(ToolOutput):
    domain: str
    score: int
    grade: str
    spf: str | None
    dmarc: str | None
    mx: list[str]
    findings: list[Finding]


class EmailSecurityTool(Tool[DomainInput, EmailSecurityOutput]):
    name = "email_security_check"
    description = ("Check a domain's email anti-spoofing setup (SPF, DMARC, MX, CAA, MTA-STS) "
                   "from public DNS records and explain how to fix gaps. Does not contact the "
                   "domain's servers.")
    input_model = DomainInput
    output_model = EmailSecurityOutput
    timeout_s = 20.0
    max_retries = 1
    category = "security"

    async def run(self, args: DomainInput, ctx: ToolContext) -> EmailSecurityOutput:
        sec = _security(ctx)
        domain = await sec.authorize(tool=self.name, target=args.domain, tier=PUBLIC_RECORDS,
                                     caller=ctx.caller, client_ip=ctx.client_ip,
                                     owner=ctx.user_id)
        url = sec.s.doh_url
        txt, dmarc_txt, mx, caa, sts = await asyncio.gather(
            doh_query(ctx.http, url, domain, "TXT"),
            doh_query(ctx.http, url, f"_dmarc.{domain}", "TXT"),
            doh_query(ctx.http, url, domain, "MX"),
            doh_query(ctx.http, url, domain, "CAA"),
            doh_query(ctx.http, url, f"_mta-sts.{domain}", "TXT"))
        return analyze_email(domain, txt, dmarc_txt, mx, caa, sts)


def analyze_email(domain: str, txt: list[str], dmarc_txt: list[str], mx: list[str],
                  caa: list[str], sts: list[str]) -> EmailSecurityOutput:
    f: list[Finding] = []
    spf_records = [t for t in txt if t.lower().startswith("v=spf1")]
    spf = spf_records[0] if spf_records else None
    if not spf:
        f.append(Finding(check="SPF", severity="high", detail="No SPF record.",
                         recommendation=f'Publish a TXT record on {domain} such as '
                         '"v=spf1 include:<your mail provider> -all".'))
    elif len(spf_records) > 1:
        f.append(Finding(check="SPF", severity="high", detail="Multiple SPF records (invalid).",
                         recommendation="Merge them into a single v=spf1 record."))
    elif "+all" in spf.lower():
        f.append(Finding(check="SPF", severity="critical",
                         detail="SPF ends in +all: anyone may send as this domain.",
                         recommendation="Replace +all with -all (or ~all while testing)."))
    elif "?all" in spf.lower() or not any(q in spf.lower() for q in ("-all", "~all")):
        f.append(Finding(check="SPF", severity="medium", detail="SPF is neutral (no -all/~all).",
                         recommendation="End the record with -all once all senders are listed."))
    else:
        f.append(Finding(check="SPF", severity="pass", detail=spf))
    dmarc_records = [t for t in dmarc_txt if t.lower().startswith("v=dmarc1")]
    dmarc = dmarc_records[0] if dmarc_records else None
    if not dmarc:
        f.append(Finding(check="DMARC", severity="high", detail="No DMARC record.",
                         recommendation=f'Add TXT _dmarc.{domain}: "v=DMARC1; p=none; '
                         'rua=mailto:dmarc@<domain>", review reports, then move to '
                         'p=quarantine or p=reject.'))
    else:
        tags = {k.strip().lower(): v.strip().lower() for k, _, v in
                (p.partition("=") for p in dmarc.split(";") if "=" in p)}
        policy = tags.get("p", "")
        if policy == "none":
            f.append(Finding(check="DMARC", severity="medium",
                             detail="DMARC policy is p=none (monitor only).",
                             recommendation="Move to p=quarantine, then p=reject."))
        elif policy in ("quarantine", "reject"):
            f.append(Finding(check="DMARC", severity="pass", detail=f"Policy p={policy}."))
        else:
            f.append(Finding(check="DMARC", severity="high", detail="DMARC has no valid p= tag.",
                             recommendation="Set p=none, quarantine or reject."))
        if "rua" not in tags:
            f.append(Finding(check="DMARC reports", severity="low",
                             detail="No rua= address for aggregate reports.",
                             recommendation="Add rua=mailto:... to see who sends as you."))
    mx_hosts = sorted({m.split()[-1].rstrip(".") for m in mx if m.split()})
    if not mx_hosts:
        f.append(Finding(check="MX", severity="info", detail="No MX records: the domain does "
                         "not receive email.", recommendation='If it never sends mail either, '
                         'publish "v=spf1 -all" and "v=DMARC1; p=reject".'))
    else:
        f.append(Finding(check="MX", severity="pass", detail=", ".join(mx_hosts[:5])))
    f.append(Finding(check="CAA", severity="pass", detail="CAA restricts certificate issuers.")
             if caa else
             Finding(check="CAA", severity="low", detail="No CAA record.",
                     recommendation='Add CAA, e.g. 0 issue "letsencrypt.org", so only your '
                     'chosen CAs can issue certificates.'))
    if mx_hosts:
        f.append(Finding(check="MTA-STS", severity="pass", detail="MTA-STS is published.")
                 if any(s.lower().startswith("v=stsv1") for s in sts) else
                 Finding(check="MTA-STS", severity="info", detail="No MTA-STS policy.",
                         recommendation="Consider MTA-STS to enforce TLS for inbound mail."))
    score, grade = _grade(f)
    return EmailSecurityOutput(domain=domain, score=score, grade=grade, spf=spf, dmarc=dmarc,
                               mx=mx_hosts, findings=f)


# ---------------------------------------------------------------------- website (tier 1)
class WebsiteSecurityOutput(ToolOutput):
    domain: str
    score: int
    grade: str
    final_url: str
    status_code: int | None
    https_redirect: bool | None
    tls_version: str | None
    certificate_days_left: int | None
    findings: list[Finding]


class WebsiteSecurityTool(Tool[DomainInput, WebsiteSecurityOutput]):
    name = "website_security_check"
    description = ("Passive website hygiene check of a VERIFIED domain: makes one normal HTTPS "
                   "request and grades security headers, cookie flags, HTTPS redirect and TLS "
                   "certificate expiry. Fails if the domain has not been ownership-verified.")
    input_model = DomainInput
    output_model = WebsiteSecurityOutput
    timeout_s = 30.0
    category = "security"

    async def run(self, args: DomainInput, ctx: ToolContext) -> WebsiteSecurityOutput:
        domain = await _security(ctx).authorize(
            tool=self.name, target=args.domain, tier=PASSIVE, caller=ctx.caller,
            client_ip=ctx.client_ip, owner=ctx.user_id)
        _security(ctx).require_http_checks()
        addrs = await resolve_public(domain)
        resp, final_url = await _safe_get(ctx.http, f"https://{domain}/", domain)
        https_redirect = await _http_redirects_to_https(ctx.http, domain)
        tls_version, days_left = await _tls_info(addrs[0], domain)
        return analyze_website(domain, resp, final_url, https_redirect, tls_version, days_left)


async def _safe_get(http: httpx.AsyncClient, url: str,
                    domain: str) -> tuple[httpx.Response | None, str]:
    """GET without auto-redirects; follows up to 3 hops that stay on the same site."""
    for _ in range(4):
        try:
            resp = await http.get(url, follow_redirects=False, timeout=10.0)
        except httpx.HTTPError:
            return None, url
        loc = resp.headers.get("location")
        if resp.status_code not in (301, 302, 303, 307, 308) or not loc:
            return resp, url
        nxt = httpx.URL(url).join(loc)
        host = normalize_domain(nxt.host)
        if nxt.scheme != "https" or not (host == domain or host.endswith("." + domain)
                                         or domain.endswith("." + host)):
            return resp, url  # leaving the site: analyse the redirect response itself
        await resolve_public(host)
        url = str(nxt)
    return resp, url


async def _http_redirects_to_https(http: httpx.AsyncClient, domain: str) -> bool | None:
    try:
        resp = await http.get(f"http://{domain}/", follow_redirects=False, timeout=8.0)
    except httpx.HTTPError:
        return None
    return resp.status_code in (301, 302, 307, 308) and \
        resp.headers.get("location", "").startswith("https://")


async def _tls_info(ip: str, domain: str) -> tuple[str | None, int | None]:
    """Connects to the already-validated IP (immune to DNS rebinding) with SNI=domain."""
    ctx = ssl.create_default_context()
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, 443, ssl=ctx, server_hostname=domain), timeout=8.0)
    except (OSError, TimeoutError, ssl.SSLError):
        return None, None
    try:
        cert = writer.get_extra_info("peercert") or {}
        obj = writer.get_extra_info("ssl_object")
        version = obj.version() if obj else None
        not_after = cert.get("notAfter")
        days = None
        if not_after:
            expires = datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), UTC)
            days = (expires - datetime.now(UTC)).days
        return version, days
    finally:
        writer.close()


def analyze_website(domain: str, resp: httpx.Response | None, final_url: str,
                    https_redirect: bool | None, tls_version: str | None,
                    days_left: int | None) -> WebsiteSecurityOutput:
    f: list[Finding] = []
    if resp is None:
        f.append(Finding(check="HTTPS", severity="critical",
                         detail="Could not load the site over HTTPS.",
                         recommendation="Serve the site over HTTPS with a valid certificate."))
        score, grade = _grade(f)
        return WebsiteSecurityOutput(domain=domain, score=score, grade=grade, final_url=final_url,
                                     status_code=None, https_redirect=https_redirect,
                                     tls_version=tls_version, certificate_days_left=days_left,
                                     findings=f)
    h = {k.lower(): v for k, v in resp.headers.items()}
    hsts = h.get("strict-transport-security", "")
    if not hsts:
        f.append(Finding(check="HSTS", severity="medium", detail="No Strict-Transport-Security.",
                         recommendation="Add 'Strict-Transport-Security: max-age=31536000; "
                         "includeSubDomains'."))
    else:
        try:
            age = int(next(p.split("=")[1] for p in hsts.split(";")
                           if p.strip().lower().startswith("max-age")))
        except (StopIteration, ValueError, IndexError):
            age = 0
        f.append(Finding(check="HSTS", severity="pass" if age >= 15552000 else "low",
                         detail=hsts, recommendation="" if age >= 15552000 else
                         "Use max-age of at least 6 months (15552000)."))
    csp = h.get("content-security-policy", "")
    if not csp:
        f.append(Finding(check="CSP", severity="medium", detail="No Content-Security-Policy.",
                         recommendation="Add a CSP; start with default-src 'self' and "
                         "relax only what the site needs."))
    elif "'unsafe-inline'" in csp and "script-src" in csp and \
            "'unsafe-inline'" in csp.split("script-src", 1)[1].split(";", 1)[0]:
        f.append(Finding(check="CSP", severity="low", detail="script-src allows 'unsafe-inline'.",
                         recommendation="Use nonces or hashes instead of 'unsafe-inline'."))
    else:
        f.append(Finding(check="CSP", severity="pass", detail="Content-Security-Policy set."))
    framing = "frame-ancestors" in csp or h.get("x-frame-options")
    f.append(Finding(check="Clickjacking", severity="pass", detail="Framing restricted.")
             if framing else
             Finding(check="Clickjacking", severity="low", detail="Pages can be framed.",
                     recommendation="Add CSP frame-ancestors 'self' (or X-Frame-Options)."))
    f.append(Finding(check="X-Content-Type-Options", severity="pass", detail="nosniff")
             if h.get("x-content-type-options", "").lower() == "nosniff" else
             Finding(check="X-Content-Type-Options", severity="low", detail="Missing nosniff.",
                     recommendation="Add 'X-Content-Type-Options: nosniff'."))
    f.append(Finding(check="Referrer-Policy", severity="pass", detail=h["referrer-policy"])
             if h.get("referrer-policy") else
             Finding(check="Referrer-Policy", severity="info", detail="No Referrer-Policy.",
                     recommendation="Add 'Referrer-Policy: strict-origin-when-cross-origin'."))
    for header in ("server", "x-powered-by"):
        val = h.get(header, "")
        if any(c.isdigit() for c in val):
            f.append(Finding(check="Version disclosure", severity="low",
                             detail=f"{header}: {val}",
                             recommendation=f"Remove version numbers from {header}."))
    for cookie in resp.headers.get_list("set-cookie"):
        name = cookie.split("=", 1)[0]
        low = cookie.lower()
        missing = [flag for flag in ("secure", "httponly", "samesite") if flag not in low]
        if missing:
            f.append(Finding(check="Cookie flags", severity="medium" if "secure" in missing
                             else "low", detail=f"{name} lacks {', '.join(missing)}",
                             recommendation="Set Secure; HttpOnly; SameSite=Lax on cookies."))
    if https_redirect is False:
        f.append(Finding(check="HTTP→HTTPS", severity="medium",
                         detail="http:// does not redirect to https://.",
                         recommendation="Redirect all HTTP traffic to HTTPS (301)."))
    elif https_redirect:
        f.append(Finding(check="HTTP→HTTPS", severity="pass", detail="Redirects to HTTPS."))
    if tls_version in ("TLSv1", "TLSv1.1"):
        f.append(Finding(check="TLS version", severity="high", detail=tls_version,
                         recommendation="Disable TLS 1.0/1.1; use TLS 1.2+."))
    elif tls_version:
        f.append(Finding(check="TLS version", severity="pass", detail=tls_version))
    if days_left is not None:
        sev: Severity = "critical" if days_left < 0 else "high" if days_left < 7 else \
            "medium" if days_left < 21 else "pass"
        f.append(Finding(check="Certificate expiry", severity=sev,
                         detail=f"{days_left} days left",
                         recommendation="" if sev == "pass" else
                         "Renew now and automate renewal (e.g. ACME/Let's Encrypt)."))
    score, grade = _grade(f)
    return WebsiteSecurityOutput(domain=domain, score=score, grade=grade, final_url=final_url,
                                 status_code=resp.status_code, https_redirect=https_redirect,
                                 tls_version=tls_version, certificate_days_left=days_left,
                                 findings=f)


# ------------------------------------------------------------------ ports (tier 2, UI)
COMMON_PORTS: dict[int, str] = {
    21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP", 80: "HTTP", 443: "HTTPS", 445: "SMB",
    1433: "MS SQL", 3306: "MySQL", 3389: "RDP", 5432: "PostgreSQL", 5900: "VNC",
    6379: "Redis", 8080: "HTTP alt", 9200: "Elasticsearch", 11211: "Memcached",
    27017: "MongoDB",
}
SHOULD_BE_PRIVATE = {21, 23, 445, 1433, 3306, 3389, 5432, 5900, 6379, 9200, 11211, 27017}


class PortCheckInput(ToolInput):
    domain: str = Field(min_length=3, max_length=253,
                        description="A verified, allowlisted domain you own.")
    confirm_authorized: bool = Field(description="Must be true: you own this domain or have "
                                     "written permission to test it.")


class PortStatus(ToolOutput):
    port: int
    service: str
    state: Literal["open", "closed", "filtered"]


class PortCheckOutput(ToolOutput):
    domain: str
    ip: str
    ports: list[PortStatus]
    findings: list[Finding]


class PortExposureTool(Tool[PortCheckInput, PortCheckOutput]):
    name = "port_exposure_check"
    description = ("Check which of 17 common service ports are reachable from the internet on "
                   "a verified domain you own, and flag services that should not be public.")
    input_model = PortCheckInput
    output_model = PortCheckOutput
    timeout_s = 30.0
    category = "security"
    exposure = "ui"

    async def run(self, args: PortCheckInput, ctx: ToolContext) -> PortCheckOutput:
        domain = await _security(ctx).authorize(
            tool=self.name, target=args.domain, tier=ACTIVE, caller=ctx.caller,
            client_ip=ctx.client_ip, owner=ctx.user_id,
            confirmed=args.confirm_authorized)
        ip = (await resolve_public(domain))[0]
        sem = asyncio.Semaphore(6)

        async def probe(port: int) -> PortStatus:
            async with sem:
                state = await tcp_probe(ip, port)
            return PortStatus(port=port, service=COMMON_PORTS[port], state=state)

        ports = list(await asyncio.gather(*(probe(p) for p in COMMON_PORTS)))
        findings = [
            Finding(check=f"{p.service} ({p.port})", severity="high",
                    detail="Reachable from the internet.",
                    recommendation="Restrict with a firewall/security group or VPN; databases "
                    "and remote-desktop services should never be internet-facing.")
            if p.port in SHOULD_BE_PRIVATE else
            Finding(check=f"{p.service} ({p.port})", severity="info" if p.port != 22 else "low",
                    detail="Reachable from the internet.",
                    recommendation="" if p.port != 22 else
                    "Allow key-based auth only and consider an IP allowlist.")
            for p in ports if p.state == "open"
        ]
        return PortCheckOutput(domain=domain, ip=ip, ports=ports, findings=findings)


PROBE_TIMEOUT_S = 1.5


async def tcp_probe(ip: str, port: int) -> Literal["open", "closed", "filtered"]:
    """A single TCP connect, immediately closed. No payload is sent."""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip, port),
                                           timeout=PROBE_TIMEOUT_S)
    except TimeoutError:
        return "filtered"
    except OSError:
        return "closed"
    writer.close()
    return "open"


# ------------------------------------------------------------------------- JWT (UI)
class JwtInput(ToolInput):
    token: str = Field(min_length=10, max_length=8192, description="A JSON Web Token.")


class JwtOutput(ToolOutput):
    header: dict[str, Any]
    claims: dict[str, Any]
    expires_at: str | None
    issued_at: str | None
    signature_present: bool
    findings: list[Finding]
    note: str = ("Decoded locally without verifying the signature. Never trust these claims "
                 "unless your server verifies the signature.")


def _b64json(part: str) -> dict[str, Any]:
    try:
        raw = base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
        data = json.loads(raw)
    except (binascii.Error, ValueError) as exc:
        raise ToolError("Not a valid JWT (segments must be base64url JSON).",
                        code="invalid_arguments") from exc
    if not isinstance(data, dict):
        raise ToolError("Not a valid JWT.", code="invalid_arguments")
    return data


class JwtInspectTool(Tool[JwtInput, JwtOutput]):
    name = "jwt_inspect"
    description = "Decode a JWT and flag insecure algorithms, lifetimes and sensitive claims."
    input_model = JwtInput
    output_model = JwtOutput
    timeout_s = 2.0
    category = "security"
    exposure = "ui"  # tokens are credentials: never send them to the language model

    async def run(self, args: JwtInput, ctx: ToolContext) -> JwtOutput:
        return inspect_jwt(args.token)


SENSITIVE_CLAIMS = ("password", "passwd", "secret", "ssn", "card", "cvv", "pin", "api_key",
                    "apikey", "private")


def inspect_jwt(token: str, now: datetime | None = None) -> JwtOutput:
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise ToolError("A JWT has three dot-separated parts.", code="invalid_arguments")
    header, claims = _b64json(parts[0]), _b64json(parts[1])
    now = now or datetime.now(UTC)
    f: list[Finding] = []
    alg = str(header.get("alg", ""))
    if alg.lower() == "none":
        f.append(Finding(check="Algorithm", severity="critical", detail="alg=none (unsigned).",
                         recommendation="Reject unsigned tokens; pin the expected algorithm."))
    elif alg.upper().startswith("HS"):
        f.append(Finding(check="Algorithm", severity="info", detail=f"{alg} (shared secret).",
                         recommendation="Use a random secret of at least 32 bytes; prefer "
                         "RS256/ES256 when other services verify tokens."))
    elif alg:
        f.append(Finding(check="Algorithm", severity="pass", detail=alg))
    for risky in ("jku", "x5u"):
        if risky in header:
            f.append(Finding(check=f"Header {risky}", severity="medium",
                             detail=f"Token names its own key URL ({risky}).",
                             recommendation="Ignore key URLs from tokens; use a pinned JWKS."))
    kid = str(header.get("kid", ""))
    if any(c in kid for c in ("/", "\\", "..", "'", ";")):
        f.append(Finding(check="Header kid", severity="medium", detail=f"Suspicious kid: {kid}",
                         recommendation="Treat kid as an opaque lookup key; never a path/SQL."))

    def ts(key: str) -> datetime | None:
        v = claims.get(key)
        return datetime.fromtimestamp(v, UTC) if isinstance(v, int | float) else None

    exp, iat, nbf = ts("exp"), ts("iat"), ts("nbf")
    if exp is None:
        f.append(Finding(check="Expiry", severity="high", detail="No exp claim: never expires.",
                         recommendation="Always set exp (minutes to hours for access tokens)."))
    else:
        if exp < now:
            f.append(Finding(check="Expiry", severity="info", detail="Token has expired."))
        start = iat or nbf
        if start and (exp - start).total_seconds() > 86400:
            hours = int((exp - start).total_seconds() // 3600)
            f.append(Finding(check="Lifetime", severity="medium",
                             detail=f"Valid for {hours} hours.",
                             recommendation="Keep access tokens short-lived; use refresh tokens."))
    if iat and iat > now:
        f.append(Finding(check="Issued at", severity="low", detail="iat is in the future."))
    leaked = [k for k in claims if any(s in k.lower() for s in SENSITIVE_CLAIMS)]
    if leaked:
        f.append(Finding(check="Sensitive claims", severity="high",
                         detail=f"Payload contains: {', '.join(leaked)}",
                         recommendation="JWT payloads are only encoded, not encrypted. "
                         "Remove secrets/personal data."))
    for want in ("iss", "aud"):
        if want not in claims:
            f.append(Finding(check=f"Claim {want}", severity="low", detail=f"No {want} claim.",
                             recommendation=f"Set and validate {want}."))
    return JwtOutput(header=header, claims=claims,
                     expires_at=exp.isoformat() if exp else None,
                     issued_at=iat.isoformat() if iat else None,
                     signature_present=bool(parts[2]), findings=f)


# ------------------------------------------------------------- password breach (UI)
class BreachRangeInput(ToolInput):
    sha1_prefix: str = Field(pattern=r"^[A-Fa-f0-9]{5}$",
                             description="First 5 hex characters of the password's SHA-1.")


class BreachRangeOutput(ToolOutput):
    prefix: str
    suffixes: dict[str, int]
    source: str = "Have I Been Pwned (k-anonymity range API)"


class PasswordBreachRangeTool(Tool[BreachRangeInput, BreachRangeOutput]):
    name = "password_breach_range"
    description = ("k-anonymity breach lookup: returns leaked-hash suffixes for a 5-character "
                   "SHA-1 prefix. The browser hashes the password and matches locally.")
    input_model = BreachRangeInput
    output_model = BreachRangeOutput
    timeout_s = 10.0
    max_retries = 1
    category = "security"
    exposure = "ui"

    async def run(self, args: BreachRangeInput, ctx: ToolContext) -> BreachRangeOutput:
        prefix = args.sha1_prefix.upper()
        try:
            resp = await ctx.http.get(f"https://api.pwnedpasswords.com/range/{prefix}",
                                      headers={"Add-Padding": "true",
                                               "User-Agent": ctx.user_agent})
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise TransientToolError("Breach database unreachable.") from exc
        if resp.status_code >= 400:
            raise TransientToolError("Breach database unavailable.")
        out: dict[str, int] = {}
        for line in resp.text.splitlines():
            suffix, _, count = line.strip().partition(":")
            if suffix and count.isdigit() and int(count) > 0:  # padding rows have count 0
                out[suffix.upper()] = int(count)
        return BreachRangeOutput(prefix=prefix, suffixes=out)
