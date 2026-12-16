"""Governance, risk and executive tools.

Deterministic, dependency-free Python. The privacy review is a checklist against GDPR and
India's DPDP Act principles, not legal advice; the health score uses published rules of
thumb, not a valuation.

| tool                  | technique                                                         |
|-----------------------|-------------------------------------------------------------------|
| privacy_data_map      | record of processing review: lawful basis, special data, transfers |
| risk_register         | 5x5 likelihood x impact, control-adjusted residual, appetite, ALE  |
| process_mining        | event-log variants, cycle times, bottleneck hand-offs, rework      |
| business_health_score | stage-aware KPI benchmarks, composite grade, investor update draft |
"""

from __future__ import annotations

import datetime as dt
import itertools
import statistics
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Literal

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput
from app.tools.builtin.security import Finding


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


def _today() -> dt.date:
    return datetime.now(UTC).date()


# ======================================================================= privacy data map
LawfulBasis = Literal["consent", "contract", "legal_obligation", "vital_interests",
                      "public_task", "legitimate_interests", "unknown"]

_SPECIAL = {"health", "biometric", "genetic", "racial", "ethnic", "religion", "religious",
            "political", "sexual", "trade union", "criminal"}
_FINANCIAL = {"financial", "bank", "card", "payment", "salary"}
_ID = {"government id", "passport", "aadhaar", "ssn", "national id", "pan", "tax id"}
_ADEQUATE_EU = {"eu", "eea", "uk", "switzerland", "japan", "south korea", "canada",
                "new zealand", "israel", "argentina", "uruguay", "andorra", "faroe islands",
                "guernsey", "isle of man", "jersey", "united kingdom", "korea", "us-dpf",
                "austria", "belgium", "bulgaria", "croatia", "cyprus", "czechia", "denmark",
                "estonia", "finland", "france", "germany", "greece", "hungary", "ireland",
                "italy", "latvia", "lithuania", "luxembourg", "malta", "netherlands",
                "poland", "portugal", "romania", "slovakia", "slovenia", "spain", "sweden",
                "norway", "iceland", "liechtenstein"}


class Activity(ToolInput):
    name: str = Field(min_length=1, max_length=120, description="Processing activity, e.g. "
                                                                "Newsletter, Payroll.")
    data_categories: list[str] = Field(min_length=1, max_length=30,
                                       description="Personal data used, e.g. email, name, "
                                                   "health, location, card, children.")
    data_subjects: str = Field(default="customers", max_length=60,
                               description="Whose data: customers, employees, children, "
                                           "patients...")
    purpose: str = Field(default="", max_length=300, description="Why the data is used.")
    lawful_basis: LawfulBasis = Field(default="unknown", description="Legal basis relied on.")
    retention_days: int | None = Field(default=None, ge=0, le=36_500,
                                       description="How long it is kept; empty if undefined.")
    processors: list[str] = Field(default_factory=list, max_length=30,
                                  description="Vendors that process it (e.g. Mailchimp).")
    processor_agreements: bool | None = Field(default=None,
                                              description="Data processing agreements "
                                                          "signed with all processors.")
    transfer_countries: list[str] = Field(default_factory=list, max_length=30,
                                          description="Countries the data is sent to or "
                                                      "stored in.")
    encrypted: bool | None = Field(default=None, description="Encrypted at rest and in "
                                                             "transit.")
    records: int | None = Field(default=None, ge=0, le=10_000_000_000,
                                description="Approximate number of people affected.")


class PrivacyInput(ToolInput):
    activities: list[Activity] = Field(min_length=1, max_length=200,
                                       description="Processing activities (a record of "
                                                   "processing).")
    jurisdiction: Literal["eu_gdpr", "uk_gdpr", "india_dpdp", "other"] = Field(
        default="eu_gdpr", description="Main privacy law that applies.")


class ActivityReview(ToolOutput):
    name: str
    risk: Literal["low", "medium", "high"]
    sensitive: bool
    findings: int


class PrivacyOutput(ToolOutput):
    score: int
    grade: Literal["A", "B", "C", "D", "F"]
    findings: list[Finding]
    activities: list[ActivityReview]
    processors: list[str]
    countries: list[str]
    dpia_recommended: list[str]
    insights: list[str]


class PrivacyDataMapTool(Tool[PrivacyInput, PrivacyOutput]):
    name = "privacy_data_map"
    description = ("Review a record of processing activities against GDPR / UK GDPR / India "
                   "DPDP principles: lawful basis, special-category and children's data, "
                   "retention, processor agreements, cross-border transfers, encryption and "
                   "when a DPIA is needed. Returns graded findings with fixes. A checklist, "
                   "not legal advice.")
    input_model = PrivacyInput
    output_model = PrivacyOutput
    category = "governance"

    async def run(self, args: PrivacyInput, ctx: ToolContext) -> PrivacyOutput:
        return review_privacy(args)


