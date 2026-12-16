"""Security Lab: the policy gates must refuse what they should, and every attempt is audited."""

from __future__ import annotations

import base64
import json
import socket
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import select

from app.db import SecurityAuditLog, VerifiedDomain
from app.security_lab import SecurityService, client_net, doh_query
from app.tools import builtin
from app.tools.base import ToolError
from app.tools.builtin import security as sec_tools
from app.tools.builtin.security import analyze_email, analyze_website, inspect_jwt
from app.tools.netsafe import is_public_ip, normalize_domain, resolve_public

DOH = "https://cloudflare-dns.com/dns-query"


# --------------------------------------------------------------------------- netsafe
@pytest.mark.parametrize("raw,expected", [
    ("Example.COM", "example.com"), ("https://www.example.com/path?q=1", "www.example.com"),
    ("example.com.", "example.com"), ("shop.example.co.uk:443", "shop.example.co.uk"),
    ("bücher.de", "xn--bcher-kva.de"),
])
def test_normalize_domain(raw: str, expected: str) -> None:
    assert normalize_domain(raw) == expected


@pytest.mark.parametrize("raw", ["localhost", "10.0.0.1", "[::1]", "printer.local",
                                 "db.internal", "intranet", "-bad-.com", "a..b", "x.123",
                                 "user@example.com", "", "metadata.google.internal"])
def test_normalize_domain_rejects(raw: str) -> None:
    with pytest.raises(ToolError):
        normalize_domain(raw)


@pytest.mark.parametrize("ip,public", [("8.8.8.8", True), ("10.1.2.3", False),
                                       ("127.0.0.1", False), ("169.254.169.254", False),
                                       ("192.168.1.1", False), ("::1", False),
                                       ("::ffff:10.0.0.1", False), ("100.64.0.1", False),
                                       ("2606:4700::1111", True), ("224.0.0.1", False)])
def test_is_public_ip(ip: str, public: bool) -> None:
    assert is_public_ip(ip) is public


def _fake_dns(monkeypatch: pytest.MonkeyPatch, *addrs: str) -> None:
    async def fake(self: Any, host: str, port: Any, **kw: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 0)) for a in addrs]

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", fake)


