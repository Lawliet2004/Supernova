from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from pydantic import ValidationError

from app.security_lab import SecurityService
from app.tools.base import ToolContext, ToolError
from app.tools.builtin.cyber import (
    CyberRiskInput,
    LookalikeDomainsTool,
    LookalikeInput,
    PhishingInput,
    PostureInput,
    analyze_phishing,
    assess_posture,
    generate_variants,
    quantify_cyber_risk,
)

DOH = "https://cloudflare-dns.com/dns-query"

BEC_EMAIL = """From: "accounts@acme.com" <billing@acme-payments.co>
Reply-To: ceo.office@gmail.com
To: finance@acme.com
Subject: URGENT: updated banking details for overdue invoice
Authentication-Results: mx.acme.com; spf=fail smtp.mailfrom=acme-payments.co; dkim=none; dmarc=fail
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="b1"

--b1
Content-Type: text/html; charset=utf-8

<p>Please process the wire transfer today to our new bank account. Keep this confidential.</p>
<a href="http://185.22.1.9/login">https://acme.com/portal</a> <a href="https://bit.ly/x1">Invoice</a>
--b1
Content-Type: application/octet-stream
Content-Disposition: attachment; filename="invoice.pdf.exe"

AAAA
--b1--
"""


# ------------------------------------------------------------------------------ phishing
def test_phishing_bec_email_is_flagged() -> None:
    out = analyze_phishing(PhishingInput(raw_email=BEC_EMAIL, protected_domains=["acme.com"]))
    assert out.verdict == "likely phishing" and out.risk_score == 100
    assert out.from_address == "billing@acme-payments.co"
    assert out.reply_to == "ceo.office@gmail.com" and out.attachments == ["invoice.pdf.exe"]
    checks = {f.check: f.severity for f in out.findings}
    assert checks["SPF"] == "high" and checks["DMARC"] == "high"
    assert checks["Look-alike sender"] == "critical" and checks["Attachment"] == "critical"
    assert checks["Display name"] == "high" and checks["Payment-change request"] == "high"
    ip_link = next(link for link in out.links if link.domain == "185.22.1.9")
    assert "raw IP address" in ip_link.flags
    assert any("text shows acme.com" in fl for fl in ip_link.flags)
    assert len(out.links) == 2  # the visible URL text is not double counted


def test_phishing_benign_body_only() -> None:
    out = analyze_phishing(PhishingInput(raw_email="Hi team, lunch is at 1pm on Friday. "
                                                   "Menu: https://acme.com/menu"))
    assert out.verdict == "no strong indicators" and out.risk_score == 0
    assert out.links[0].domain == "acme.com" and out.links[0].flags == []


def test_phishing_authenticated_sender_passes() -> None:
    raw = ("From: Jane <jane@acme.com>\nSubject: Notes\nAuthentication-Results: x; spf=pass; "
           "dkim=pass; dmarc=pass\n\nNotes from today attached.")
    out = analyze_phishing(PhishingInput(raw_email=raw, protected_domains=["acme.com"]))
    assert out.verdict == "no strong indicators"
    assert {f.check for f in out.findings if f.severity == "pass"} == {"SPF", "DKIM", "DMARC"}


@pytest.mark.parametrize("sender", ["acrne.com", "acme.co", "acme-billing.com", "4cme.com"])
def test_phishing_lookalike_senders(sender: str) -> None:
    raw = f"From: Bob <bob@{sender}>\nSubject: hi\n\nhello"
    out = analyze_phishing(PhishingInput(raw_email=raw, protected_domains=["acme.com"]))
    assert any(f.check == "Look-alike sender" for f in out.findings)


def test_phishing_own_subdomain_is_not_lookalike() -> None:
    raw = "From: IT <it@mail.acme.com>\nSubject: hi\n\nhello"
    out = analyze_phishing(PhishingInput(raw_email=raw, protected_domains=["acme.com"]))
    assert not any(f.check == "Look-alike sender" for f in out.findings)


# ---------------------------------------------------------------------------- look-alikes
def test_variants_are_unique_and_exclude_the_original() -> None:
    v = dict(generate_variants("www.acme.com"))
    assert "acme.com" not in v and len(v) == len(generate_variants("acme.com"))
    assert v["acrne.com"] == "homoglyph" and v["acme.net"] == "other TLD"
    assert v["acem.com"] == "swapped letters" and v["acme-login.com"] == "added word"


