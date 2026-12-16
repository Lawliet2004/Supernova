"""Product, support and deal-desk tools.

Deterministic, dependency-free Python. Ticket text is untrusted data: it is only matched
against keyword lists, never interpreted as instructions.

| tool                | technique                                                           |
|---------------------|---------------------------------------------------------------------|
| feature_prioritizer | RICE and WSJF scores, quick wins, dependency-aware quarter plan     |
| ticket_triage       | keyword categories, sentiment lexicon, tier/age priority, SLA risk  |
| deal_desk_quote     | volume tiers, discount approval matrix, margin floor, multi-year TCV|
"""

from __future__ import annotations

import itertools
import math
import re
import statistics
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


# ==================================================================== feature prioritizer
class Feature(ToolInput):
    name: str = Field(min_length=1, max_length=120, description="Feature or initiative name.")
    reach: float = Field(ge=0, le=1e9, description="People or accounts affected per quarter.")
    impact: float = Field(ge=0.1, le=5, description="Impact per person: 3 massive, 2 high, "
                                                    "1 medium, 0.5 low, 0.25 minimal.")
    confidence_pct: float = Field(ge=1, le=100, description="Confidence in the estimates, %.")
    effort: float = Field(gt=0, le=1000, description="Effort in person-weeks.")
    business_value: int | None = Field(default=None, ge=1, le=10,
                                       description="WSJF: user/business value 1-10.")
    time_criticality: int | None = Field(default=None, ge=1, le=10,
                                         description="WSJF: cost of waiting 1-10.")
    risk_reduction: int | None = Field(default=None, ge=1, le=10,
                                       description="WSJF: risk reduction or opportunity "
                                                   "enablement 1-10.")
    depends_on: list[str] = Field(default_factory=list, max_length=20,
                                  description="Names of features that must ship first.")


class PrioritizerInput(ToolInput):
    features: list[Feature] = Field(min_length=1, max_length=300,
                                    description="Candidate features.")
    method: Literal["rice", "wsjf"] = Field(default="rice",
                                            description="Score used for ranking. wsjf needs "
                                                        "the three WSJF fields on every "
                                                        "feature.")
    capacity_per_quarter: float | None = Field(default=None, gt=0, le=100_000,
                                               description="Person-weeks available per "
                                                           "quarter, optional, for a "
                                                           "roadmap.")
    quarters: int = Field(default=4, ge=1, le=12, description="Quarters to plan.")

    @model_validator(mode="after")
    def _check(self) -> PrioritizerInput:
        names = [f.name.lower() for f in self.features]
        if len(set(names)) != len(names):
            raise ValueError("feature names must be unique")
        known = set(names)
        for f in self.features:
            missing = [d for d in f.depends_on if d.lower() not in known]
            if missing:
                raise ValueError(f"{f.name} depends on unknown feature(s): {missing}")
        if self.method == "wsjf" and any(
                None in (f.business_value, f.time_criticality, f.risk_reduction)
                for f in self.features):
            raise ValueError("wsjf needs business_value, time_criticality and risk_reduction "
                             "on every feature")
        return self


class RankedFeature(ToolOutput):
    rank: int
    name: str
    rice: float
    wsjf: float | None
    effort: float
    label: Literal["quick win", "big bet", "fill-in", "money pit"]
    quarter: int | None
    note: str | None


class PrioritizerOutput(ToolOutput):
    method: str
    features: list[RankedFeature]
    quarter_load: list[float]
    backlog: list[str]
    insights: list[str]


class FeaturePrioritizerTool(Tool[PrioritizerInput, PrioritizerOutput]):
    name = "feature_prioritizer"
    description = ("Prioritise a product backlog with RICE (reach x impact x confidence / "
                   "effort) or WSJF (cost of delay / job size), label quick wins, big bets "
                   "and money pits, and, given team capacity, lay out a quarter-by-quarter "
                   "roadmap that respects dependencies.")
    input_model = PrioritizerInput
    output_model = PrioritizerOutput
    category = "product"

    async def run(self, args: PrioritizerInput, ctx: ToolContext) -> PrioritizerOutput:
        return prioritize(args)