async def test_resolve_public_refuses_any_private_address(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_dns(monkeypatch, "93.184.216.34", "10.0.0.5")  # one bad address is enough
    with pytest.raises(ToolError) as e:
        await resolve_public("sneaky.example.com")
    assert e.value.code == "forbidden_target"
    _fake_dns(monkeypatch, "93.184.216.34")
    assert await resolve_public("ok.example.com") == ["93.184.216.34"]


def test_client_net_minimises_ip() -> None:
    assert client_net("203.0.113.77") == "203.0.113.0/24"
    assert client_net("2001:db8:abcd:12::1") == "2001:db8:abcd::/48"
    assert client_net(None) is None and client_net("garbage") is None


@respx.mock
async def test_doh_txt_parsing() -> None:
    respx.get(DOH).respond(json={"Status": 0, "Answer": [
        {"type": 16, "data": '"v=spf1 include:_spf.google.com" " -all"'},
        {"type": 5, "data": "cname.example."}]})
    async with httpx.AsyncClient() as http:
        assert await doh_query(http, DOH, "example.com", "TXT") == [
            "v=spf1 include:_spf.google.com -all"]


# ----------------------------------------------------------------------------- email
def test_email_analysis_good_domain() -> None:
    out = analyze_email("good.com", ["v=spf1 include:mail.com -all"],
                        ["v=DMARC1; p=reject; rua=mailto:d@good.com"],
                        ["10 mx.good.com."], ['0 issue "letsencrypt.org"'], ["v=STSv1; id=1"])
    assert out.grade == "A" and all(f.severity == "pass" for f in out.findings)


def test_email_analysis_bad_domain() -> None:
    out = analyze_email("bad.com", ["v=spf1 +all"], [], ["10 mx.bad.com."], [], [])
    sev = {f.check: f.severity for f in out.findings}
    assert sev["SPF"] == "critical" and sev["DMARC"] == "high" and out.grade in ("D", "F")
    assert all(f.recommendation for f in out.findings if f.severity not in ("pass", "info"))


# --------------------------------------------------------------------------- website
def test_website_analysis() -> None:
    resp = httpx.Response(200, headers=[
        ("strict-transport-security", "max-age=63072000; includeSubDomains"),
        ("content-security-policy", "default-src 'self'; frame-ancestors 'none'"),
        ("x-content-type-options", "nosniff"), ("referrer-policy", "no-referrer"),
        ("server", "nginx/1.18.0"), ("set-cookie", "sid=1; Path=/")])
    out = analyze_website("site.com", resp, "https://site.com/", True, "TLSv1.3", 60)
    sev = {f.check: f.severity for f in out.findings}
    assert sev["HSTS"] == sev["CSP"] == sev["Clickjacking"] == "pass"
    assert sev["Version disclosure"] == "low" and sev["Cookie flags"] == "medium"
    expiring = analyze_website("site.com", resp, "", False, "TLSv1", 3)
    sev2 = {f.check: f.severity for f in expiring.findings}
    assert sev2["Certificate expiry"] == "high" and sev2["TLS version"] == "high"
    assert sev2["HTTP→HTTPS"] == "medium"


# ------------------------------------------------------------------------------- JWT
def _jwt(header: dict[str, Any], claims: dict[str, Any], sig: str = "sig") -> str:
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{enc(header)}.{enc(claims)}.{sig}"


def test_jwt_flags() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    bad = inspect_jwt(_jwt({"alg": "none", "jku": "https://evil"},
                           {"sub": "1", "password": "x"}, ""), now)
    sev = {f.check: f.severity for f in bad.findings}
    assert sev["Algorithm"] == "critical" and sev["Expiry"] == "high"
    assert sev["Sensitive claims"] == "high" and sev["Header jku"] == "medium"
    assert bad.signature_present is False
    ts = int(now.timestamp())
    long = inspect_jwt(_jwt({"alg": "RS256"}, {"iss": "a", "aud": "b", "iat": ts,
                                               "exp": ts + 7 * 86400}), now)
    assert {f.check for f in long.findings} == {"Algorithm", "Lifetime"}


@pytest.mark.parametrize("token", ["abc", "a.b", "!!!.@@@.x", _jwt({"alg": "x"}, {})[:-4] + "..."])
def test_jwt_malformed(token: str) -> None:
    with pytest.raises(ToolError):
        inspect_jwt(token)


# ------------------------------------------------------------------- policy + tools
@pytest.fixture
async def lab(make_settings, db) -> SecurityService:  # type: ignore[no-untyped-def]
    s = make_settings(security_allowed_domains=["owned.com"])
    async with httpx.AsyncClient() as http:
        yield SecurityService(s, db, http)


async def _verify(lab: SecurityService, domain: str, when: datetime | None = None) -> None:
    async with lab.db.sessionmaker() as s:
        s.add(VerifiedDomain(domain=domain, token="t", method="dns",
                             verified_at=when or datetime.now(UTC)))
        await s.commit()


async def _audit(lab: SecurityService) -> list[SecurityAuditLog]:
    async with lab.db.sessionmaker() as s:
        return list((await s.scalars(select(SecurityAuditLog).order_by(SecurityAuditLog.id)))
                    .all())


async def test_active_check_gates(lab: SecurityService) -> None:
    kw = {"tool": "port_exposure_check", "tier": 2, "client_ip": "198.51.100.9"}
    with pytest.raises(ToolError, match="Security tab") as e:
        await lab.authorize(target="owned.com", caller="agent", confirmed=True, **kw)
    assert e.value.code == "ui_only"
    with pytest.raises(ToolError) as e:
        await lab.authorize(target="owned.com", caller="ui", confirmed=False, **kw)
    assert e.value.code == "confirmation_required"
    with pytest.raises(ToolError) as e:
        await lab.authorize(target="owned.com", caller="ui", confirmed=True, **kw)
    assert e.value.code == "not_verified"
    await _verify(lab, "notlisted.com")
    with pytest.raises(ToolError) as e:
        await lab.authorize(target="notlisted.com", caller="ui", confirmed=True, **kw)
    assert e.value.code == "not_allowlisted"
    await _verify(lab, "owned.com")
    assert await lab.authorize(target="www.owned.com", caller="ui", confirmed=True, **kw) \
        == "www.owned.com"  # verified + allowlisted parent covers subdomains
    with pytest.raises(ToolError) as e:  # cooldown
        await lab.authorize(target="www.owned.com", caller="ui", confirmed=True, **kw)
    assert e.value.code == "rate_limited"
    rows = await _audit(lab)
    assert [r.outcome for r in rows] == ["denied"] * 4 + ["allowed", "denied"]
    assert rows[0].reason == "ui_only" and rows[0].client_net == "198.51.100.0/24"


async def test_verification_expires(lab: SecurityService) -> None:
    await _verify(lab, "owned.com", datetime.now(UTC) - timedelta(days=31))
    assert not await lab.is_verified("owned.com")


async def test_passive_tier_requires_verification_by_default(lab: SecurityService) -> None:
    with pytest.raises(ToolError) as e:
        await lab.authorize(tool="website_security_check", target="random.org", tier=1,
                            caller="agent", client_ip=None)
    assert e.value.code == "not_verified"
    # tier 0 (public DNS records) works for any public domain
    assert await lab.authorize(tool="email_security_check", target="random.org", tier=0,
                               caller="agent", client_ip=None) == "random.org"


async def test_internal_targets_refused_and_audited(lab: SecurityService) -> None:
    with pytest.raises(ToolError) as e:
        await lab.authorize(tool="email_security_check", target="localhost", tier=0,
                            caller="agent", client_ip=None)
    assert e.value.code == "forbidden_target"
    assert (await _audit(lab))[-1].outcome == "denied"


async def test_port_check_runs_only_connect_probes(lab: SecurityService,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    await _verify(lab, "owned.com")
    _fake_dns(monkeypatch, "93.184.216.34")
    probed: list[tuple[str, int]] = []

    async def fake_probe(ip: str, port: int) -> str:
        probed.append((ip, port))
        return "open" if port in (443, 6379) else "closed"

    monkeypatch.setattr(sec_tools, "tcp_probe", fake_probe)
    from app.tools.base import ToolContext

    ctx = ToolContext(http=lab.http, user_agent="t", security=lab, caller="ui")
    out = await sec_tools.PortExposureTool().run(
        sec_tools.PortCheckInput(domain="owned.com", confirm_authorized=True), ctx)
    assert {p for _, p in probed} == set(sec_tools.COMMON_PORTS)
    assert all(ip == "93.184.216.34" for ip, _ in probed)
    redis = next(f for f in out.findings if "Redis" in f.check)
    assert redis.severity == "high"


@respx.mock
async def test_email_tool_end_to_end(lab: SecurityService) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        name, rtype = request.url.params["name"], request.url.params["type"]
        data = {("owned.com", "TXT"): [(16, '"v=spf1 -all"')],
                ("_dmarc.owned.com", "TXT"): [(16, '"v=DMARC1; p=none"')]}.get((name, rtype), [])
        return httpx.Response(200, json={"Status": 0, "Answer": [
            {"type": t, "data": d} for t, d in data]})

    respx.get(DOH).mock(side_effect=answer)
    from app.tools.base import ToolContext

    ctx = ToolContext(http=lab.http, user_agent="t", security=lab, caller="agent")
    out = await sec_tools.EmailSecurityTool().run(
        sec_tools.DomainInput(domain="OWNED.com"), ctx)
    sev = {f.check: f.severity for f in out.findings}
    assert out.domain == "owned.com" and sev["DMARC"] == "medium" and sev["DMARC reports"] == "low"


# ---------------------------------------------------------------- verification + API
@respx.mock
async def test_domain_verification_flow_via_api(make_client) -> None:
    c, _svc = await make_client(security_allowed_domains=["owned.com"])
    created = (await c.post("/api/security/domains", json={"domain": "https://Owned.com/"})).json()
    assert created["domain"] == "owned.com" and created["verified"] is False
    record = created["dns_record"]
    assert record["name"] == "_jarvis-challenge.owned.com"

    respx.get(DOH).respond(json={"Status": 0, "Answer": [{"type": 16, "data": '"wrong"'}]})
    r = (await c.post("/api/security/domains/owned.com/verify", json={"method": "dns"})).json()
    assert r["success"] is False and r["verified"] is False

    respx.get(DOH).respond(json={"Status": 0, "Answer": [
        {"type": 16, "data": f'"{record["value"]}"'}]})
    r = (await c.post("/api/security/domains/owned.com/verify", json={"method": "dns"})).json()
    assert r["success"] is True and r["verified"] is True and r["allowlisted"] is True

    listing = (await c.get("/api/security/domains")).json()
    assert listing["allowlist"] == ["owned.com"] and listing["domains"][0]["verified"]
    assert (await c.delete("/api/security/domains/owned.com")).status_code == 204
    assert (await c.get("/api/security/domains")).json()["domains"] == []


async def test_api_rejects_bad_domains_and_reports_policy_status(make_client) -> None:
    c, _ = await make_client()
    r = await c.post("/api/security/domains", json={"domain": "169.254.169.254"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_arguments"
    r = await c.post("/api/tools/port_exposure_check/run",
                     json={"domain": "example.com", "confirm_authorized": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_verified"
    audit = (await c.get("/api/security/audit")).json()
    assert audit[0]["tool"] == "port_exposure_check" and audit[0]["outcome"] == "denied"


@respx.mock
async def test_password_range_filters_padding(make_client) -> None:
    respx.get("https://api.pwnedpasswords.com/range/21BD1").respond(
        text="0018A45C4D1DEF81644B54AB7F969B88D65:9\r\nFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF:0\r\n")
    c, _ = await make_client()
    r = await c.post("/api/tools/password_breach_range/run", json={"sha1_prefix": "21bd1"})
    assert r.status_code == 200
    assert r.json()["data"]["suffixes"] == {"0018A45C4D1DEF81644B54AB7F969B88D65": 9}
    sent = respx.calls[0].request
    assert sent.headers["add-padding"] == "true" and sent.url.path.endswith("/21BD1")


def test_no_offensive_tools_registered() -> None:
    """Guard against scope creep: only the reviewed defensive security tools exist."""
    security = {t.name for t in builtin.BUILTIN_TOOLS if t.category == "security"}
    assert security == {"email_security_check", "website_security_check", "port_exposure_check",
                        "jwt_inspect", "password_breach_range",
                        # reviewed 2026-11-28: offline or public-DNS-only, see docs/SECURITY.md
                        "phishing_analyzer", "lookalike_domains", "security_posture_assessment",
                        "cyber_risk_quantifier"}
    assert len(sec_tools.COMMON_PORTS) == 17


async def test_http_verification_is_off_by_default(make_client) -> None:
    c, _svc = await make_client()
    added = await c.post("/api/security/domains", json={"domain": "owned.com"})
    assert added.status_code == 200
    result = await c.post("/api/security/domains/owned.com/verify", json={"method": "file"})
    assert result.status_code == 503
    assert result.json()["detail"]["code"] == "unavailable"