@pytest.fixture
async def lab(make_settings, db) -> AsyncIterator[SecurityService]:  # type: ignore[no-untyped-def]
    async with httpx.AsyncClient() as http:
        yield SecurityService(make_settings(), db, http)


@respx.mock
async def test_lookalike_reports_only_registered(lab: SecurityService) -> None:
    def dns(request: httpx.Request) -> httpx.Response:
        name, rtype = request.url.params["name"], request.url.params["type"]
        registered = {"acme.net": {"NS": [{"type": 2, "data": "ns1.x."}],
                                   "MX": [{"type": 15, "data": "10 mx.acme.net."}],
                                   "A": [{"type": 1, "data": "203.0.113.5"}]},
                      "acrne.com": {"NS": [{"type": 2, "data": "ns1.y."}],
                                    "A": [{"type": 1, "data": "203.0.113.6"}]}}
        ans = registered.get(name, {}).get(rtype)
        return httpx.Response(200, json={"Status": 0 if name in registered else 3,
                                         **({"Answer": ans} if ans else {})})

    respx.get(DOH).mock(side_effect=dns)
    ctx = ToolContext(http=lab.http, user_agent="t", security=lab, caller="agent")
    out = await LookalikeDomainsTool().run(LookalikeInput(domain="acme.com", max_checks=60), ctx)
    assert {(x.domain, x.risk, x.has_mail_server) for x in out.registered} == {
        ("acme.net", "high", True), ("acrne.com", "medium", False)}
    assert out.variants_checked == 46
    assert out.findings[0].check == "Look-alikes with email"


@respx.mock
async def test_lookalike_dns_outage_is_an_error(lab: SecurityService) -> None:
    respx.get(DOH).respond(503)
    ctx = ToolContext(http=lab.http, user_agent="t", security=lab)
    with pytest.raises(ToolError):
        await LookalikeDomainsTool().run(LookalikeInput(domain="acme.com", max_checks=10), ctx)


async def test_lookalike_refuses_internal_targets(lab: SecurityService) -> None:
    ctx = ToolContext(http=lab.http, user_agent="t", security=lab)
    with pytest.raises(ToolError):
        await LookalikeDomainsTool().run(LookalikeInput(domain="intranet.local"), ctx)


# ------------------------------------------------------------------------------- posture
def test_posture_full_marks() -> None:
    answers = dict.fromkeys(["mfa", "backups", "patching", "endpoint_protection",
                             "security_training", "incident_response_plan", "password_manager",
                             "least_privilege", "email_protection", "logging_monitoring",
                             "asset_inventory", "vendor_risk", "encryption"], "yes")
    out = assess_posture(PostureInput(employee_count=10, **answers))
    assert out.score == 100 and out.maturity_level == 5 and out.gaps == []
    assert out.risk_tier == "low" and out.unknown_count == 0


def test_posture_gaps_are_prioritised() -> None:
    out = assess_posture(PostureInput(employee_count=40, mfa="partial", backups="no",
                                      patching="yes", handles_card_payments=True))
    assert out.gaps[0].control == "Backups" and out.gaps[0].priority == "critical"
    assert out.risk_tier == "high" and out.maturity_label == "Initial"
    assert out.quick_wins[0].startswith("Enforce MFA")
    assert any("PCI" in n for n in out.compliance_notes) and out.unknown_count == 10


# --------------------------------------------------------------------------- risk / ROSI
def test_cyber_risk_ale_and_rosi() -> None:
    out = quantify_cyber_risk(CyberRiskInput(
        annual_incident_probability_pct=20, records_at_risk=10_000, cost_per_record=150,
        downtime_hours=48, downtime_cost_per_hour=2000, response_costs=50_000,
        controls=[{"name": "EDR", "annual_cost": 15_000, "risk_reduction_pct": 40},
                  {"name": "SIEM", "annual_cost": 120_000, "risk_reduction_pct": 30}]))
    assert out.single_loss_expectancy == 1_646_000 and out.annualized_loss_expectancy == 329_200
    assert [c.name for c in out.controls] == ["EDR", "SIEM"]
    assert out.controls[0].rosi_pct == pytest.approx(777.9) and not out.controls[1].worth_it
    assert out.residual_ale_with_all_controls == pytest.approx(329_200 * 0.6 * 0.7)
    assert "EDR" in out.summary


def test_cyber_risk_needs_an_impact() -> None:
    with pytest.raises(ValidationError):
        CyberRiskInput(annual_incident_probability_pct=10)