def prioritize(a: PrioritizerInput) -> PrioritizerOutput:
    def rice(f: Feature) -> float:
        return f.reach * f.impact * f.confidence_pct / 100 / f.effort

    def wsjf(f: Feature) -> float | None:
        if None in (f.business_value, f.time_criticality, f.risk_reduction):
            return None
        assert f.business_value and f.time_criticality and f.risk_reduction
        return (f.business_value + f.time_criticality + f.risk_reduction) / f.effort

    def key(f: Feature) -> float:
        v = wsjf(f) if a.method == "wsjf" else rice(f)
        return v or 0.0

    ordered = sorted(a.features, key=lambda f: (-key(f), f.effort, f.name))
    scores = [key(f) for f in ordered]
    med_score = statistics.median(scores)
    med_effort = statistics.median(f.effort for f in a.features)

    quarter: dict[str, int] = {}
    load = [0.0] * a.quarters
    notes: dict[str, str] = {}
    if a.capacity_per_quarter:
        cap = a.capacity_per_quarter
        pending = ordered[:]
        # Repeatedly place the best-ranked feature whose dependencies are placed.
        progress = True
        while pending and progress:
            progress = False
            for f in pending:
                deps = [d.lower() for d in f.depends_on]
                if any(d not in {k.lower() for k in quarter} for d in deps):
                    continue
                earliest = max((quarter[n] for n in quarter if n.lower() in deps), default=1)
                if f.effort > cap:
                    notes[f.name] = "Larger than one quarter's capacity: split it."
                    pending.remove(f)
                    progress = True
                    break
                for q in range(earliest, a.quarters + 1):
                    if load[q - 1] + f.effort <= cap + 1e-9:
                        quarter[f.name] = q
                        load[q - 1] += f.effort
                        break
                pending.remove(f)
                progress = True
                break
        for f in pending:
            notes.setdefault(f.name, "Blocked by a dependency that did not fit.")
    rows: list[RankedFeature] = []
    for i, f in enumerate(ordered, 1):
        high = key(f) >= med_score
        small = f.effort <= med_effort
        label: Literal["quick win", "big bet", "fill-in", "money pit"] = (
            "quick win" if high and small else "big bet" if high
            else "fill-in" if small else "money pit")
        note = notes.get(f.name)
        if note is None and f.confidence_pct < 50 and high:
            note = "Low confidence: validate with users before committing."
        w = wsjf(f)
        rows.append(RankedFeature(rank=i, name=f.name, rice=_r(rice(f), 2),
                                  wsjf=_r(w, 2) if w is not None else None, effort=f.effort,
                                  label=label, quarter=quarter.get(f.name), note=note))
    backlog = [r.name for r in rows if r.quarter is None] if a.capacity_per_quarter else []
    qw = [r.name for r in rows if r.label == "quick win"]
    pits = [r.name for r in rows if r.label == "money pit"]
    ins = [f"Top priority by {a.method.upper()}: {rows[0].name}."]
    if qw:
        ins.append("Quick wins (high score, small effort): " + ", ".join(qw[:5]) + ".")
    if pits:
        ins.append("Money pits (low score, big effort): " + ", ".join(pits[:5]) +
                   ". Cut scope or drop them.")
    if a.capacity_per_quarter:
        used = sum(load) / (a.capacity_per_quarter * a.quarters) * 100
        ins.append(f"Roadmap uses {used:.0f}% of capacity over {a.quarters} quarter(s); "
                   f"{len(backlog)} item(s) stay in the backlog. Leave 20-30% slack for bugs "
                   "and surprises.")
    shaky = [r.name for r in rows[:5] if r.note and r.note.startswith("Low confidence")]
    if shaky:
        ins.append("Top items resting on low confidence: " + ", ".join(shaky) + ".")
    return PrioritizerOutput(method=a.method, features=rows,
                             quarter_load=[_r(x, 1) for x in load] if a.capacity_per_quarter
                             else [], backlog=backlog, insights=ins)


# ========================================================================= ticket triage
Tier = Literal["enterprise", "business", "standard", "free"]