def _matches(cats: list[str], vocab: set[str]) -> list[str]:
    low = [c.lower() for c in cats]
    return [c for c in low if any(v in c for v in vocab)]


def review_privacy(a: PrivacyInput) -> PrivacyOutput:
    gdpr = a.jurisdiction in ("eu_gdpr", "uk_gdpr")
    india = a.jurisdiction == "india_dpdp"
    findings: list[Finding] = []
    reviews: list[ActivityReview] = []
    dpia: list[str] = []
    penalty = {"critical": 20, "high": 12, "medium": 6, "low": 2}
    total_pen = 0
    for act in a.activities:
        mine: list[Finding] = []

        def add(sev: Literal["critical", "high", "medium", "low", "info"], check: str,
                detail: str, fix: str, _act: Activity = act, _mine: list[Finding] = mine,
                ) -> None:
            _mine.append(Finding(check=f"{_act.name}: {check}", severity=sev, detail=detail,
                                 recommendation=fix))

        special = _matches(act.data_categories, _SPECIAL)
        children = ("child" in act.data_subjects.lower() or "minor" in act.data_subjects.lower()
                    or bool(_matches(act.data_categories, {"child", "minor"})))
        fin = _matches(act.data_categories, _FINANCIAL)
        ids = _matches(act.data_categories, _ID)
        sensitive = bool(special or children or fin or ids)
        if act.lawful_basis == "unknown":
            add("high", "No lawful basis", "No legal basis is recorded for this processing.",
                "Pick and document a basis (consent, contract, legal obligation...) before "
                "processing.")
        if special and act.lawful_basis not in ("consent", "legal_obligation",
                                                "vital_interests"):
            add("high", "Special-category data",
                f"{', '.join(special)} data relies on {act.lawful_basis.replace('_', ' ')}.",
                "Special-category data needs explicit consent or another Article 9 condition; "
                "document it." if gdpr else "Collect explicit, specific consent for "
                "sensitive data.")
        if children:
            add("high", "Children's data", "The activity processes children's data.",
                "Verifiable parental consent is required, and tracking, behavioural "
                "monitoring and targeted ads aimed at children are prohibited."
                if india else "Get parental consent where required (GDPR Art. 8), use "
                "age-appropriate notices and avoid profiling children.")
        if india and act.lawful_basis == "legitimate_interests":
            add("medium", "Basis not recognised under DPDP",
                "The DPDP Act has no general legitimate-interests basis.",
                "Rely on consent, or check whether one of the Act's specific 'legitimate "
                "uses' applies.")
        if act.retention_days is None:
            add("medium", "No retention period", "How long the data is kept is undefined.",
                "Set a retention period tied to the purpose and automate deletion.")
        elif act.retention_days > 365 * 7 and act.lawful_basis != "legal_obligation":
            add("low", "Long retention", f"Kept for {act.retention_days / 365:.0f} years.",
                "Confirm the purpose still needs it; anonymise or delete earlier.")
        if act.processors and act.processor_agreements is not True:
            add("high", "Processor agreements",
                f"{len(act.processors)} processor(s) without confirmed agreements: "
                f"{', '.join(act.processors[:4])}.",
                "Sign data processing agreements (GDPR Art. 28) covering security, "
                "sub-processors and deletion." if gdpr else "Sign contracts that bind "
                "processors to your security and deletion duties.")
        if gdpr:
            outside = [c for c in act.transfer_countries if c.lower() not in _ADEQUATE_EU]
            if outside:
                add("medium", "International transfer",
                    f"Data goes to {', '.join(outside)} without an adequacy decision.",
                    "Use Standard Contractual Clauses plus a transfer impact assessment, or "
                    "check if the recipient is certified under the EU-US Data Privacy "
                    "Framework.")
        elif india and act.transfer_countries:
            add("info", "Cross-border transfer",
                f"Data goes to {', '.join(act.transfer_countries)}.",
                "Allowed unless the government restricts a destination; check the "
                "notified list and any sector rules (e.g. RBI payment data localisation).")
        if sensitive and act.encrypted is not True:
            add("high" if act.encrypted is False else "medium", "Encryption",
                "Sensitive data without confirmed encryption at rest and in transit.",
                "Encrypt at rest and in transit and restrict access by role.")
        large = (act.records or 0) >= 100_000
        if (sensitive and large) or (special and (act.records or 0) >= 10_000) or (
                children and large):
            dpia.append(act.name)
            add("medium", "Impact assessment",
                "Large-scale processing of sensitive data.",
                "Run a data protection impact assessment (DPIA) before changes."
                if not india else "Large-scale sensitive processing may make you a "
                "Significant Data Fiduciary: plan for a DPIA, audits and a DPO.")
        if not act.purpose:
            add("low", "Purpose not stated", "No purpose is recorded.",
                "Record a specific purpose: it limits what the data may be used for.")
        findings.extend(mine)
        pen = sum(penalty.get(f.severity, 0) for f in mine)
        total_pen += pen
        reviews.append(ActivityReview(name=act.name,
                                      risk="high" if pen >= 20 else "medium" if pen >= 6
                                      else "low", sensitive=sensitive, findings=len(mine)))
    score = max(0, round(100 - total_pen / len(a.activities) * 2))
    grade: Literal["A", "B", "C", "D", "F"] = (
        "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 60
        else "D" if score >= 40 else "F")
    procs = sorted({p for act in a.activities for p in act.processors})
    countries = sorted({c for act in a.activities for c in act.transfer_countries})
    high = [f for f in findings if f.severity in ("critical", "high")]
    ins = [f"Privacy posture {grade} ({score}/100) across {len(a.activities)} activities; "
           f"{len(high)} high-severity finding(s)."]
    if high:
        ins.append("Fix first: " + "; ".join(f.check for f in high[:4]) + ".")
    if procs:
        ins.append(f"{len(procs)} processor(s) touch personal data; keep a current list for "
                   "your privacy notice.")
    ins.append("This is a checklist review, not legal advice; confirm material decisions "
               "with a privacy lawyer or DPO.")
    return PrivacyOutput(score=score, grade=grade, findings=findings, activities=reviews,
                         processors=procs, countries=countries, dpia_recommended=dpia,
                         insights=ins)


