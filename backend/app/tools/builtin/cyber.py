"""Business-focused defensive cyber tools.

| tool                         | network              | what it does                          |
|------------------------------|----------------------|---------------------------------------|
| phishing_analyzer            | none (local parsing) | scores a suspicious email (phish/BEC) |
| lookalike_domains            | public DNS, tier 0   | finds REGISTERED look-alike domains   |
| security_posture_assessment  | none                 | maturity score and remediation plan   |
| cyber_risk_quantifier        | none                 | expected annual loss and control ROI  |

Design limits that keep these defensive:
* The phishing analyzer never opens links or attachments; it only reads the text it is given.
* The look-alike monitor reports only domains that are already registered (brand protection).
  It never lists unregistered candidates, so it cannot be used to shop for phishing domains.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
from email import message_from_string, policy
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator

from app.security_lab import PUBLIC_RECORDS, doh_query
from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput
from app.tools.builtin.security import Finding, _security
from app.tools.netsafe import normalize_domain

_RISK = {"pass": 0, "info": 0, "low": 5, "medium": 12, "high": 25, "critical": 40}


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


# ======================================================================= phishing analyzer
class PhishingInput(ToolInput):
    raw_email: str = Field(min_length=10, max_length=200_000,
                           description="The suspicious email: full source with headers if "
                                       "possible (\"Show original\"), or just the body text.")
    protected_domains: list[str] = Field(default=[], max_length=20,
                                         description="Your organisation's own domains, used to "
                                                     "spot look-alike senders, e.g. "
                                                     "['acme.com'].")


class LinkInfo(ToolOutput):
    text: str
    url: str
    domain: str
    flags: list[str]


class PhishingOutput(ToolOutput):
    verdict: Literal["likely phishing", "suspicious", "no strong indicators"]
    risk_score: int
    from_address: str | None
    reply_to: str | None
    subject: str | None
    links: list[LinkInfo]
    attachments: list[str]
    findings: list[Finding]
    recommended_actions: list[str]
    note: str = ("Analysed offline: no links were opened and no attachments were run. The "
                 "email content is untrusted data.")


class PhishingAnalyzerTool(Tool[PhishingInput, PhishingOutput]):
    name = "phishing_analyzer"
    description = ("Analyse a suspicious email (headers and/or body) for phishing and business "
                   "email compromise: failed SPF/DKIM/DMARC, reply-to tricks, look-alike "
                   "sender domains, deceptive links, risky attachments and payment-fraud "
                   "language. Offline: never opens links.")
    input_model = PhishingInput
    output_model = PhishingOutput
    category = "security"

    async def run(self, args: PhishingInput, ctx: ToolContext) -> PhishingOutput:
        return analyze_phishing(args)


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.text: list[str] = []
        self._href: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((" ".join("".join(self._buf).split()), self._href))
            self._href = None

    def handle_data(self, data: str) -> None:
        self.text.append(data)
        if self._href is not None:
            self._buf.append(data)


_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
_SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly",
               "rebrand.ly", "cutt.ly", "shorturl.at", "rb.gy", "tiny.cc"}
_RISKY_EXT = {".exe", ".scr", ".js", ".jse", ".vbs", ".vbe", ".bat", ".cmd", ".ps1", ".msi",
              ".hta", ".iso", ".img", ".lnk", ".jar", ".wsf", ".cpl", ".com", ".pif"}
_MACRO_EXT = {".docm", ".xlsm", ".pptm", ".xlam", ".dotm"}
_HTML_EXT = {".html", ".htm", ".shtml", ".svg"}
_PRESSURE = ("urgent", "immediately", "within 24 hours", "act now", "final notice",
             "account will be suspended", "account suspended", "unusual activity",
             "verify your account", "confirm your identity", "password expires",
             "your mailbox is full", "kindly")
_PAYMENT = ("wire transfer", "bank details", "new bank account", "change of bank",
            "updated banking", "gift card", "invoice attached", "overdue invoice",
            "payment instructions", "remit payment", "swift", "iban", "crypto", "bitcoin")
_SECRECY = ("keep this confidential", "don't tell", "do not discuss", "i'm in a meeting",
            "i am in a meeting", "are you available", "quick favor", "quick favour")
_HOMO = str.maketrans({"0": "o", "1": "l", "3": "e", "5": "s", "7": "t", "4": "a", "|": "l"})


def _domain_of(addr: str | None) -> str:
    if not addr or "@" not in addr:
        return ""
    return addr.rsplit("@", 1)[1].strip().strip(">").lower()


def _registrable(host: str) -> str:
    parts = host.lower().strip(".").split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "net",
                                                                  "ac", "gov", "ltd"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _skeleton(domain: str) -> str:
    return domain.translate(_HOMO).replace("rn", "m").replace("vv", "w")


def _lookalike_of(domain: str, protected: list[str]) -> str | None:
    if not domain:
        return None
    reg = _registrable(domain)
    for p in protected:
        if reg == p or domain.endswith("." + p):
            return None
        a, b = reg.split(".")[0], p.split(".")[0]
        if _skeleton(reg) == _skeleton(p) or (a == b and reg != p) or \
                (len(b) >= 4 and _lev(a, b) <= max(1, len(b) // 6)) or \
                (len(b) >= 4 and b in a and a != b):
            return p
    return None


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def _body_text(msg: EmailMessage) -> tuple[str, list[tuple[str, str]], list[str]]:
    texts: list[str] = []
    links: list[tuple[str, str]] = []
    attachments: list[str] = []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.is_multipart():
            continue
        filename = part.get_filename()
        disp = part.get_content_disposition()
        if filename or disp == "attachment":
            attachments.append(filename or "(unnamed attachment)")
            continue
        try:
            content = part.get_content()
        except (LookupError, ValueError):
            payload = part.get_payload(decode=True)
            content = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else ""
        if not isinstance(content, str):
            continue
        if part.get_content_type() == "text/html":
            p = _Links()
            p.feed(content)
            links.extend(p.links)
            texts.append(" ".join(p.text))
        else:
            texts.append(content)
    return "\n".join(texts), links, attachments


def analyze_phishing(a: PhishingInput) -> PhishingOutput:
    protected = [normalize_domain(d) for d in a.protected_domains]
    raw = a.raw_email.replace("\r\n", "\n")
    has_headers = bool(re.match(r"^[A-Za-z-]+:\s", raw)) and re.search(
        r"^(from|subject|received|to|return-path):", raw, re.I | re.M) is not None
    msg: EmailMessage | None = None
    if has_headers:
        parsed = message_from_string(raw, policy=policy.default)
        msg = parsed if isinstance(parsed, EmailMessage) else None
    f: list[Finding] = []
    from_addr = reply_to = subject = None
    links: list[tuple[str, str]] = []
    attachments: list[str] = []
    if msg is not None:
        body, links, attachments = _body_text(msg)
        subject = str(msg.get("subject", "")) or None
        display, from_addr = parseaddr(str(msg.get("from", "")))
        from_addr = from_addr or None
        rt = getaddresses([str(msg.get("reply-to", ""))])
        reply_to = rt[0][1] if rt and rt[0][1] else None
        from_dom = _domain_of(from_addr)
        auth = " ".join(str(v) for v in msg.get_all("authentication-results", [])).lower()
        auth += " " + " ".join(str(v) for v in msg.get_all("received-spf", [])).lower()
        for mech in ("spf", "dkim", "dmarc"):
            m = re.search(rf"\b{mech}\s*=\s*(\w+)", auth)
            if mech == "spf" and not m:
                m = re.search(r"^\s*(pass|fail|softfail|neutral|none)\b", auth.strip())
            res = m.group(1) if m else None
            if res in ("fail", "softfail", "permerror"):
                f.append(Finding(check=mech.upper(), severity="high",
                                 detail=f"{mech.upper()} result: {res}.",
                                 recommendation="The sender is not authorised for this domain; "
                                 "treat as spoofed."))
            elif res == "pass":
                f.append(Finding(check=mech.upper(), severity="pass", detail="pass"))
        if not auth.strip():
            f.append(Finding(check="Authentication", severity="info",
                             detail="No Authentication-Results header to check.",
                             recommendation="Paste the full original source to include "
                             "SPF/DKIM/DMARC results."))
        if reply_to and _registrable(_domain_of(reply_to)) != _registrable(from_dom):
            f.append(Finding(check="Reply-To", severity="medium",
                             detail=f"Replies go to {reply_to}, not the sender's domain.",
                             recommendation="Common in invoice and CEO fraud: verify by "
                             "phone before replying."))
        rp = _domain_of(str(msg.get("return-path", "")))
        if rp and from_dom and _registrable(rp) != _registrable(from_dom):
            f.append(Finding(check="Return-Path", severity="low",
                             detail=f"Bounce domain {rp} differs from sender {from_dom}.",
                             recommendation="Normal for some mailing services; suspicious "
                             "for personal mail."))
        shown = re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", display or "")
        if shown and _domain_of(shown[0]) != from_dom:
            f.append(Finding(check="Display name", severity="high",
                             detail=f"Display name shows {shown[0]} but the real sender is "
                             f"{from_addr}.", recommendation="Classic spoofing trick."))
        if from_dom.startswith("xn--") or ".xn--" in from_dom:
            f.append(Finding(check="Sender domain", severity="high",
                             detail=f"Internationalised (punycode) domain {from_dom}.",
                             recommendation="May imitate a familiar name with foreign "
                             "characters."))
        target = _lookalike_of(from_dom, protected)
        if target:
            f.append(Finding(check="Look-alike sender", severity="critical",
                             detail=f"{from_dom} imitates your domain {target}.",
                             recommendation="Block the domain and warn staff; report to "
                             "your email provider."))
    else:
        body = raw
        if "<a " in raw.lower():
            p = _Links()
            p.feed(raw)
            links = p.links
            body = " ".join(p.text)
    for u in _URL_RE.findall(body):
        u = u.rstrip(".,;:")
        if all(u not in (t, h) for t, h in links):
            links.append((u, u))
    infos: list[LinkInfo] = []
    for text, href in links[:200]:
        flags: list[str] = []
        try:
            parts = urlsplit(href.strip())
        except ValueError:
            continue
        if parts.scheme.lower() not in ("http", "https"):
            if parts.scheme.lower() in ("javascript", "data", "file"):
                f.append(Finding(check="Link scheme", severity="high",
                                 detail=f"{parts.scheme}: link.",
                                 recommendation="Never click script or data links."))
            continue
        host = (parts.hostname or "").lower()
        if "@" in parts.netloc:
            flags.append("credentials-in-url trick")
        if _is_ip(host):
            flags.append("raw IP address")
        if host.startswith("xn--") or ".xn--" in host:
            flags.append("punycode domain")
        if _registrable(host) in _SHORTENERS:
            flags.append("URL shortener hides destination")
        visible = re.search(r"([a-z0-9-]+\.)+[a-z]{2,}", text.lower())
        if visible and text != href and _registrable(visible.group(0)) != _registrable(host):
            flags.append(f"text shows {visible.group(0)} but goes to {host}")
        if host.count(".") >= 4:
            flags.append("deeply nested subdomain")
        look = _lookalike_of(host, protected)
        if look:
            flags.append(f"imitates {look}")
        if parts.scheme == "http" and re.search(r"login|sign|verify|account|password|pay",
                                                href, re.I):
            flags.append("unencrypted login/payment page")
        infos.append(LinkInfo(text=text[:120], url=href[:300], domain=host, flags=flags))
    deceptive = [i for i in infos if any(
        k in fl for fl in i.flags for k in ("text shows", "imitates", "credentials", "raw IP"))]
    if deceptive:
        f.append(Finding(check="Deceptive links", severity="high",
                         detail=f"{len(deceptive)} link(s) disguise their destination "
                         f"(e.g. {deceptive[0].domain}).",
                         recommendation="Don't click; navigate to the site yourself."))
    elif any(i.flags for i in infos):
        f.append(Finding(check="Links", severity="low",
                         detail="Some links use shorteners, punycode or plain HTTP.",
                         recommendation="Hover to check destinations before clicking."))
    for name in attachments:
        low = name.lower()
        exts = re.findall(r"\.[a-z0-9]{1,5}", low)
        last = exts[-1] if exts else ""
        if last in _RISKY_EXT:
            sev: Literal["critical", "high", "medium"] = \
                "critical" if len(exts) >= 2 else "high"
            f.append(Finding(check="Attachment", severity=sev,
                             detail=f"{name}: executable/script file type.",
                             recommendation="Do not open. Delete and report."))
        elif last in _MACRO_EXT:
            f.append(Finding(check="Attachment", severity="high",
                             detail=f"{name}: macro-enabled Office file.",
                             recommendation="Never enable macros on unexpected files."))
        elif last in _HTML_EXT:
            f.append(Finding(check="Attachment", severity="medium",
                             detail=f"{name}: HTML/SVG attachment (common credential-phishing "
                             "carrier).", recommendation="Don't open; it can mimic a login "
                             "page."))
    lowered = f"{subject or ''} {body}".lower()
    for label, words, sev2 in (("Urgency / pressure", _PRESSURE, "medium"),
                               ("Payment-change request", _PAYMENT, "high"),
                               ("Secrecy / CEO fraud", _SECRECY, "medium")):
        hits = sorted({w for w in words if w in lowered})
        if hits:
            f.append(Finding(check=label, severity=sev2,
                             detail="Mentions: " + ", ".join(f"'{h}'" for h in hits[:5]),
                             recommendation="Confirm any payment or credential request through "
                             "a known phone number, never via this email."))
    score = min(100, sum(_RISK[x.severity] for x in f))
    verdict: Literal["likely phishing", "suspicious", "no strong indicators"] = (
        "likely phishing" if score >= 50 else "suspicious" if score >= 20 else
        "no strong indicators")
    actions = (["Do not click links, open attachments or reply.",
                "Report it to IT/security or your email provider's 'Report phishing' button.",
                "If you already clicked or entered a password, change it now and enable MFA."]
               if verdict != "no strong indicators" else
               ["No strong phishing signals, but still verify unexpected payment or login "
                "requests through a known channel."])
    return PhishingOutput(verdict=verdict, risk_score=score, from_address=from_addr,
                          reply_to=reply_to, subject=subject, links=infos[:30],
                          attachments=attachments[:20], findings=f, recommended_actions=actions)


# ===================================================================== look-alike domains
class LookalikeInput(ToolInput):
    domain: str = Field(min_length=3, max_length=253,
                        description="Your brand's domain to protect, e.g. acme.com.")
    max_checks: int = Field(default=60, ge=10, le=120,
                            description="How many look-alike variants to check in DNS.")


class Lookalike(ToolOutput):
    domain: str
    technique: str
    has_mail_server: bool
    resolves: bool
    risk: Literal["high", "medium", "low"]


class LookalikeOutput(ToolOutput):
    domain: str
    variants_checked: int
    registered: list[Lookalike]
    findings: list[Finding]
    recommendations: list[str]
    note: str = ("Only already-registered look-alikes are reported. Unregistered variants are "
                 "never listed.")


class LookalikeDomainsTool(Tool[LookalikeInput, LookalikeOutput]):
    name = "lookalike_domains"
    description = ("Brand protection: generate typo and homoglyph variants of your domain and "
                   "report which are already REGISTERED (and which can send email), so you can "
                   "block or take them down. Uses public DNS only.")
    input_model = LookalikeInput
    output_model = LookalikeOutput
    timeout_s = 45.0
    category = "security"

    async def run(self, args: LookalikeInput, ctx: ToolContext) -> LookalikeOutput:
        sec = _security(ctx)
        domain = await sec.authorize(tool=self.name, target=args.domain, tier=PUBLIC_RECORDS,
                                     caller=ctx.caller, client_ip=ctx.client_ip,
                                     owner=ctx.user_id)
        variants = generate_variants(domain)[:args.max_checks]
        sem = asyncio.Semaphore(10)
        url = sec.s.doh_url

        async def check(name: str, technique: str) -> Lookalike | None:
            async with sem:
                ns, mx = await asyncio.gather(doh_query(ctx.http, url, name, "NS"),
                                              doh_query(ctx.http, url, name, "MX"))
                if not ns and not mx:
                    a_rec = await doh_query(ctx.http, url, name, "A")
                    if not a_rec:
                        return None
                    return Lookalike(domain=name, technique=technique, has_mail_server=False,
                                     resolves=True, risk="medium")
                a_rec = await doh_query(ctx.http, url, name, "A")
            return Lookalike(domain=name, technique=technique, has_mail_server=bool(mx),
                             resolves=bool(a_rec), risk="high" if mx else
                             "medium" if a_rec else "low")

        results = await asyncio.gather(*(check(n, t) for n, t in variants),
                                       return_exceptions=True)
        failed = sum(isinstance(r, BaseException) for r in results)
        if results and failed == len(results):
            raise ToolError("DNS lookups failed; try again shortly.", code="upstream_unavailable")
        found = [r for r in results if isinstance(r, Lookalike)]
        return summarize_lookalikes(domain, len(variants) - failed, found)


_KEYBOARD = {"q": "wa", "w": "qes", "e": "wrd", "r": "etf", "t": "ryg", "y": "tuh", "u": "yij",
             "i": "uok", "o": "ipl", "p": "o", "a": "qsz", "s": "adw", "d": "sfe", "f": "dgr",
             "g": "fht", "h": "gjy", "j": "hku", "k": "jli", "l": "ko", "z": "xa", "x": "zcs",
             "c": "xvd", "v": "cbf", "b": "vng", "n": "bmh", "m": "nj"}
_GLYPHS = {"o": ["0"], "l": ["1", "i"], "i": ["1", "l"], "e": ["3"], "a": ["4"], "s": ["5"],
           "m": ["rn"], "w": ["vv"], "g": ["q"], "b": ["d"], "d": ["b", "cl"]}
_TLDS = ["com", "net", "org", "co", "io", "biz", "info", "app", "online", "site", "us", "in"]


def generate_variants(domain: str) -> list[tuple[str, str]]:
    """Ordered by how often each technique is abused in practice."""
    reg = _registrable(domain)
    name, _, tld = reg.partition(".")
    out: dict[str, str] = {}

    def add(n: str, t: str, technique: str) -> None:
        if n and n != name and re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", n):
            out.setdefault(f"{n}.{t}", technique)

    for i, ch in enumerate(name):
        for g in _GLYPHS.get(ch, []):
            add(name[:i] + g + name[i + 1:], tld, "homoglyph")
    for t in _TLDS:
        if t != tld:
            add_tld = f"{name}.{t}"
            if add_tld != reg:
                out.setdefault(add_tld, "other TLD")
    for i in range(len(name)):
        add(name[:i] + name[i + 1:], tld, "missing letter")
    for i in range(len(name) - 1):
        add(name[:i] + name[i + 1] + name[i] + name[i + 2:], tld, "swapped letters")
    for i, ch in enumerate(name):
        add(name[:i] + ch + name[i:], tld, "doubled letter")
    for suffix in ("-login", "-secure", "-support", "-billing", "-pay", "-hr", "-team"):
        add(name + suffix, tld, "added word")
    for i, ch in enumerate(name):
        for k in _KEYBOARD.get(ch, ""):
            add(name[:i] + k + name[i + 1:], tld, "keyboard typo")
    for i in range(1, len(name)):
        add(name[:i] + "-" + name[i:], tld, "hyphenation")
    return list(out.items())


def summarize_lookalikes(domain: str, checked: int, found: list[Lookalike]) -> LookalikeOutput:
    order = {"high": 0, "medium": 1, "low": 2}
    found.sort(key=lambda x: (order[x.risk], x.domain))
    f: list[Finding] = []
    mail = [x for x in found if x.has_mail_server]
    if mail:
        f.append(Finding(check="Look-alikes with email", severity="high",
                         detail=f"{len(mail)} registered look-alike(s) can send/receive email, "
                         f"e.g. {mail[0].domain}.",
                         recommendation="Block them at your email gateway and warn finance "
                         "and HR teams about impersonation."))
    live = [x for x in found if x.resolves and not x.has_mail_server]
    if live:
        f.append(Finding(check="Look-alike websites", severity="medium",
                         detail=f"{len(live)} look-alike(s) host a website.",
                         recommendation="Review them; request takedown of infringing sites "
                         "via the registrar or hosting provider."))
    if not found:
        f.append(Finding(check="Look-alikes", severity="pass",
                         detail=f"None of {checked} common variants are registered."))
    recs = ["Register the most likely variants of your domain defensively (TLD variants, "
            "common typos).",
            "Enforce DMARC p=reject on your own domain so it cannot be spoofed exactly.",
            "Re-run this monthly; new look-alikes appear before campaigns start."]
    return LookalikeOutput(domain=domain, variants_checked=checked, registered=found[:60],
                           findings=f, recommendations=recs)


# =========================================================== security posture assessment
Answer = Literal["yes", "partial", "no", "unknown"]


class PostureInput(ToolInput):
    employee_count: int = Field(ge=1, le=1_000_000, description="Number of employees.")
    mfa: Answer = Field(default="unknown", description="Multi-factor authentication on email, "
                                                       "VPN and admin accounts.")
    backups: Answer = Field(default="unknown", description="Offline/immutable backups that are "
                                                           "restore-tested.")
    patching: Answer = Field(default="unknown", description="Critical patches applied within "
                                                            "14 days.")
    endpoint_protection: Answer = Field(default="unknown",
                                        description="EDR/antivirus on all laptops and servers.")
    security_training: Answer = Field(default="unknown",
                                      description="Phishing awareness training at least yearly.")
    incident_response_plan: Answer = Field(default="unknown",
                                           description="A written, tested incident plan.")
    password_manager: Answer = Field(default="unknown",
                                     description="Company password manager in use.")
    least_privilege: Answer = Field(default="unknown",
                                    description="Admin rights restricted and reviewed.")
    email_protection: Answer = Field(default="unknown",
                                     description="Email filtering plus DMARC enforcement.")
    logging_monitoring: Answer = Field(default="unknown",
                                       description="Central logs with alerting on key events.")
    asset_inventory: Answer = Field(default="unknown",
                                    description="Up-to-date inventory of devices and SaaS.")
    vendor_risk: Answer = Field(default="unknown",
                                description="Security reviews of key suppliers.")
    encryption: Answer = Field(default="unknown",
                               description="Disk encryption on laptops; data encrypted at rest.")
    handles_card_payments: bool = Field(default=False,
                                        description="Stores or processes payment card data.")
    handles_personal_data: bool = Field(default=True,
                                        description="Holds customer or employee personal data.")


class Gap(ToolOutput):
    control: str
    status: str
    priority: Literal["critical", "high", "medium", "low"]
    effort: Literal["low", "medium", "high"]
    framework_ref: str
    action: str


class PostureOutput(ToolOutput):
    score: int
    maturity_level: int
    maturity_label: str
    risk_tier: Literal["low", "moderate", "elevated", "high"]
    gaps: list[Gap]
    quick_wins: list[str]
    compliance_notes: list[str]
    unknown_count: int


class SecurityPostureTool(Tool[PostureInput, PostureOutput]):
    name = "security_posture_assessment"
    description = ("Score a small or mid-size company's security posture from a short "
                   "questionnaire (MFA, backups, patching, EDR, training and more): maturity "
                   "level, risk tier and a prioritised remediation roadmap mapped to CIS "
                   "Controls.")
    input_model = PostureInput
    output_model = PostureOutput
    category = "security"

    async def run(self, args: PostureInput, ctx: ToolContext) -> PostureOutput:
        return assess_posture(args)


# control: (label, weight, effort, CIS ref, action)
_CONTROLS: dict[str, tuple[str, int, Literal["low", "medium", "high"], str, str]] = {
    "mfa": ("Multi-factor authentication", 15, "low", "CIS 6.3-6.5",
            "Enforce MFA for email, VPN, cloud consoles and all admin accounts."),
    "backups": ("Backups", 14, "medium", "CIS 11",
                "Keep an offline or immutable copy and test a full restore quarterly."),
    "patching": ("Patch management", 11, "medium", "CIS 7",
                 "Auto-update OS and browsers; patch critical CVEs within 14 days."),
    "endpoint_protection": ("Endpoint protection", 9, "low", "CIS 10",
                            "Deploy EDR on every laptop and server with central alerts."),
    "email_protection": ("Email security", 8, "low", "CIS 9",
                         "Turn on advanced filtering and move DMARC to p=reject."),
    "security_training": ("Security awareness", 7, "low", "CIS 14",
                          "Run phishing simulations and short training twice a year."),
    "least_privilege": ("Least privilege", 7, "medium", "CIS 5-6",
                        "Remove local admin rights; review privileged accounts quarterly."),
    "incident_response_plan": ("Incident response", 6, "medium", "CIS 17",
                               "Write a one-page incident plan with contacts; rehearse yearly."),
    "password_manager": ("Password manager", 5, "low", "CIS 5.2",
                         "Roll out a company password manager; ban password reuse."),
    "logging_monitoring": ("Logging & monitoring", 6, "high", "CIS 8",
                           "Centralise sign-in and admin logs with alerts on anomalies."),
    "asset_inventory": ("Asset inventory", 5, "medium", "CIS 1-2",
                        "Keep a live list of devices, SaaS apps and owners."),
    "encryption": ("Encryption", 4, "low", "CIS 3.6, 3.11",
                   "Enable full-disk encryption (BitLocker/FileVault) on all laptops."),
    "vendor_risk": ("Vendor risk", 3, "medium", "CIS 15",
                    "Ask key suppliers for SOC 2/ISO 27001 and limit their access."),
}
_CREDIT = {"yes": 1.0, "partial": 0.5, "no": 0.0, "unknown": 0.0}


def assess_posture(a: PostureInput) -> PostureOutput:
    total = sum(w for _, w, _, _, _ in _CONTROLS.values())
    got = 0.0
    gaps: list[Gap] = []
    unknown = 0
    for key, (label, weight, effort, ref, action) in _CONTROLS.items():
        ans: str = getattr(a, key)
        got += weight * _CREDIT[ans]
        unknown += ans == "unknown"
        if ans == "yes":
            continue
        impact = weight * (1 - _CREDIT[ans])
        prio: Literal["critical", "high", "medium", "low"] = (
            "critical" if impact >= 11 else "high" if impact >= 7 else
            "medium" if impact >= 4 else "low")
        gaps.append(Gap(control=label, status=ans, priority=prio, effort=effort,
                        framework_ref=ref, action=action))
    score = round(got / total * 100)
    level = 1 if score < 30 else 2 if score < 50 else 3 if score < 70 else 4 if score < 88 else 5
    labels = {1: "Initial", 2: "Developing", 3: "Defined", 4: "Managed", 5: "Optimised"}
    exposure = (a.handles_card_payments or a.handles_personal_data) + (a.employee_count > 50)
    tier: Literal["low", "moderate", "elevated", "high"] = (
        "high" if score < 40 else "elevated" if score < 60 or (score < 75 and exposure >= 2)
        else "moderate" if score < 85 else "low")
    rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    eff = {"low": 0, "medium": 1, "high": 2}
    gaps.sort(key=lambda g: (rank[g.priority], eff[g.effort]))
    quick = [g.action for g in gaps if g.effort == "low" and g.priority in ("critical", "high")]
    notes: list[str] = []
    if a.handles_card_payments:
        notes.append("Card data puts you in PCI DSS scope; MFA, logging and patching are "
                     "explicit requirements.")
    if a.handles_personal_data:
        notes.append("Personal data brings privacy-law duties (e.g. GDPR, India's DPDP Act, "
                     "US state laws): breach notification and appropriate security measures.")
    if unknown:
        notes.append(f"{unknown} control(s) answered 'unknown' are scored as missing; find out "
                     "and re-run.")
    return PostureOutput(score=score, maturity_level=level, maturity_label=labels[level],
                         risk_tier=tier, gaps=gaps, quick_wins=quick[:5],
                         compliance_notes=notes, unknown_count=unknown)


# ================================================================ cyber risk quantifier
class SecurityControl(ToolInput):
    name: str = Field(min_length=1, max_length=80, description="Control, e.g. 'EDR rollout'.")
    annual_cost: float = Field(ge=0, le=1e10, description="Yearly cost of the control.")
    risk_reduction_pct: float = Field(gt=0, lt=100,
                                      description="Estimated reduction in incident likelihood, "
                                                  "%.")


class CyberRiskInput(ToolInput):
    annual_incident_probability_pct: float = Field(gt=0, le=100,
                                                   description="Estimated chance of a serious "
                                                               "incident in a year, %.")
    records_at_risk: int = Field(default=0, ge=0, le=10**10,
                                 description="Personal or customer records that could leak.")
    cost_per_record: float = Field(default=150, ge=0, le=10_000,
                                   description="Your estimated cost per breached record "
                                               "(notification, legal, churn). The default is a "
                                               "planning placeholder; use your own figure.")
    downtime_hours: float = Field(default=48, ge=0, le=8760,
                                  description="Expected outage length in a serious incident.")
    downtime_cost_per_hour: float = Field(default=0, ge=0, le=1e9,
                                          description="Lost revenue and idle staff per hour "
                                                      "down.")
    response_costs: float = Field(default=0, ge=0, le=1e10,
                                  description="Forensics, legal and recovery costs per "
                                              "incident.")
    controls: list[SecurityControl] = Field(default=[], max_length=20,
                                            description="Optional controls to compare by return "
                                                        "on security investment.")

    @model_validator(mode="after")
    def _some_impact(self) -> CyberRiskInput:
        if self.records_at_risk * self.cost_per_record + self.downtime_hours * \
                self.downtime_cost_per_hour + self.response_costs == 0:
            raise ValueError("give at least one impact: records_at_risk, downtime_cost_per_hour "
                             "or response_costs")
        return self


class ControlRoi(ToolOutput):
    name: str
    annual_cost: float
    loss_avoided: float
    net_benefit: float
    rosi_pct: float | None
    worth_it: bool


class CyberRiskOutput(ToolOutput):
    single_loss_expectancy: float
    annualized_loss_expectancy: float
    loss_breakdown: dict[str, float]
    controls: list[ControlRoi]
    residual_ale_with_all_controls: float | None
    summary: str


class CyberRiskQuantifierTool(Tool[CyberRiskInput, CyberRiskOutput]):
    name = "cyber_risk_quantifier"
    description = ("Put a money figure on cyber risk: single-incident cost, annualised loss "
                   "expectancy (ALE) and the return on security investment (ROSI) of proposed "
                   "controls, to justify security budgets to the board.")
    input_model = CyberRiskInput
    output_model = CyberRiskOutput
    category = "security"

    async def run(self, args: CyberRiskInput, ctx: ToolContext) -> CyberRiskOutput:
        return quantify_cyber_risk(args)


def quantify_cyber_risk(a: CyberRiskInput) -> CyberRiskOutput:
    breakdown = {"data breach": _r(a.records_at_risk * a.cost_per_record),
                 "downtime": _r(a.downtime_hours * a.downtime_cost_per_hour),
                 "response": _r(a.response_costs)}
    sle = sum(breakdown.values())
    p = a.annual_incident_probability_pct / 100
    ale = sle * p
    rois: list[ControlRoi] = []
    for c in a.controls:
        avoided = ale * c.risk_reduction_pct / 100
        net = avoided - c.annual_cost
        rois.append(ControlRoi(name=c.name, annual_cost=_r(c.annual_cost),
                               loss_avoided=_r(avoided), net_benefit=_r(net),
                               rosi_pct=_r(net / c.annual_cost * 100, 1) if c.annual_cost else None,
                               worth_it=net > 0))
    rois.sort(key=lambda r: -r.net_benefit)
    residual = None
    if a.controls:
        remaining = 1.0
        for c in a.controls:
            remaining *= 1 - c.risk_reduction_pct / 100
        residual = _r(ale * remaining)
    biggest = max(breakdown, key=lambda k: breakdown[k])
    summary = (f"A serious incident would cost about {sle:,.0f}, mostly {biggest}. At a "
               f"{a.annual_incident_probability_pct:g}% yearly chance, the expected loss is "
               f"{ale:,.0f} a year.")
    if rois:
        best = rois[0]
        summary += (f" Best value: {best.name} ({best.net_benefit:+,.0f} a year)."
                    if best.worth_it else " None of the listed controls pays for itself on "
                    "expected loss alone; consider cheaper controls or insurance.")
    return CyberRiskOutput(single_loss_expectancy=_r(sle), annualized_loss_expectancy=_r(ale),
                           loss_breakdown=breakdown, controls=rois,
                           residual_ale_with_all_controls=residual, summary=summary)