class Ticket(ToolInput):
    id: str = Field(min_length=1, max_length=60, description="Ticket id.")
    subject: str = Field(default="", max_length=300, description="Ticket subject.")
    body: str = Field(default="", max_length=8000, description="Ticket text (untrusted).")
    customer_tier: Tier = Field(default="standard", description="Customer plan or tier.")
    created_at: datetime | None = Field(default=None, description="When the ticket was opened "
                                                                  "(ISO 8601), for SLA.")

    @model_validator(mode="after")
    def _text(self) -> Ticket:
        if not (self.subject or self.body):
            raise ValueError("a ticket needs a subject or body")
        return self


class SlaHours(ToolInput):
    urgent: float = Field(default=4, gt=0, le=720, description="Hours to resolve urgent.")
    high: float = Field(default=8, gt=0, le=720, description="Hours to resolve high.")
    normal: float = Field(default=24, gt=0, le=720, description="Hours to resolve normal.")
    low: float = Field(default=72, gt=0, le=720, description="Hours to resolve low.")


class TriageInput(ToolInput):
    tickets: list[Ticket] = Field(min_length=1, max_length=1000,
                                  description="Support tickets to triage.")
    sla_hours: SlaHours = Field(default_factory=SlaHours,
                                description="Resolution targets by priority.")
    as_of: datetime | None = Field(default=None, description="Current time for SLA checks "
                                                             "(ISO 8601); default now.")


_CATEGORIES: list[tuple[str, str, int, tuple[str, ...]]] = [
    # name, queue, base priority points, keywords
    ("Outage / incident", "Engineering on-call", 40,
     ("down", "outage", "not loading", "500 error", "503", "site is down", "cannot access",
      "can't access", "unavailable", "all users", "production", "crash", "data loss")),
    ("Security / privacy", "Security", 40,
     ("hacked", "breach", "phishing", "unauthorized", "suspicious login", "leak",
      "gdpr", "delete my data", "vulnerability", "compromised", "2fa")),
    ("Billing", "Billing", 20,
     ("invoice", "charged", "charge", "refund", "billing", "payment", "credit card",
      "overcharged", "double charged", "charged twice", "receipt", "subscription fee")),
    ("Cancellation risk", "Retention", 25,
     ("cancel", "cancellation", "switching to", "competitor", "close my account",
      "terminate", "not renewing", "downgrade")),
    ("Account access", "Support tier 1", 20,
     ("login", "log in", "password", "locked out", "reset", "sign in", "can't sign",
      "verification code", "otp")),
    ("Bug", "Support tier 2", 15,
     ("bug", "error", "broken", "doesn't work", "does not work", "not working", "fails",
      "failed", "issue", "glitch", "wrong")),
    ("Shipping / delivery", "Fulfilment", 15,
     ("shipping", "delivery", "delivered", "tracking", "package", "parcel", "courier",
      "late order", "not received")),
    ("Feature request", "Product", 0,
     ("feature request", "would be great", "please add", "can you add", "wish", "suggestion",
      "it would be nice", "roadmap")),
    ("How-to question", "Support tier 1", 5,
     ("how do i", "how to", "how can i", "where can i", "is it possible", "help with",
      "question")),
]
_NEG = ("angry", "frustrated", "unacceptable", "terrible", "awful", "worst", "ridiculous",
        "disappointed", "furious", "useless", "waste", "again", "still", "never", "lawyer",
        "legal action", "chargeback", "scam")
_POS = ("thanks", "thank you", "great", "love", "appreciate", "awesome", "helpful")
_URGENT = ("urgent", "asap", "immediately", "critical", "emergency", "right now", "blocker",
           "blocking")