# ========================================================================== risk register
class Risk(ToolInput):
    id: str = Field(min_length=1, max_length=40, description="Risk id, e.g. R-01.")
    title: str = Field(min_length=1, max_length=200, description="Short description.")
    category: str = Field(default="General", max_length=60,
                          description="Category, e.g. Financial, Operational, Cyber.")
    likelihood: int = Field(ge=1, le=5, description="1 rare, 2 unlikely, 3 possible, 4 likely, "
                                                    "5 almost certain.")
    impact: int = Field(ge=1, le=5, description="1 insignificant, 2 minor, 3 moderate, "
                                                "4 major, 5 severe.")
    control_effectiveness_pct: float = Field(default=0, ge=0, le=100,
                                             description="How much existing controls reduce "
                                                         "the risk, %.")
    owner: str | None = Field(default=None, max_length=80, description="Accountable person.")
    last_reviewed: dt.date | None = Field(default=None, description="Last review date, "
                                                                    "YYYY-MM-DD.")
    loss_if_occurs: float | None = Field(default=None, ge=0, le=1e13,
                                         description="Money lost if it happens, optional.")


class RiskInput(ToolInput):
    risks: list[Risk] = Field(min_length=1, max_length=500, description="Risks to assess.")
    appetite: float = Field(default=9, ge=1, le=25,
                            description="Highest acceptable residual score (1-25).")
    review_days: int = Field(default=90, ge=7, le=730,
                             description="Days after which a review is overdue.")
    as_of: dt.date | None = Field(default=None, description="Assessment date; default today.")


class RiskRow(ToolOutput):
    id: str
    title: str
    category: str
    inherent: int
    residual: float
    rating: Literal["low", "medium", "high", "critical"]
    above_appetite: bool
    expected_annual_loss: float | None
    owner: str | None
    review_overdue: bool
    actions: list[str]


class HeatCell(ToolOutput):
    likelihood: int
    impact: int
    count: int
    ids: list[str]


class CategoryRisk(ToolOutput):
    category: str
    risks: int
    avg_residual: float
    expected_annual_loss: float


class RiskOutput(ToolOutput):
    risks: list[RiskRow]
    heatmap: list[HeatCell]
    categories: list[CategoryRisk]
    above_appetite: int
    total_expected_loss: float
    insights: list[str]


class RiskRegisterTool(Tool[RiskInput, RiskOutput]):
    name = "risk_register"
    description = ("Assess an enterprise risk register: inherent and control-adjusted "
                   "residual scores on a 5x5 likelihood x impact matrix, ratings, risks over "
                   "appetite, expected annual loss, missing owners and overdue reviews, a "
                   "heat map and a category roll-up.")
    input_model = RiskInput
    output_model = RiskOutput
    category = "governance"

    async def run(self, args: RiskInput, ctx: ToolContext) -> RiskOutput:
        return assess_risks(args)


_PROB = {1: 0.05, 2: 0.15, 3: 0.35, 4: 0.65, 5: 0.9}


def _rating(score: float) -> Literal["low", "medium", "high", "critical"]:
    return ("critical" if score >= 17 else "high" if score >= 10 else "medium" if score >= 5
            else "low")


def assess_risks(a: RiskInput) -> RiskOutput:
    today = a.as_of or _today()
    rows: list[RiskRow] = []
    cells: dict[tuple[int, int], list[str]] = defaultdict(list)
    for rk in a.risks:
        inherent = rk.likelihood * rk.impact
        residual = inherent * (1 - rk.control_effectiveness_pct / 100)
        ale = (rk.loss_if_occurs * _PROB[rk.likelihood] * (1 - rk.control_effectiveness_pct
                                                            / 100)
               if rk.loss_if_occurs is not None else None)
        overdue = (rk.last_reviewed is None or (today - rk.last_reviewed).days > a.review_days)
        above = residual > a.appetite + 1e-9
        acts: list[str] = []
        if above:
            acts.append("Above appetite: add or strengthen controls, transfer (insure) or "
                        "avoid the activity.")
        if rk.control_effectiveness_pct < 30 and inherent >= 10:
            acts.append("Weak controls on a high inherent risk: test existing controls.")
        if not rk.owner:
            acts.append("Assign an owner.")
        if overdue:
            acts.append("Review overdue.")
        cells[(rk.likelihood, rk.impact)].append(rk.id)
        rows.append(RiskRow(id=rk.id, title=rk.title, category=rk.category, inherent=inherent,
                            residual=_r(residual, 1), rating=_rating(residual),
                            above_appetite=above,
                            expected_annual_loss=_r(ale) if ale is not None else None,
                            owner=rk.owner, review_overdue=overdue, actions=acts))
    rows.sort(key=lambda r: (-r.residual, -r.inherent, r.id))
    heat = [HeatCell(likelihood=lk, impact=im, count=len(cells.get((lk, im), [])),
                     ids=cells.get((lk, im), [])) for lk in range(5, 0, -1)
            for im in range(1, 6)]
    cats: dict[str, list[RiskRow]] = defaultdict(list)
    for r in rows:
        cats[r.category].append(r)
    cat_rows = sorted((CategoryRisk(category=c, risks=len(v),
                                    avg_residual=_r(statistics.mean(x.residual for x in v), 1),
                                    expected_annual_loss=_r(sum(x.expected_annual_loss or 0
                                                                for x in v)))
                       for c, v in cats.items()), key=lambda c: -c.avg_residual)
    above_n = sum(r.above_appetite for r in rows)
    total_ale = sum(r.expected_annual_loss or 0 for r in rows)
    ins = [f"{len(rows)} risk(s); {above_n} above the appetite of {a.appetite:g}. Top: "
           f"{rows[0].id} {rows[0].title} (residual {rows[0].residual:g})."]
    crit = [r.id for r in rows if r.rating == "critical"]
    if crit:
        ins.append("Critical residual risks: " + ", ".join(crit[:6]) + ". Escalate to the "
                   "board or leadership.")
    no_owner = sum(1 for r in rows if not r.owner)
    overdue_n = sum(1 for r in rows if r.review_overdue)
    if no_owner or overdue_n:
        ins.append(f"{no_owner} risk(s) without an owner, {overdue_n} with overdue reviews.")
    if total_ale:
        ins.append(f"Expected annual loss {total_ale:,.0f} across risks with a loss estimate "
                   "(probability-weighted, after controls).")
    return RiskOutput(risks=rows, heatmap=heat, categories=cat_rows, above_appetite=above_n,
                      total_expected_loss=_r(total_ale), insights=ins)


# ========================================================================= process mining
class Event(ToolInput):
    case_id: str = Field(min_length=1, max_length=80, description="Case, order or ticket id.")
    activity: str = Field(min_length=1, max_length=120, description="Step name.")
    timestamp: datetime = Field(description="When the step happened (ISO 8601).")
    resource: str | None = Field(default=None, max_length=80,
                                 description="Person or team who did it, optional.")


class ProcessInput(ToolInput):
    events: list[Event] = Field(min_length=2, max_length=20_000,
                                description="Event log: one row per step per case.")
    top_variants: int = Field(default=8, ge=1, le=50, description="Variants to list.")