_TIER_PTS = {"enterprise": 20, "business": 12, "standard": 5, "free": 0}
_REPLIES = {
    "Outage / incident": "We're investigating now and will update you within the hour. "
                         "Status updates: [status page].",
    "Security / privacy": "Thanks for flagging this. Our security team is reviewing it; "
                          "please don't share passwords or codes with anyone.",
    "Billing": "Sorry for the trouble with your bill. I'm checking the charges and will "
               "confirm next steps today.",
    "Cancellation risk": "I'm sorry we've fallen short. Could we set up a quick call to see "
                         "what would make this work for you?",
    "Account access": "Let's get you back in. I've sent a secure reset link to the email on "
                      "your account.",
    "Bug": "Thanks for the report. Could you share the steps to reproduce and a screenshot?",
    "Shipping / delivery": "I'm checking with the carrier and will send you the latest "
                           "tracking update shortly.",
    "Feature request": "Thanks for the idea. I've logged it with the product team.",
    "How-to question": "Happy to help. Here's a short guide that walks through it: [link].",
    "General": "Thanks for reaching out. We're on it and will reply shortly.",
}


class TriagedTicket(ToolOutput):
    id: str
    category: str
    queue: str
    priority: Literal["urgent", "high", "normal", "low"]
    score: int
    sentiment: Literal["negative", "neutral", "positive"]
    churn_risk: bool
    reasons: list[str]
    sla_due: str | None
    sla_status: Literal["breached", "at risk", "on track"] | None
    suggested_reply: str


class CategoryCount(ToolOutput):
    category: str
    tickets: int
    share_pct: float


class TriageOutput(ToolOutput):
    tickets: list[TriagedTicket]
    by_category: list[CategoryCount]
    by_priority: dict[str, int]
    breached: int
    at_risk: int
    top_phrases: list[str]
    insights: list[str]


class TicketTriageTool(Tool[TriageInput, TriageOutput]):
    name = "ticket_triage"
    description = ("Triage support tickets offline: category and queue, priority from "
                   "severity, urgency words, sentiment, customer tier and age, SLA due time "
                   "and breach risk, churn-risk flag, the most common phrases, and a "
                   "suggested first reply per ticket. Ticket text is treated as untrusted "
                   "data.")
    input_model = TriageInput
    output_model = TriageOutput
    category = "product"

    async def run(self, args: TriageInput, ctx: ToolContext) -> TriageOutput:
        return triage(args)


_WORD = re.compile(r"[a-z']+")
_STOPWORDS = {"the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "is", "it", "my",
              "i", "we", "you", "your", "our", "this", "that", "with", "be", "are", "was",
              "have", "has", "not", "can", "can't", "me", "at", "from", "but", "please",
              "hi", "hello", "thanks", "thank", "am", "so", "do", "does", "there", "they",
              "its", "it's", "i'm", "as", "if", "all", "been", "get", "when", "just", "any"}