class Variant(ToolOutput):
    path: list[str]
    cases: int
    share_pct: float
    avg_hours: float


class Transition(ToolOutput):
    source: str
    target: str
    count: int
    avg_wait_hours: float
    median_wait_hours: float
    total_wait_hours: float


class ActivityStat(ToolOutput):
    activity: str
    events: int
    cases: int
    rework_cases: int


class ProcessOutput(ToolOutput):
    cases: int
    events: int
    activities: int
    variants_total: int
    variants: list[Variant]
    median_cycle_hours: float
    p90_cycle_hours: float
    avg_cycle_hours: float
    transitions: list[Transition]
    bottleneck: Transition | None
    activity_stats: list[ActivityStat]
    rework_rate_pct: float
    start_activities: dict[str, int]
    end_activities: dict[str, int]
    resources: dict[str, int]
    insights: list[str]


class ProcessMiningTool(Tool[ProcessInput, ProcessOutput]):
    name = "process_mining"
    description = ("Mine an event log (case id, activity, timestamp) to see how a process "
                   "really runs: the most common paths (variants), cycle times (median, p90), "
                   "the hand-off with the most waiting (bottleneck), rework loops, start and "
                   "end points and workload per person. Works for orders, tickets, invoices "
                   "or approvals.")
    input_model = ProcessInput
    output_model = ProcessOutput
    category = "governance"

    async def run(self, args: ProcessInput, ctx: ToolContext) -> ProcessOutput:
        return mine_process(args)


def _hours(a: datetime, b: datetime) -> float:
    def aware(t: datetime) -> datetime:
        return t if t.tzinfo else t.replace(tzinfo=UTC)
    return (aware(b) - aware(a)).total_seconds() / 3600


def _pct(vals: list[float], q: float) -> float:
    s = sorted(vals)
    k = (len(s) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def mine_process(a: ProcessInput) -> ProcessOutput:
    cases: dict[str, list[Event]] = defaultdict(list)
    for e in a.events:
        cases[e.case_id].append(e)
    if all(len(v) < 2 for v in cases.values()):
        raise ToolError("Every case has a single event: need at least two steps per case.",
                        code="invalid_arguments")
    traces: dict[str, list[Event]] = {
        k: sorted(v, key=lambda e: (e.timestamp.timestamp() if e.timestamp.tzinfo
                                    else e.timestamp.replace(tzinfo=UTC).timestamp()))
        for k, v in cases.items()}
    durations = {k: _hours(t[0].timestamp, t[-1].timestamp) for k, t in traces.items()}
    var: dict[tuple[str, ...], list[str]] = defaultdict(list)
    waits: dict[tuple[str, str], list[float]] = defaultdict(list)
    act_events: Counter[str] = Counter()
    act_cases: dict[str, set[str]] = defaultdict(set)
    rework_by: dict[str, set[str]] = defaultdict(set)
    rework_cases: set[str] = set()
    for k, t in traces.items():
        path = tuple(e.activity for e in t)
        var[path].append(k)
        seen: Counter[str] = Counter()
        for e in t:
            act_events[e.activity] += 1
            act_cases[e.activity].add(k)
            seen[e.activity] += 1
            if seen[e.activity] == 2:
                rework_by[e.activity].add(k)
                rework_cases.add(k)
        for x, y in itertools.pairwise(t):
            waits[(x.activity, y.activity)].append(max(0.0, _hours(x.timestamp, y.timestamp)))
    n = len(traces)
    variants = sorted(
        (Variant(path=list(p), cases=len(ids), share_pct=_r(len(ids) / n * 100, 1),
                 avg_hours=_r(statistics.mean(durations[i] for i in ids), 2))
         for p, ids in var.items()), key=lambda v: (-v.cases, v.avg_hours))
    trans = sorted((Transition(source=s, target=t_, count=len(w),
                               avg_wait_hours=_r(statistics.mean(w), 2),
                               median_wait_hours=_r(statistics.median(w), 2),
                               total_wait_hours=_r(sum(w), 2))
                    for (s, t_), w in waits.items()), key=lambda t: -t.total_wait_hours)
    bottleneck = trans[0] if trans else None
    durs = list(durations.values())
    stats = sorted((ActivityStat(activity=act, events=c, cases=len(act_cases[act]),
                                 rework_cases=len(rework_by.get(act, set())))
                    for act, c in act_events.items()), key=lambda s: -s.events)
    starts = Counter(t[0].activity for t in traces.values())
    ends = Counter(t[-1].activity for t in traces.values())
    res = Counter(e.resource for e in a.events if e.resource)
    rework = len(rework_cases) / n * 100
    top = variants[0]
    ins = [f"{n} case(s) follow {len(variants)} distinct path(s); the most common "
           f"({top.share_pct:.0f}% of cases) is {' > '.join(top.path)}.",
           f"Median cycle time {statistics.median(durs):.1f} h; the slowest 10% take over "
           f"{_pct(durs, 0.9):.1f} h."]
    if bottleneck:
        ins.append(f"Biggest bottleneck: waiting between {bottleneck.source} and "
                   f"{bottleneck.target} (avg {bottleneck.avg_wait_hours:.1f} h over "
                   f"{bottleneck.count} hand-offs, {bottleneck.total_wait_hours:,.0f} h in "
                   "total).")
    if rework_cases:
        worst = max(rework_by.items(), key=lambda kv: len(kv[1]))
        ins.append(f"{rework:.0f}% of cases repeat a step; '{worst[0]}' is repeated most "
                   f"({len(worst[1])} case(s)). Rework usually signals missing information "
                   "up front.")
    if len(variants) > max(5, n / 3):
        ins.append("Many unique paths: the process is not standardised. Agree a happy path "
                   "and handle exceptions explicitly.")
    if res:
        busiest, cnt = res.most_common(1)[0]
        if len(res) > 1 and cnt / sum(res.values()) >= 0.4:
            ins.append(f"{busiest} handles {cnt / sum(res.values()) * 100:.0f}% of steps: a "
                       "single point of failure.")
    return ProcessOutput(cases=n, events=len(a.events), activities=len(act_events),
                         variants_total=len(variants), variants=variants[:a.top_variants],
                         median_cycle_hours=_r(statistics.median(durs), 2),
                         p90_cycle_hours=_r(_pct(durs, 0.9), 2),
                         avg_cycle_hours=_r(statistics.mean(durs), 2),
                         transitions=trans[:30], bottleneck=bottleneck,
                         activity_stats=stats, rework_rate_pct=_r(rework, 1),
                         start_activities=dict(starts.most_common(10)),
                         end_activities=dict(ends.most_common(10)),
                         resources=dict(res.most_common(15)), insights=ins)


# ==================================================================== business health
Stage = Literal["pre_seed", "seed", "series_a", "series_b", "growth"]
Model = Literal["saas", "marketplace", "ecommerce", "services"]

# metric: (label, dimension, higher_is_better, weight)
_METRICS: dict[str, tuple[str, str, bool, float]] = {
    "revenue_growth_pct": ("Revenue growth (YoY)", "Growth", True, 1.5),
    "gross_margin_pct": ("Gross margin", "Efficiency", True, 1.0),
    "burn_multiple": ("Burn multiple", "Efficiency", False, 1.25),
    "cac_payback_months": ("CAC payback", "Efficiency", False, 1.0),
    "ltv_to_cac": ("LTV : CAC", "Efficiency", True, 0.75),
    "rule_of_40": ("Rule of 40", "Efficiency", True, 1.0),
    "net_revenue_retention_pct": ("Net revenue retention", "Retention", True, 1.25),
    "monthly_churn_pct": ("Monthly logo churn", "Retention", False, 1.0),
    "runway_months": ("Runway", "Resilience", True, 1.5),
}
_GROWTH: dict[str, tuple[float, float]] = {"pre_seed": (30, 200), "seed": (30, 200),
                                           "series_a": (40, 150), "series_b": (30, 100),
                                           "growth": (15, 50)}
_MARGIN: dict[str, tuple[float, float]] = {"saas": (55, 80), "marketplace": (40, 70),
                                           "ecommerce": (25, 55), "services": (20, 50)}
_ACTIONS: dict[str, str] = {
    "revenue_growth_pct": "Growth is below stage norms: focus on one channel that converts "
                          "and tighten ICP targeting.",
    "gross_margin_pct": "Gross margin is thin: review pricing, hosting or COGS, and "
                        "service-heavy onboarding.",
    "burn_multiple": "Burn multiple is high: each new dollar of ARR costs too much. Cut "
                     "low-return spend before raising.",
    "cac_payback_months": "CAC payback is long: improve conversion, raise prices or shift to "
                          "cheaper channels.",
    "ltv_to_cac": "LTV : CAC is weak: reduce churn or acquisition cost before scaling spend.",
    "rule_of_40": "Below the Rule of 40: balance growth and profitability.",
    "net_revenue_retention_pct": "NRR is low: invest in onboarding, expansion paths and "
                                 "customer success.",
    "monthly_churn_pct": "Churn is high: run churn interviews and fix the top reason first.",
    "runway_months": "Runway is short: start fundraising or cut burn now; raising takes "
                     "6+ months.",
}


class HealthInput(ToolInput):
    company_name: str = Field(default="The company", max_length=120,
                              description="Company name for the investor update.")
    period: str = Field(default="this quarter", max_length=60,
                        description="Period label, e.g. Q3 2026.")
    stage: Stage = Field(description="Funding stage.")
    business_model: Model = Field(default="saas", description="Business model.")
    revenue_growth_pct: float | None = Field(default=None, ge=-100, le=10_000,
                                             description="Year-on-year revenue growth, %.")
    gross_margin_pct: float | None = Field(default=None, ge=-500, le=100,
                                           description="Gross margin, %.")
    burn_multiple: float | None = Field(default=None, ge=0, le=100,
                                        description="Net burn / net new ARR (0 if "
                                                    "profitable).")
    cac_payback_months: float | None = Field(default=None, ge=0, le=240,
                                             description="Months to recover CAC from gross "
                                                         "margin.")
    ltv_to_cac: float | None = Field(default=None, ge=0, le=100, description="LTV / CAC.")
    ebitda_margin_pct: float | None = Field(default=None, ge=-1000, le=100,
                                            description="EBITDA (or FCF) margin, %, used for "
                                                        "the Rule of 40.")
    net_revenue_retention_pct: float | None = Field(default=None, ge=0, le=500,
                                                    description="Net revenue retention, %.")
    monthly_churn_pct: float | None = Field(default=None, ge=0, le=100,
                                            description="Monthly customer churn, %.")
    runway_months: float | None = Field(default=None, ge=0, le=600,
                                        description="Months of cash at current burn.")
    highlights: list[str] = Field(default_factory=list, max_length=10,
                                  description="Wins to put in the investor update.")
    lowlights: list[str] = Field(default_factory=list, max_length=10,
                                 description="Setbacks to put in the investor update.")
    asks: list[str] = Field(default_factory=list, max_length=10,
                            description="Help to ask investors for.")

    @model_validator(mode="after")
    def _enough(self) -> HealthInput:
        given = [k for k in _METRICS if k != "rule_of_40" and getattr(self, k) is not None]
        if len(given) < 3:
            raise ValueError("give at least three metrics")
        return self


class MetricScore(ToolOutput):
    metric: str
    label: str
    dimension: str
    value: float
    score: int
    status: Literal["good", "watch", "risk"]
    benchmark: str


class DimensionScore(ToolOutput):
    dimension: str
    score: int


class HealthOutput(ToolOutput):
    score: int
    grade: Literal["A", "B", "C", "D", "F"]
    metrics: list[MetricScore]
    dimensions: list[DimensionScore]
    strengths: list[str]
    red_flags: list[str]
    actions: list[str]
    investor_update: str
    insights: list[str]


class BusinessHealthTool(Tool[HealthInput, HealthOutput]):
    name = "business_health_score"
    description = ("Score a company's health against stage- and model-aware benchmarks "
                   "(growth, gross margin, burn multiple, CAC payback, LTV:CAC, Rule of 40, "
                   "NRR, churn, runway): per-metric and per-dimension scores, an overall "
                   "grade, red flags with actions, and a ready-to-edit investor update in "
                   "Markdown. Needs at least three metrics.")
    input_model = HealthInput
    output_model = HealthOutput
    category = "governance"

    async def run(self, args: HealthInput, ctx: ToolContext) -> HealthOutput:
        return score_health(args)


def _bench(metric: str, a: HealthInput) -> tuple[float, float]:
    """(poor, great) for the metric; poor scores 25, great scores 100."""
    early = a.stage in ("pre_seed", "seed")
    return {
        "revenue_growth_pct": _GROWTH[a.stage],
        "gross_margin_pct": _MARGIN[a.business_model],
        "burn_multiple": (4.0, 1.5) if early else (3.0, 1.0),
        "cac_payback_months": (24.0, 6.0),
        "ltv_to_cac": (1.0, 4.0),
        "rule_of_40": (10.0, 50.0),
        "net_revenue_retention_pct": (90.0, 120.0),
        "monthly_churn_pct": (5.0, 1.0) if a.business_model != "ecommerce" else (10.0, 3.0),
        "runway_months": (6.0, 24.0),
    }[metric]


def score_health(a: HealthInput) -> HealthOutput:
    values: dict[str, float] = {k: v for k in _METRICS
                                if (v := getattr(a, k, None)) is not None}
    if a.revenue_growth_pct is not None and a.ebitda_margin_pct is not None:
        values["rule_of_40"] = a.revenue_growth_pct + a.ebitda_margin_pct
    rows: list[MetricScore] = []
    for k, v in values.items():
        label, dim, higher, _ = _METRICS[k]
        poor, great = _bench(k, a)
        frac = (v - poor) / (great - poor)
        score = round(max(0.0, min(100.0, 25 + 75 * frac)))
        status: Literal["good", "watch", "risk"] = (
            "good" if score >= 75 else "watch" if score >= 45 else "risk")
        unit = "x" if k in ("burn_multiple", "ltv_to_cac") else (
            " months" if k in ("cac_payback_months", "runway_months") else "%")
        bench = (f"great {'≥' if higher else '≤'} {great:g}{unit}, poor "
                 f"{'≤' if higher else '≥'} {poor:g}{unit}")
        rows.append(MetricScore(metric=k, label=label, dimension=dim, value=_r(v, 2),
                                score=score, status=status, benchmark=bench))
    weights = {k: _METRICS[k][3] for k in values}
    overall = round(sum(r.score * weights[r.metric] for r in rows) / sum(weights.values()))
    grade: Literal["A", "B", "C", "D", "F"] = (
        "A" if overall >= 85 else "B" if overall >= 70 else "C" if overall >= 55
        else "D" if overall >= 40 else "F")
    dims: dict[str, list[MetricScore]] = defaultdict(list)
    for r in rows:
        dims[r.dimension].append(r)
    dim_rows = [DimensionScore(dimension=d, score=round(statistics.mean(x.score for x in v)))
                for d, v in dims.items()]
    strengths = [f"{r.label} {_fmt(r)}" for r in sorted(rows, key=lambda r: -r.score)
                 if r.status == "good"]
    flags = [f"{r.label} {_fmt(r)}" for r in sorted(rows, key=lambda r: r.score)
             if r.status == "risk"]
    actions = [_ACTIONS[r.metric] for r in sorted(rows, key=lambda r: r.score)
               if r.status != "good"][:4]
    if (a.runway_months is not None and a.runway_months < 9
            and _ACTIONS["runway_months"] not in actions):
        actions.insert(0, _ACTIONS["runway_months"])
    update = _investor_update(a, rows)
    ins = [f"Health grade {grade} ({overall}/100) for a {a.stage.replace('_', ' ')} "
           f"{a.business_model} business, from {len(rows)} metric(s)."]
    if flags:
        ins.append("Red flags: " + "; ".join(flags[:3]) + ".")
    if len(rows) < 5:
        ins.append("Few metrics given: add more for a more reliable grade.")
    ins.append("Benchmarks are rules of thumb for venture-style companies; adjust for your "
               "market and capital strategy.")
    return HealthOutput(score=overall, grade=grade, metrics=rows, dimensions=dim_rows,
                        strengths=strengths, red_flags=flags, actions=actions,
                        investor_update=update, insights=ins)


def _fmt(r: MetricScore) -> str:
    if r.metric in ("burn_multiple", "ltv_to_cac"):
        return f"{r.value:g}x"
    if r.metric in ("cac_payback_months", "runway_months"):
        return f"{r.value:g} months"
    return f"{r.value:g}%"


def _investor_update(a: HealthInput, rows: list[MetricScore]) -> str:
    lines = [f"# {a.company_name}: investor update, {a.period}", "", "## Key metrics", ""]
    lines += [f"- **{r.label}:** {_fmt(r)}" for r in rows]
    hl = a.highlights or [f"{r.label} at {_fmt(r)}" for r in rows if r.status == "good"][:3]
    ll = a.lowlights or [f"{r.label} at {_fmt(r)}" for r in rows if r.status == "risk"][:3]
    lines += ["", "## Highlights", ""] + [f"- {h}" for h in hl or ["(add your wins)"]]
    lines += ["", "## Lowlights", ""] + [f"- {x}" for x in ll or ["(add setbacks honestly)"]]
    focus = [_ACTIONS[r.metric] for r in sorted(rows, key=lambda r: r.score)
             if r.status != "good"][:2]
    lines += ["", "## Focus next period", ""] + [f"- {f}" for f in focus or
                                                 ["Keep executing on the current plan."]]
    lines += ["", "## Asks", ""] + [f"- {x}" for x in a.asks or
                                    ["Introductions to potential customers or hires."]]
    lines += ["", "Thank you for your support.", ""]
    return "\n".join(lines)