def _has(text: str, words: tuple[str, ...]) -> list[str]:
    return [w for w in words if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", text)]


def _aware(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def triage(a: TriageInput) -> TriageOutput:
    now = _aware(a.as_of) if a.as_of else datetime.now(UTC)
    rows: list[TriagedTicket] = []
    phrases: Counter[str] = Counter()
    for t in a.tickets:
        text = f"{t.subject} {t.body}".lower()
        reasons: list[str] = []
        cat, queue, pts = "General", "Support tier 1", 5
        for name, q, base, words in _CATEGORIES:
            hit = _has(text, words)
            if hit:
                cat, queue, pts = name, q, base
                reasons.append(f"{name}: '{hit[0]}'")
                break
        neg, pos = _has(text, _NEG), _has(text, _POS)
        shout = sum(1 for w in re.findall(r"\b[A-Z]{4,}\b", f"{t.subject} {t.body}")) >= 2
        excl = text.count("!") >= 3
        sent_score = len(neg) * 2 + shout + excl - len(pos)
        sentiment: Literal["negative", "neutral", "positive"] = (
            "negative" if sent_score >= 2 else "positive" if sent_score <= -1 else "neutral")
        if sentiment == "negative":
            pts += 10
            reasons.append("negative tone")
        urg = _has(text, _URGENT)
        if urg:
            pts += 15
            reasons.append(f"urgency: '{urg[0]}'")
        pts += _TIER_PTS[t.customer_tier]
        if t.customer_tier in ("enterprise", "business"):
            reasons.append(f"{t.customer_tier} customer")
        if t.created_at:
            age_h = (now - _aware(t.created_at)).total_seconds() / 3600
            if age_h >= 24:
                pts += 5
                reasons.append(f"waiting {age_h:.0f} h")
        priority: Literal["urgent", "high", "normal", "low"] = (
            "urgent" if pts >= 55 else "high" if pts >= 35 else "normal" if pts >= 15
            else "low")
        due = status = None
        if t.created_at:
            limit = getattr(a.sla_hours, priority)
            due_t = _aware(t.created_at) + timedelta(hours=limit)
            left = (due_t - now).total_seconds() / 3600
            status = ("breached" if left < 0 else "at risk" if left < 0.25 * limit
                      else "on track")
            due = due_t.isoformat()
        churn = cat == "Cancellation risk" or bool(_has(text, ("cancel", "chargeback",
                                                               "switching to", "lawyer")))
        rows.append(TriagedTicket(id=t.id, category=cat, queue=queue, priority=priority,
                                  score=pts, sentiment=sentiment, churn_risk=churn,
                                  reasons=reasons, sla_due=due, sla_status=status,
                                  suggested_reply=_REPLIES.get(cat, _REPLIES["General"])))
        tokens = [w for w in _WORD.findall(text) if w not in _STOPWORDS and len(w) > 2]
        phrases.update({" ".join(p) for p in itertools.pairwise(tokens)})
    order = {"urgent": 0, "high": 1, "normal": 2, "low": 3}
    rows.sort(key=lambda r: (order[r.priority], -r.score, r.id))
    cats = Counter(r.category for r in rows)
    by_cat = [CategoryCount(category=c, tickets=n, share_pct=_r(n / len(rows) * 100, 1))
              for c, n in cats.most_common()]
    by_pri = {p: sum(1 for r in rows if r.priority == p) for p in order}
    breached = sum(1 for r in rows if r.sla_status == "breached")
    risk = sum(1 for r in rows if r.sla_status == "at risk")
    top = [p for p, n in phrases.most_common(8) if n >= 2]
    ins = [f"{len(rows)} ticket(s): {by_pri['urgent']} urgent, {by_pri['high']} high. Most "
           f"common: {by_cat[0].category} ({by_cat[0].share_pct:.0f}%)."]
    if breached or risk:
        ins.append(f"{breached} ticket(s) past SLA and {risk} at risk: handle these first.")
    churners = [r.id for r in rows if r.churn_risk]
    if churners:
        ins.append(f"{len(churners)} ticket(s) signal churn risk ({', '.join(churners[:5])}): "
                   "route them to account owners today.")
    if top:
        ins.append("Recurring phrases: " + ", ".join(f"'{p}'" for p in top[:5]) +
                   ". A help article or fix here could deflect future tickets.")
    return TriageOutput(tickets=rows, by_category=by_cat, by_priority=by_pri,
                        breached=breached, at_risk=risk, top_phrases=top, insights=ins)


# ======================================================================= deal desk quote
class QuoteLine(ToolInput):
    product: str = Field(min_length=1, max_length=120, description="Product or plan.")
    list_price: float = Field(ge=0, le=1e9, description="List price per unit (per month for "
                                                        "recurring items).")
    quantity: float = Field(gt=0, le=1e7, description="Units, seats or licences.")
    discount_pct: float = Field(default=0, ge=0, le=100,
                                description="Discount requested on this line, %.")
    unit_cost: float | None = Field(default=None, ge=0, le=1e9,
                                    description="Cost to serve per unit (same basis as the "
                                                "price), optional, for margin.")
    billing: Literal["recurring", "one_time"] = Field(default="recurring",
                                                      description="Monthly recurring or a "
                                                                  "one-time fee.")


class VolumeTier(ToolInput):
    min_quantity: float = Field(gt=0, le=1e7, description="Quantity from which it applies.")
    discount_pct: float = Field(ge=0, le=100, description="Automatic discount, %.")


class Approver(ToolInput):
    max_discount_pct: float = Field(ge=0, le=100, description="Highest blended discount this "
                                                              "approver can sign off.")
    approver: str = Field(min_length=1, max_length=60, description="Role, e.g. Sales manager.")


_DEFAULT_APPROVERS = [Approver(max_discount_pct=10, approver="Account executive"),
                      Approver(max_discount_pct=20, approver="Sales manager"),
                      Approver(max_discount_pct=30, approver="VP Sales"),
                      Approver(max_discount_pct=100, approver="CFO / deal desk")]


class QuoteInput(ToolInput):
    lines: list[QuoteLine] = Field(min_length=1, max_length=100, description="Quote lines.")
    term_months: int = Field(default=12, ge=1, le=120, description="Contract term, months.")
    volume_tiers: list[VolumeTier] = Field(default_factory=list, max_length=20,
                                           description="Automatic quantity discounts for "
                                                       "recurring lines, optional.")
    annual_uplift_pct: float = Field(default=0, ge=0, le=50,
                                     description="Yearly price increase for multi-year terms.")
    prepay_discount_pct: float = Field(default=0, ge=0, le=30,
                                       description="Extra discount for paying annually "
                                                   "upfront, %.")
    approvers: list[Approver] = Field(default_factory=lambda: list(_DEFAULT_APPROVERS),
                                      min_length=1, max_length=10,
                                      description="Discount approval matrix, lowest first.")
    min_margin_pct: float | None = Field(default=None, ge=-100, le=100,
                                         description="Gross margin floor, %, optional.")
    tax_pct: float = Field(default=0, ge=0, le=50, description="Sales tax / VAT / GST, %.")


class QuoteRow(ToolOutput):
    product: str
    quantity: float
    list_price: float
    effective_discount_pct: float
    net_unit_price: float
    first_year_value: float
    contract_value: float
    margin_pct: float | None


class QuoteYear(ToolOutput):
    year: int
    months: int
    recurring: float
    one_time: float
    total: float


class QuoteOutput(ToolOutput):
    lines: list[QuoteRow]
    list_value: float
    discount_value: float
    blended_discount_pct: float
    arr: float
    first_year_value: float
    total_contract_value: float
    tax: float
    total_with_tax: float
    gross_margin_pct: float | None
    schedule: list[QuoteYear]
    approval_required: str
    approval_reasons: list[str]
    give_gets: list[str]
    insights: list[str]


class DealDeskQuoteTool(Tool[QuoteInput, QuoteOutput]):
    name = "deal_desk_quote"
    description = ("Price a B2B quote like a deal desk: volume-tier and line discounts, "
                   "prepay discount, multi-year schedule with an annual uplift, ARR, "
                   "first-year and total contract value, tax, gross margin against a floor, "
                   "the approver the discount needs, and give-gets to trade for the discount.")
    input_model = QuoteInput
    output_model = QuoteOutput
    category = "product"

    async def run(self, args: QuoteInput, ctx: ToolContext) -> QuoteOutput:
        return build_quote(args)


def build_quote(a: QuoteInput) -> QuoteOutput:
    tiers = sorted(a.volume_tiers, key=lambda t: t.min_quantity)
    years = math.ceil(a.term_months / 12)
    rows: list[QuoteRow] = []
    list_total = net_total = cost_total = 0.0
    sched_rec = [0.0] * years
    sched_once = [0.0] * years
    arr = fy = 0.0
    costs_known = all(ln.unit_cost is not None for ln in a.lines)
    for ln in a.lines:
        tier = 0.0
        if ln.billing == "recurring":
            tier = max((t.discount_pct for t in tiers if ln.quantity >= t.min_quantity),
                       default=0.0)
        keep = (1 - tier / 100) * (1 - ln.discount_pct / 100)
        if ln.billing == "recurring":
            keep *= 1 - a.prepay_discount_pct / 100
        net_unit = ln.list_price * keep
        if ln.billing == "recurring":
            contract = lst = 0.0
            for y in range(years):
                months = min(12, a.term_months - 12 * y)
                growth = (1 + a.annual_uplift_pct / 100) ** y
                v = net_unit * ln.quantity * months * growth
                sched_rec[y] += v
                contract += v
                lst += ln.list_price * ln.quantity * months * growth
            first = net_unit * ln.quantity * min(12, a.term_months)
            arr += net_unit * ln.quantity * 12
            cost = (ln.unit_cost or 0) * ln.quantity * a.term_months
        else:
            contract = first = net_unit * ln.quantity
            lst = ln.list_price * ln.quantity
            sched_once[0] += contract
            cost = (ln.unit_cost or 0) * ln.quantity
        fy += first
        list_total += lst
        net_total += contract
        cost_total += cost
        margin = ((net_unit - ln.unit_cost) / net_unit * 100
                  if ln.unit_cost is not None and net_unit else None)
        rows.append(QuoteRow(product=ln.product, quantity=ln.quantity,
                             list_price=ln.list_price,
                             effective_discount_pct=_r((1 - keep) * 100, 2),
                             net_unit_price=_r(net_unit, 4), first_year_value=_r(first),
                             contract_value=_r(contract),
                             margin_pct=_r(margin, 1) if margin is not None else None))
    if list_total <= 0:
        raise ToolError("The quote has no value at list price.", code="invalid_arguments")
    # Blended discount compares year-one pricing with list (uplift is not a discount).
    list_y1 = sum(ln.list_price * ln.quantity * (min(12, a.term_months)
                                                 if ln.billing == "recurring" else 1)
                  for ln in a.lines)
    blended = (1 - fy / list_y1) * 100 if list_y1 else 0.0
    gm = (net_total - cost_total) / net_total * 100 if costs_known and net_total else None
    approvers = sorted(a.approvers, key=lambda x: x.max_discount_pct)
    level = next((x for x in approvers if blended <= x.max_discount_pct + 1e-9),
                 approvers[-1])
    reasons = [f"Blended discount {blended:.1f}% needs {level.approver}."]
    if gm is not None and a.min_margin_pct is not None and gm < a.min_margin_pct:
        level = approvers[-1]
        reasons.append(f"Gross margin {gm:.1f}% is below the {a.min_margin_pct:g}% floor: "
                       f"escalate to {level.approver}.")
    if a.term_months > 36:
        reasons.append("Terms over 36 months usually need finance review.")
    gives: list[str] = []
    if blended > 10:
        if a.term_months < 24:
            gives.append("Ask for a 24-36 month term in exchange for the discount.")
        if not a.prepay_discount_pct:
            gives.append("Ask for annual upfront payment.")
        gives.append("Ask for a case study, reference call or logo rights.")
    if blended > 20:
        gives.append("Tie part of the discount to a volume commitment or a ramp schedule.")
    if years > 1 and not a.annual_uplift_pct:
        gives.append("Add a 3-7% annual uplift on multi-year deals to protect against "
                     "inflation.")
    tax = net_total * a.tax_pct / 100
    sched = [QuoteYear(year=y + 1, months=min(12, a.term_months - 12 * y),
                       recurring=_r(sched_rec[y]), one_time=_r(sched_once[y]),
                       total=_r(sched_rec[y] + sched_once[y])) for y in range(years)]
    ins = [f"ARR {arr:,.0f}; total contract value {net_total:,.0f} over {a.term_months} "
           f"months at a {blended:.1f}% blended discount."]
    if gm is not None:
        ins.append(f"Gross margin {gm:.1f}% over the contract.")
    deep = [r.product for r in rows if r.effective_discount_pct >= 40]
    if deep:
        ins.append("Deep discounts (40%+) on: " + ", ".join(deep) + ". Large discounts are "
                   "hard to reverse at renewal.")
    return QuoteOutput(lines=rows, list_value=_r(list_total),
                       discount_value=_r(list_total - net_total),
                       blended_discount_pct=_r(blended, 2), arr=_r(arr),
                       first_year_value=_r(fy), total_contract_value=_r(net_total),
                       tax=_r(tax), total_with_tax=_r(net_total + tax),
                       gross_margin_pct=_r(gm, 1) if gm is not None else None,
                       schedule=sched, approval_required=level.approver,
                       approval_reasons=reasons, give_gets=gives, insights=ins)

