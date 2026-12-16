"""Sales and customer tools.

Deterministic, dependency-free Python. Scoring models are transparent weighted heuristics, so
every score comes with the reasons behind it; they are a starting point to calibrate against
your own win/churn history, not a trained black box.

| tool                       | technique                                                    |
|----------------------------|--------------------------------------------------------------|
| lead_scoring               | fit + intent points with recency decay, A-D grades, MQL flag  |
| churn_risk                 | logistic risk score from usage, seats, tickets, NPS, billing  |
| cohort_retention           | retention matrix, weighted curve, power-law tail, lifetime/LTV|
| commission_calculator      | tiered (accelerator) commission bands with an optional cap    |
| nps_analyzer               | NPS with 95% CI, segment NPS, keyword themes and drivers      |
| marketing_budget_allocator | diminishing-returns curves, greedy marginal-CPA allocation    |
"""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter, defaultdict
from typing import Literal

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolInput, ToolOutput


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


# ============================================================================ lead scoring
Seniority = Literal["c_level", "vp", "director", "manager", "individual", "unknown"]
_SENIORITY_PTS: dict[str, float] = {"c_level": 15, "vp": 13, "director": 11, "manager": 7,
                                    "individual": 3, "unknown": 0}


class Lead(ToolInput):
    id: str = Field(min_length=1, max_length=80, description="Lead id, name or email.")
    company_size: int | None = Field(default=None, ge=1, le=10_000_000,
                                     description="Employees at the lead's company.")
    industry: str | None = Field(default=None, max_length=80, description="Industry.")
    seniority: Seniority = Field(default="unknown", description="Contact's seniority.")
    budget_confirmed: bool = Field(default=False, description="Budget confirmed by the lead.")
    demo_requested: bool = Field(default=False, description="Asked for a demo or a call.")
    pricing_page_views: int = Field(default=0, ge=0, le=100_000,
                                    description="Pricing-page views in the last 30 days.")
    website_visits_30d: int = Field(default=0, ge=0, le=100_000,
                                    description="Website sessions in the last 30 days.")
    email_engagement_pct: float = Field(default=0, ge=0, le=100,
                                        description="Share of marketing emails opened or "
                                                    "clicked, %.")
    days_since_last_activity: int | None = Field(default=None, ge=0, le=10_000,
                                                 description="Days since the lead last did "
                                                             "anything.")


class LeadScoringInput(ToolInput):
    leads: list[Lead] = Field(min_length=1, max_length=5000, description="Leads to score.")
    ideal_company_size_min: int = Field(default=20, ge=1,
                                        description="Smallest company size in your ideal "
                                                    "customer profile.")
    ideal_company_size_max: int = Field(default=1000, ge=1,
                                        description="Largest company size in your ideal "
                                                    "customer profile.")
    target_industries: list[str] = Field(default_factory=list, max_length=50,
                                         description="Industries in your ideal customer "
                                                     "profile (case-insensitive).")
    mql_threshold: float = Field(default=60, ge=1, le=100,
                                 description="Score at or above which a lead is "
                                             "marketing-qualified.")

    @model_validator(mode="after")
    def _range(self) -> LeadScoringInput:
        if self.ideal_company_size_min > self.ideal_company_size_max:
            raise ValueError("ideal_company_size_min must not exceed ideal_company_size_max")
        return self


class ScoredLead(ToolOutput):
    id: str
    score: float
    fit: float
    intent: float
    grade: Literal["A", "B", "C", "D"]
    is_mql: bool
    reasons: list[str]
    next_action: str


class LeadScoringOutput(ToolOutput):
    leads: list[ScoredLead]
    grade_counts: dict[str, int]
    mql_count: int
    average_score: float
    insights: list[str]


class LeadScoringTool(Tool[LeadScoringInput, LeadScoringOutput]):
    name = "lead_scoring"
    description = ("Score and grade sales leads (A-D) on fit with your ideal customer profile "
                   "(company size, industry, seniority) and buying intent (demo request, "
                   "budget, pricing-page views, visits, email engagement, recency). Explains "
                   "each score and suggests the next action.")
    input_model = LeadScoringInput
    output_model = LeadScoringOutput
    category = "sales"

    async def run(self, args: LeadScoringInput, ctx: ToolContext) -> LeadScoringOutput:
        return score_leads(args)


def score_leads(a: LeadScoringInput) -> LeadScoringOutput:
    targets = {t.strip().lower() for t in a.target_industries if t.strip()}
    lo, hi = a.ideal_company_size_min, a.ideal_company_size_max
    scored: list[ScoredLead] = []
    for lead in a.leads:
        reasons: list[tuple[float, str]] = []
        fit = 0.0
        if lead.company_size is not None:
            if lo <= lead.company_size <= hi:
                fit += 20
                reasons.append((20, "company size in your ideal range"))
            elif lo / 2 <= lead.company_size <= hi * 2:
                fit += 8
                reasons.append((8, "company size near your ideal range"))
        if targets:
            if lead.industry and lead.industry.strip().lower() in targets:
                fit += 15
                reasons.append((15, f"target industry ({lead.industry})"))
        elif lead.industry:
            fit += 7.5  # no target list: industry is known but cannot be judged
        pts = _SENIORITY_PTS[lead.seniority]
        fit += pts
        if pts >= 11:
            reasons.append((pts, f"decision-maker ({lead.seniority.replace('_', '-')})"))

        intent = 0.0
        if lead.demo_requested:
            intent += 18
            reasons.append((18, "requested a demo"))
        if lead.budget_confirmed:
            intent += 10
            reasons.append((10, "budget confirmed"))
        pv = min(lead.pricing_page_views, 3) * 3
        intent += pv
        if pv:
            reasons.append((pv, f"{lead.pricing_page_views} pricing-page view(s)"))
        intent += min(lead.website_visits_30d, 10) * 0.5
        intent += lead.email_engagement_pct * 0.08
        decay = 1.0
        if lead.days_since_last_activity is not None:
            if lead.days_since_last_activity > 90:
                decay = 0.2
            elif lead.days_since_last_activity > 30:
                decay = 0.5
        if decay < 1:
            reasons.append((-intent * (1 - decay),
                            f"inactive for {lead.days_since_last_activity} days"))
            intent *= decay

        score = _r(min(100.0, fit + intent), 1)
        grade: Literal["A", "B", "C", "D"] = (
            "A" if score >= 80 else "B" if score >= 60 else "C" if score >= 40 else "D")
        if lead.demo_requested and score >= a.mql_threshold:
            action = "Book the demo within 24 hours; hand to sales now."
        elif score >= a.mql_threshold:
            action = "Hand to sales for a discovery call this week."
        elif fit >= 30 and intent < 15:
            action = "Good fit, low intent: enrol in a nurture sequence with a case study."
        elif intent >= 25 and fit < 20:
            action = "High interest but poor fit: qualify size and budget before investing time."
        elif decay < 1:
            action = "Re-engagement email; archive if there is no response in 2 weeks."
        else:
            action = "Keep in automated nurture."
        reasons.sort(key=lambda r: -abs(r[0]))
        scored.append(ScoredLead(
            id=lead.id, score=score, fit=_r(fit, 1), intent=_r(intent, 1), grade=grade,
            is_mql=score >= a.mql_threshold, reasons=[r[1] for r in reasons[:4]],
            next_action=action))

    scored.sort(key=lambda s: -s.score)
    counts = Counter(s.grade for s in scored)
    grade_counts = {g: counts[g] for g in ("A", "B", "C", "D")}
    mql = sum(s.is_mql for s in scored)
    avg = sum(s.score for s in scored) / len(scored)
    insights = [f"{mql} of {len(scored)} leads are marketing-qualified (score ≥ "
                f"{a.mql_threshold:g})."]
    if grade_counts["A"]:
        insights.append(f"Call the {grade_counts['A']} A-grade lead(s) first: "
                        + ", ".join(s.id for s in scored if s.grade == "A")[:200] + ".")
    if not targets:
        insights.append("No target industries given, so industry counted as neutral. Add "
                        "them to sharpen the fit score.")
    stale = sum(1 for lead in a.leads if (lead.days_since_last_activity or 0) > 30)
    if stale:
        insights.append(f"{stale} lead(s) have been inactive for more than 30 days; their "
                        "intent points were discounted.")
    insights.append("Weights are a transparent starting point. Compare grades with your "
                    "closed-won deals each quarter and adjust.")
    return LeadScoringOutput(leads=scored, grade_counts=grade_counts, mql_count=mql,
                             average_score=_r(avg, 1), insights=insights)


# ============================================================================== churn risk
class Account(ToolInput):
    id: str = Field(min_length=1, max_length=80, description="Customer/account id or name.")
    mrr: float = Field(ge=0, le=1e9, description="Monthly recurring revenue of the account.")
    logins_last_30d: int = Field(ge=0, le=10_000_000,
                                 description="Logins or active sessions in the last 30 days.")
    logins_prev_30d: int = Field(ge=0, le=10_000_000,
                                 description="Logins or active sessions in the 30 days before "
                                             "that.")
    seats_purchased: int | None = Field(default=None, ge=1, le=10_000_000,
                                        description="Seats or licences paid for.")
    seats_active: int | None = Field(default=None, ge=0, le=10_000_000,
                                     description="Seats actually used in the last 30 days.")
    support_tickets_90d: int = Field(default=0, ge=0, le=100_000,
                                     description="Support tickets in the last 90 days.")
    nps_score: int | None = Field(default=None, ge=0, le=10,
                                  description="Latest NPS answer (0-10) from the account.")
    payment_failures_90d: int = Field(default=0, ge=0, le=1000,
                                      description="Failed payments in the last 90 days.")
    tenure_months: int = Field(default=12, ge=0, le=1200,
                               description="Months since the account became a customer.")
    days_to_renewal: int | None = Field(default=None, ge=0, le=3650,
                                        description="Days until the contract renews.")


class ChurnInput(ToolInput):
    accounts: list[Account] = Field(min_length=1, max_length=5000,
                                    description="Accounts to score.")


class AccountRisk(ToolOutput):
    id: str
    risk_pct: float
    level: Literal["high", "medium", "low"]
    mrr: float
    expected_arr_loss: float
    renewal_soon: bool
    drivers: list[str]
    playbook: str


class ChurnOutput(ToolOutput):
    accounts: list[AccountRisk]
    level_counts: dict[str, int]
    total_arr: float
    expected_arr_loss: float
    arr_at_high_risk: float
    insights: list[str]


class ChurnRiskTool(Tool[ChurnInput, ChurnOutput]):
    name = "churn_risk"
    description = ("Score customer accounts for churn risk from usage trend, seat "
                   "utilisation, support tickets, NPS, failed payments and tenure. Returns a "
                   "risk %, the drivers, expected ARR loss and a save playbook, ranked by "
                   "revenue at risk and renewal date.")
    input_model = ChurnInput
    output_model = ChurnOutput
    category = "sales"

    async def run(self, args: ChurnInput, ctx: ToolContext) -> ChurnOutput:
        return score_churn(args)


_PLAYBOOK = {
    "usage": "Run a usage review: find the champion, re-train the team and agree success "
             "metrics.",
    "seats": "Offer a seat right-size or an adoption workshop before they cut the contract.",
    "tickets": "Escalate open tickets to a senior engineer and follow up personally.",
    "nps": "Call the detractor: listen, log the root cause, close the loop in writing.",
    "billing": "Fix billing first: update the card or offer invoicing; dunning is not a "
               "retention plan.",
    "tenure": "New customer: check onboarding completion and the first value milestone.",
}


def score_churn(a: ChurnInput) -> ChurnOutput:
    out: list[tuple[float, AccountRisk]] = []
    for acc in a.accounts:
        factors: list[tuple[float, str, str]] = []  # (log-odds, driver text, playbook key)
        if acc.logins_prev_30d == 0 and acc.logins_last_30d == 0:
            factors.append((1.6, "no logins in 60 days", "usage"))
        elif acc.logins_prev_30d > 0:
            drop = (acc.logins_prev_30d - acc.logins_last_30d) / acc.logins_prev_30d
            if drop > 0.05:
                factors.append((2.2 * min(drop, 1.0), f"usage down {drop * 100:.0f}% month on "
                                                       "month", "usage"))
            elif drop < -0.1:
                factors.append((-0.4, "usage growing", "usage"))
        if acc.seats_purchased and acc.seats_active is not None:
            util = acc.seats_active / acc.seats_purchased
            if util < 0.8:
                factors.append((1.8 * (0.8 - util) / 0.8,
                                f"only {util * 100:.0f}% of seats in use", "seats"))
        if acc.support_tickets_90d >= 3:
            factors.append((0.25 * min(acc.support_tickets_90d, 8),
                            f"{acc.support_tickets_90d} support tickets in 90 days", "tickets"))
        if acc.nps_score is not None:
            if acc.nps_score <= 6:
                factors.append((1.0 + (6 - acc.nps_score) * 0.1,
                                f"detractor (NPS answer {acc.nps_score})", "nps"))
            elif acc.nps_score >= 9:
                factors.append((-0.6, "promoter", "nps"))
        if acc.payment_failures_90d:
            factors.append((0.8 * min(acc.payment_failures_90d, 3),
                            f"{acc.payment_failures_90d} failed payment(s)", "billing"))
        if acc.tenure_months < 6:
            factors.append((0.5, f"new customer ({acc.tenure_months} months)", "tenure"))
        elif acc.tenure_months > 24:
            factors.append((-0.3, "long-tenured", "tenure"))

        z = -2.2 + sum(f[0] for f in factors)
        risk = 1 / (1 + math.exp(-z))
        level: Literal["high", "medium", "low"] = (
            "high" if risk >= 0.6 else "medium" if risk >= 0.35 else "low")
        soon = acc.days_to_renewal is not None and acc.days_to_renewal <= 60
        bad = sorted((f for f in factors if f[0] > 0), key=lambda f: -f[0])
        playbook = (_PLAYBOOK[bad[0][2]] if bad and level != "low"
                    else "Healthy: look for expansion or a referral.")
        if soon and level != "low":
            playbook = f"Renewal in {acc.days_to_renewal} days. " + playbook
        priority = risk * acc.mrr * (1.5 if soon else 1.0)
        out.append((priority, AccountRisk(
            id=acc.id, risk_pct=_r(risk * 100, 1), level=level, mrr=_r(acc.mrr),
            expected_arr_loss=_r(risk * acc.mrr * 12), renewal_soon=soon,
            drivers=[f[1] for f in bad[:3]] or ["no risk signals"], playbook=playbook)))

    out.sort(key=lambda p: -p[0])
    accounts = [p[1] for p in out]
    counts = Counter(x.level for x in accounts)
    level_counts = {k: counts.get(k, 0) for k in ("high", "medium", "low")}
    total_arr = sum(x.mrr for x in accounts) * 12
    loss = sum(x.expected_arr_loss for x in accounts)
    high_arr = sum(x.mrr * 12 for x in accounts if x.level == "high")
    insights = [f"Expected ARR loss is {loss:,.0f} ({loss / total_arr * 100:.1f}% of "
                f"{total_arr:,.0f})." if total_arr else "No recurring revenue entered."]
    if level_counts["high"]:
        insights.append(f"{level_counts['high']} high-risk account(s) carry {high_arr:,.0f} "
                        "ARR. Start with the top of the list; it is ordered by revenue at "
                        "risk and renewal date.")
    soon_risky = [x.id for x in accounts if x.renewal_soon and x.level != "low"]
    if soon_risky:
        insights.append("At-risk renewals in the next 60 days: " + ", ".join(soon_risky[:8])
                        + ".")
    top_driver = Counter(d.split(" (")[0].split(" in ")[0] for x in accounts
                         if x.level != "low" for d in x.drivers[:1])
    if top_driver:
        insights.append(f"Most common top driver: {top_driver.most_common(1)[0][0]}.")
    insights.append("This is a transparent heuristic, not a trained model. Check it against "
                    "the accounts that actually churned last year and tune the weights.")
    return ChurnOutput(accounts=accounts, level_counts=level_counts, total_arr=_r(total_arr),
                       expected_arr_loss=_r(loss), arr_at_high_risk=_r(high_arr),
                       insights=insights)


# ======================================================================= cohort retention
class Cohort(ToolInput):
    label: str = Field(min_length=1, max_length=40, description="Cohort label, e.g. 2026-01.")
    size: int = Field(ge=1, le=100_000_000, description="Customers who started in the cohort.")
    retained: list[float] = Field(min_length=1, max_length=60,
                                  description="Customers still active after month 1, 2, 3, "
                                              "... (month 0 is the cohort size).")


class CohortInput(ToolInput):
    cohorts: list[Cohort] = Field(min_length=1, max_length=60,
                                  description="Signup cohorts, oldest first.")
    monthly_revenue_per_customer: float | None = Field(
        default=None, gt=0, le=1e9, description="Average monthly revenue per customer, for "
                                                "lifetime value.")
    gross_margin_pct: float = Field(default=80, gt=0, le=100,
                                    description="Gross margin used for lifetime value, %.")
    projection_months: int = Field(default=24, ge=6, le=60,
                                   description="How far to extrapolate the retention curve.")


class CohortRow(ToolOutput):
    label: str
    size: int
    retention_pct: list[float]


class CurvePoint(ToolOutput):
    month: int
    retention_pct: float
    cohorts: int
    projected: bool


class CohortOutput(ToolOutput):
    matrix: list[CohortRow]
    curve: list[CurvePoint]
    month_1_pct: float | None
    month_3_pct: float | None
    month_6_pct: float | None
    month_12_pct: float | None
    expected_lifetime_months: float
    ltv: float | None
    best_cohort: str | None
    worst_cohort: str | None
    insights: list[str]


class CohortRetentionTool(Tool[CohortInput, CohortOutput]):
    name = "cohort_retention"
    description = ("Analyse customer retention by signup cohort: retention matrix, "
                   "size-weighted retention curve, a fitted long-term tail, expected customer "
                   "lifetime and lifetime value, and whether newer cohorts retain better.")
    input_model = CohortInput
    output_model = CohortOutput
    category = "sales"

    async def run(self, args: CohortInput, ctx: ToolContext) -> CohortOutput:
        return analyze_cohorts(args)


def analyze_cohorts(a: CohortInput) -> CohortOutput:
    warn: list[str] = []
    matrix = []
    for c in a.cohorts:
        if any(v > c.size for v in c.retained):
            warn.append(f"Cohort {c.label} has more retained customers than it started with; "
                        "check the data (reactivations?).")
        matrix.append(CohortRow(label=c.label, size=c.size,
                                retention_pct=[_r(v / c.size * 100, 1) for v in c.retained]))
    horizon = max(len(c.retained) for c in a.cohorts)
    observed: list[tuple[int, float, int]] = []
    for m in range(1, horizon + 1):
        group = [c for c in a.cohorts if len(c.retained) >= m]
        n = sum(c.size for c in group)
        observed.append((m, sum(c.retained[m - 1] for c in group) / n, len(group)))

    # Power-law tail r(t) = k * t^-b, fitted in log-log space on the observed curve.
    pts = [(math.log(m), math.log(r)) for m, r, _ in observed if r > 0]
    if len(pts) >= 2:
        mx = sum(p[0] for p in pts) / len(pts)
        my = sum(p[1] for p in pts) / len(pts)
        sxx = sum((p[0] - mx) ** 2 for p in pts)
        slope = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx if sxx else 0.0
        b = max(0.0, -slope)
        k = math.exp(my + b * mx)
    else:
        b, k = 0.5, observed[0][1]

    def model(t: int) -> float:
        return float(max(0.0, min(1.0, k * float(t) ** -b)))

    last_obs = observed[-1][1]
    curve = [CurvePoint(month=m, retention_pct=_r(r * 100, 1), cohorts=n, projected=False)
             for m, r, n in observed]
    # Anchor the projection on the last observed point so the curve does not jump.
    scale = last_obs / model(horizon) if model(horizon) > 0 else 1.0
    projected: dict[int, float] = {}
    for m in range(horizon + 1, max(a.projection_months, horizon) + 1):
        projected[m] = min(last_obs, model(m) * scale)
        curve.append(CurvePoint(month=m, retention_pct=_r(projected[m] * 100, 1), cohorts=0,
                                projected=True))

    def at(month: int) -> float | None:
        if month <= horizon:
            return _r(observed[month - 1][1] * 100, 1)
        return None

    # Expected lifetime over 60 months: month 0 counts fully, then the survival curve.
    lifetime = 1.0 + sum(r for _, r, _ in observed)
    for m in range(horizon + 1, 61):
        lifetime += min(last_obs, model(m) * scale)
    ltv = (lifetime * a.monthly_revenue_per_customer * a.gross_margin_pct / 100
           if a.monthly_revenue_per_customer else None)

    best = worst = None
    m_cmp = min(3, horizon)
    eligible = [c for c in a.cohorts if len(c.retained) >= m_cmp]
    if len(eligible) >= 2:
        ranked = sorted(eligible, key=lambda c: c.retained[m_cmp - 1] / c.size)
        worst, best = ranked[0].label, ranked[-1].label

    insights = list(warn)
    m1 = at(1)
    if m1 is not None:
        insights.append(f"Month-1 retention is {m1:g}%: "
                        + ("strong for SMB SaaS." if m1 >= 90 else
                           "the first month is where most customers are lost; fix onboarding "
                           "first." if m1 < 75 else "solid, with room to improve onboarding."))
    with_m1 = [c for c in a.cohorts if c.retained]
    if len(with_m1) >= 4:
        half = len(with_m1) // 2
        old = sum(c.retained[0] / c.size for c in with_m1[:half]) / half
        new = sum(c.retained[0] / c.size for c in with_m1[half:]) / (len(with_m1) - half)
        diff = (new - old) * 100
        if abs(diff) >= 2:
            insights.append(f"Newer cohorts retain {'better' if diff > 0 else 'worse'} in "
                            f"month 1 ({diff:+.1f} points vs older cohorts).")
    insights.append(f"Expected customer lifetime is about {lifetime:.1f} months (capped at 60)"
                    + (f", worth {ltv:,.0f} in gross profit per customer." if ltv else "."))
    if b < 0.15 and horizon >= 3:
        insights.append("The curve is flattening: retained customers tend to stay. That is "
                        "a sign of product-market fit.")
    insights.append("Months beyond your data are a fitted extrapolation; treat them as an "
                    "estimate.")
    return CohortOutput(matrix=matrix, curve=curve, month_1_pct=at(1), month_3_pct=at(3),
                        month_6_pct=at(6), month_12_pct=at(12),
                        expected_lifetime_months=_r(lifetime, 1),
                        ltv=_r(ltv) if ltv is not None else None, best_cohort=best,
                        worst_cohort=worst, insights=insights)


# ================================================================== commission calculator
class CommissionTier(ToolInput):
    from_attainment_pct: float = Field(ge=0, le=1000,
                                       description="Quota attainment % at which this tier "
                                                   "starts.")
    rate_pct: float = Field(ge=0, le=100,
                            description="Commission rate on bookings inside this tier, %.")


class Rep(ToolInput):
    name: str = Field(min_length=1, max_length=80, description="Sales rep's name.")
    quota: float = Field(gt=0, le=1e11, description="Quota for the period.")
    bookings: float = Field(ge=0, le=1e11, description="Bookings closed in the period.")
    base_salary: float | None = Field(default=None, ge=0, le=1e9,
                                      description="Base salary for the period, optional.")


def _default_tiers() -> list[CommissionTier]:
    return [CommissionTier(from_attainment_pct=0, rate_pct=5),
            CommissionTier(from_attainment_pct=50, rate_pct=10),
            CommissionTier(from_attainment_pct=100, rate_pct=15),
            CommissionTier(from_attainment_pct=150, rate_pct=20)]


class CommissionInput(ToolInput):
    reps: list[Rep] = Field(min_length=1, max_length=500, description="Reps and results.")
    tiers: list[CommissionTier] = Field(
        default_factory=_default_tiers, min_length=1, max_length=10,
        description="Commission tiers by attainment, ascending, the first starting at 0. "
                    "Default: 5% to 50%, 10% to 100%, 15% to 150%, 20% above.")
    cap_attainment_pct: float | None = Field(default=None, gt=0, le=1000,
                                             description="Attainment % above which no further "
                                                         "commission is paid, optional.")

    @model_validator(mode="after")
    def _tiers(self) -> CommissionInput:
        starts = [t.from_attainment_pct for t in self.tiers]
        if starts[0] != 0:
            raise ValueError("the first tier must start at 0% attainment")
        if any(b <= a for a, b in itertools.pairwise(starts)):
            raise ValueError("tiers must be in strictly ascending order of attainment")
        return self


class TierPayout(ToolOutput):
    tier_from_pct: float
    rate_pct: float
    bookings_in_tier: float
    commission: float


class RepPayout(ToolOutput):
    name: str
    attainment_pct: float
    commission: float
    effective_rate_pct: float
    total_compensation: float | None
    breakdown: list[TierPayout]


class CommissionOutput(ToolOutput):
    reps: list[RepPayout]
    total_bookings: float
    total_commission: float
    commission_cost_pct: float
    reps_at_or_above_quota: int
    insights: list[str]


class CommissionCalculatorTool(Tool[CommissionInput, CommissionOutput]):
    name = "commission_calculator"
    description = ("Calculate sales commissions on a tiered plan with accelerators: each "
                   "attainment band pays its own rate, with an optional cap. Returns payout "
                   "per rep, band breakdown, effective rate and the plan's cost of sales.")
    input_model = CommissionInput
    output_model = CommissionOutput
    category = "sales"

    async def run(self, args: CommissionInput, ctx: ToolContext) -> CommissionOutput:
        return calculate_commissions(args)


def calculate_commissions(a: CommissionInput) -> CommissionOutput:
    reps: list[RepPayout] = []
    for rep in a.reps:
        att = rep.bookings / rep.quota * 100
        paid_att = min(att, a.cap_attainment_pct) if a.cap_attainment_pct else att
        breakdown: list[TierPayout] = []
        total = 0.0
        for i, tier in enumerate(a.tiers):
            upper = a.tiers[i + 1].from_attainment_pct if i + 1 < len(a.tiers) else math.inf
            band = max(0.0, min(paid_att, upper) - tier.from_attainment_pct)
            booked = band / 100 * rep.quota
            commission = booked * tier.rate_pct / 100
            total += commission
            breakdown.append(TierPayout(tier_from_pct=tier.from_attainment_pct,
                                        rate_pct=tier.rate_pct, bookings_in_tier=_r(booked),
                                        commission=_r(commission)))
        reps.append(RepPayout(
            name=rep.name, attainment_pct=_r(att, 1), commission=_r(total),
            effective_rate_pct=_r(total / rep.bookings * 100 if rep.bookings else 0, 2),
            total_compensation=_r(total + rep.base_salary) if rep.base_salary is not None
            else None, breakdown=breakdown))
    reps.sort(key=lambda r: -r.attainment_pct)
    bookings = sum(r.bookings for r in a.reps)
    paid = sum(r.commission for r in reps)
    at_quota = sum(r.attainment_pct >= 100 for r in reps)
    insights = [f"{at_quota} of {len(reps)} reps hit quota. Commission costs "
                f"{paid / bookings * 100 if bookings else 0:.1f}% of bookings."]
    if len(reps) >= 3:
        if at_quota / len(reps) < 0.4:
            insights.append("Under 40% of reps are at quota: quotas may be set too high, "
                            "or pipeline coverage is too thin.")
        elif at_quota / len(reps) > 0.8:
            insights.append("Over 80% of reps beat quota: quotas may be too low for next "
                            "period.")
    capped = [r.name for r in reps if a.cap_attainment_pct and r.attainment_pct >
              a.cap_attainment_pct]
    if capped:
        insights.append("Capped above " f"{a.cap_attainment_pct:g}%: " + ", ".join(capped)
                        + ". Caps can stop top performers from closing late-quarter deals.")
    return CommissionOutput(reps=reps, total_bookings=_r(bookings), total_commission=_r(paid),
                            commission_cost_pct=_r(paid / bookings * 100 if bookings else 0),
                            reps_at_or_above_quota=at_quota, insights=insights)


# ============================================================================ NPS analyzer
class NpsResponse(ToolInput):
    score: int = Field(ge=0, le=10, description="Answer to 'How likely are you to recommend "
                                                "us?' (0-10).")
    comment: str | None = Field(default=None, max_length=2000,
                                description="Optional free-text comment.")
    segment: str | None = Field(default=None, max_length=60,
                                description="Optional segment, e.g. plan, region or channel.")


class NpsInput(ToolInput):
    responses: list[NpsResponse] = Field(min_length=1, max_length=20_000,
                                         description="Survey responses.")


class SegmentNps(ToolOutput):
    segment: str
    responses: int
    nps: float


class Theme(ToolOutput):
    theme: str
    mentions: int
    avg_score: float
    detractor_share_pct: float
    effect: Literal["driver of detraction", "driver of promotion", "mixed"]
    examples: list[str]


class NpsOutput(ToolOutput):
    nps: float
    ci_low: float
    ci_high: float
    responses: int
    promoters_pct: float
    passives_pct: float
    detractors_pct: float
    distribution: list[int]
    segments: list[SegmentNps]
    themes: list[Theme]
    comment_sentiment: dict[str, int]
    insights: list[str]


class NpsAnalyzerTool(Tool[NpsInput, NpsOutput]):
    name = "nps_analyzer"
    description = ("Analyse Net Promoter Score survey results: NPS with a 95% confidence "
                   "interval, score distribution, NPS by segment, and the themes in comments "
                   "(pricing, support, usability, performance, features, onboarding) that "
                   "drive promoters and detractors. English keyword themes.")
    input_model = NpsInput
    output_model = NpsOutput
    category = "sales"

    async def run(self, args: NpsInput, ctx: ToolContext) -> NpsOutput:
        return analyze_nps(args)


_THEMES: dict[str, tuple[str, ...]] = {
    "Pricing & billing": ("price", "pricing", "expensive", "cost", "cheap", "billing",
                          "invoice", "value for money", "subscription", "afford"),
    "Support": ("support", "help desk", "helpdesk", "response time", "ticket", "customer service",
                "agent", "responsive"),
    "Ease of use": ("easy", "intuitive", "confusing", "complicated", "interface", "ui",
                    "navigate", "user friendly", "user-friendly", "clunky"),
    "Performance & reliability": ("slow", "fast", "bug", "crash", "lag", "error", "downtime",
                                  "outage", "reliable", "broken"),
    "Features & integrations": ("feature", "missing", "integration", "integrate", "api",
                                "export", "report", "reporting", "dashboard"),
    "Onboarding & docs": ("onboarding", "setup", "set up", "training", "documentation", "docs",
                          "tutorial", "learning curve"),
}
_POS = ("love", "great", "excellent", "amazing", "easy", "fast", "helpful", "reliable",
        "recommend", "intuitive", "awesome", "best", "responsive", "simple")
_NEG = ("slow", "bug", "crash", "expensive", "confusing", "bad", "poor", "terrible", "missing",
        "hate", "difficult", "broken", "frustrating", "worst", "clunky", "downtime")


def _has(text: str, word: str) -> bool:
    return re.search(r"(?<![a-z])" + re.escape(word) + r"(?![a-z])", text) is not None


def _nps(scores: list[int]) -> float:
    n = len(scores)
    return (sum(s >= 9 for s in scores) - sum(s <= 6 for s in scores)) / n * 100


def analyze_nps(a: NpsInput) -> NpsOutput:
    scores = [r.score for r in a.responses]
    n = len(scores)
    p = sum(s >= 9 for s in scores) / n
    d = sum(s <= 6 for s in scores) / n
    nps = (p - d) * 100
    var = max(0.0, p + d - (p - d) ** 2)
    half = 1.96 * math.sqrt(var / n) * 100
    dist = [0] * 11
    for s in scores:
        dist[s] += 1

    seg_scores: dict[str, list[int]] = defaultdict(list)
    for r in a.responses:
        if r.segment:
            seg_scores[r.segment].append(r.score)
    segments = sorted((SegmentNps(segment=k, responses=len(v), nps=_r(_nps(v), 1))
                       for k, v in seg_scores.items()), key=lambda s: -s.nps)

    themes: list[Theme] = []
    sentiment = {"positive": 0, "negative": 0, "neutral": 0}
    by_theme: dict[str, list[NpsResponse]] = defaultdict(list)
    for r in a.responses:
        if not r.comment:
            continue
        text = r.comment.lower()
        pos = sum(_has(text, w) for w in _POS)
        neg = sum(_has(text, w) for w in _NEG)
        sentiment["positive" if pos > neg else "negative" if neg > pos else "neutral"] += 1
        for theme, words in _THEMES.items():
            if any(_has(text, w) for w in words):
                by_theme[theme].append(r)
    for theme, rs in by_theme.items():
        det = sum(r.score <= 6 for r in rs) / len(rs)
        pro = sum(r.score >= 9 for r in rs) / len(rs)
        effect: Literal["driver of detraction", "driver of promotion", "mixed"] = (
            "driver of detraction" if det >= 0.5 else "driver of promotion" if pro >= 0.5
            else "mixed")
        ordered = sorted(rs, key=lambda r: r.score if effect != "driver of promotion"
                         else -r.score)
        examples = [(r.comment or "").strip()[:140] for r in ordered[:2]]
        themes.append(Theme(theme=theme, mentions=len(rs),
                            avg_score=_r(sum(r.score for r in rs) / len(rs), 1),
                            detractor_share_pct=_r(det * 100, 1), effect=effect,
                            examples=examples))
    themes.sort(key=lambda t: (-t.mentions * t.detractor_share_pct, -t.mentions))

    insights = [f"NPS is {nps:+.0f} (95% CI {nps - half:+.0f} to {nps + half:+.0f}) from {n} "
                "responses."]
    if n < 100:
        insights.append("Fewer than 100 responses: the interval is wide, so small changes "
                        "between surveys may be noise.")
    worst = [t for t in themes if t.effect == "driver of detraction"]
    if worst:
        insights.append(f"Biggest detractor theme: {worst[0].theme} ({worst[0].mentions} "
                        "mentions). Fixing it moves the score most.")
    best = [t for t in themes if t.effect == "driver of promotion"]
    if best:
        insights.append(f"Promoters praise {best[0].theme.lower()}: use it in marketing and "
                        "case studies.")
    if len(segments) >= 2 and segments[0].nps - segments[-1].nps >= 20:
        insights.append(f"Segment gap: {segments[0].segment} ({segments[0].nps:+.0f}) vs "
                        f"{segments[-1].segment} ({segments[-1].nps:+.0f}).")
    passives = sum(1 for s in scores if s in (7, 8))
    if passives / n >= 0.3:
        insights.append(f"{passives / n * 100:.0f}% are passives (7-8): the cheapest points "
                        "to win, often with one missing feature.")
    return NpsOutput(nps=_r(nps, 1), ci_low=_r(max(-100, nps - half), 1),
                     ci_high=_r(min(100, nps + half), 1), responses=n,
                     promoters_pct=_r(p * 100, 1), passives_pct=_r(passives / n * 100, 1),
                     detractors_pct=_r(d * 100, 1), distribution=dist, segments=segments,
                     themes=themes, comment_sentiment=sentiment, insights=insights)


# ============================================================= marketing budget allocator
class Channel(ToolInput):
    name: str = Field(min_length=1, max_length=60, description="Channel, e.g. Google Ads.")
    current_spend: float = Field(gt=0, le=1e10, description="Current spend per period.")
    current_conversions: float = Field(gt=0, le=1e10,
                                       description="Conversions (leads, sales or sign-ups) "
                                                   "at the current spend.")
    diminishing_returns: float = Field(default=0.6, gt=0.05, le=1,
                                       description="Response exponent b in conversions = "
                                                   "k·spend^b. 1 means no saturation, 0.3 "
                                                   "means it saturates fast. Default 0.6.")
    min_spend: float = Field(default=0, ge=0, description="Minimum spend to keep.")
    max_spend: float | None = Field(default=None, gt=0,
                                    description="Maximum spend the channel can absorb.")


class BudgetInput(ToolInput):
    channels: list[Channel] = Field(min_length=2, max_length=20,
                                    description="Marketing channels with current results.")
    total_budget: float = Field(gt=0, le=1e11, description="Budget to allocate per period.")
    value_per_conversion: float | None = Field(default=None, gt=0, le=1e9,
                                               description="Revenue or profit per conversion, "
                                                           "for ROI, optional.")
    max_change_pct: float | None = Field(default=50, gt=0, le=1000,
                                         description="Largest change per channel versus "
                                                     "current spend, %, so shifts can be "
                                                     "tested in steps. Null for no limit.")

    @model_validator(mode="after")
    def _limits(self) -> BudgetInput:
        names = [c.name.lower() for c in self.channels]
        if len(set(names)) != len(names):
            raise ValueError("channel names must be unique")
        for c in self.channels:
            if c.max_spend is not None and c.max_spend < c.min_spend:
                raise ValueError(f"{c.name}: max_spend is below min_spend")
        if sum(c.min_spend for c in self.channels) > self.total_budget:
            raise ValueError("the minimum spends add up to more than total_budget")
        return self


class ChannelPlan(ToolOutput):
    name: str
    current_spend: float
    recommended_spend: float
    change_pct: float
    current_conversions: float
    projected_conversions: float
    current_cpa: float
    projected_cpa: float
    marginal_cpa: float


class BudgetOutput(ToolOutput):
    channels: list[ChannelPlan]
    current_total_spend: float
    current_conversions: float
    projected_conversions: float
    conversions_at_current_mix: float
    uplift_vs_current_mix_pct: float
    projected_cpa: float
    projected_roi_pct: float | None
    unallocated: float
    insights: list[str]


class MarketingBudgetTool(Tool[BudgetInput, BudgetOutput]):
    name = "marketing_budget_allocator"
    description = ("Reallocate a marketing budget across channels for the most conversions. "
                   "Fits a diminishing-returns curve to each channel's current spend and "
                   "results, then moves money to where the next dollar buys the most. Returns "
                   "recommended spend, projected conversions and CPA per channel.")
    input_model = BudgetInput
    output_model = BudgetOutput
    category = "sales"

    async def run(self, args: BudgetInput, ctx: ToolContext) -> BudgetOutput:
        return allocate_budget(args)


def allocate_budget(a: BudgetInput) -> BudgetOutput:
    chans = a.channels
    k = [c.current_conversions / c.current_spend ** c.diminishing_returns for c in chans]

    def conv(i: int, s: float) -> float:
        return k[i] * s ** chans[i].diminishing_returns if s > 0 else 0.0

    def marginal(i: int, s: float) -> float:
        b = chans[i].diminishing_returns
        return float(k[i] * b * max(s, 1e-9) ** (b - 1))

    caps = [c.max_spend if c.max_spend is not None else math.inf for c in chans]
    floors = [c.min_spend for c in chans]
    if a.max_change_pct is not None:
        x = a.max_change_pct / 100
        caps = [min(cap, c.current_spend * (1 + x)) for cap, c in zip(caps, chans, strict=True)]
        floors = [max(fl, c.current_spend * (1 - x)) for fl, c in zip(floors, chans,
                                                                    strict=True)]
        floors = [min(fl, cap) for fl, cap in zip(floors, caps, strict=True)]
        if sum(floors) > a.total_budget:  # a budget cut deeper than the limit allows
            shrink = a.total_budget / sum(floors)
            floors = [fl * shrink for fl in floors]
    spend = list(floors)
    remaining = a.total_budget - sum(spend)
    steps = 2000
    step = remaining / steps
    for _ in range(steps):
        best, best_m = -1, -1.0
        for i in range(len(chans)):
            if spend[i] + step <= caps[i] + 1e-9:
                m = (conv(i, spend[i] + step) - conv(i, spend[i])) / step
                if m > best_m:
                    best, best_m = i, m
        if best < 0:
            break
        spend[best] += step
        remaining -= step
    unallocated = max(0.0, remaining)

    cur_spend = sum(c.current_spend for c in chans)
    cur_conv = sum(c.current_conversions for c in chans)
    scale = a.total_budget / cur_spend
    at_mix = sum(conv(i, c.current_spend * scale) for i, c in enumerate(chans))
    plans: list[ChannelPlan] = []
    for i, c in enumerate(chans):
        pc = conv(i, spend[i])
        m = marginal(i, spend[i])
        plans.append(ChannelPlan(
            name=c.name, current_spend=_r(c.current_spend), recommended_spend=_r(spend[i]),
            change_pct=_r((spend[i] - c.current_spend) / c.current_spend * 100, 1),
            current_conversions=_r(c.current_conversions, 1), projected_conversions=_r(pc, 1),
            current_cpa=_r(c.current_spend / c.current_conversions),
            projected_cpa=_r(spend[i] / pc) if pc else 0.0,
            marginal_cpa=_r(1 / m) if m > 0 else 0.0))
    proj = sum(p.projected_conversions for p in plans)
    spent = a.total_budget - unallocated
    cpa = spent / proj if proj else 0.0
    roi = ((proj * a.value_per_conversion - spent) / spent * 100
           if a.value_per_conversion and spent else None)
    uplift = (proj - at_mix) / at_mix * 100 if at_mix else 0.0
    insights = [f"Re-mixing the same budget lifts conversions by {uplift:.1f}% "
                f"({at_mix:,.0f} → {proj:,.0f}) versus scaling today's mix."]
    up = sorted((p for p in plans if p.change_pct > 10), key=lambda p: -p.change_pct)
    down = sorted((p for p in plans if p.change_pct < -10), key=lambda p: p.change_pct)
    if up:
        insights.append("Grow: " + ", ".join(f"{p.name} ({p.change_pct:+.0f}%)" for p in up[:3])
                        + ".")
    if down:
        insights.append("Trim: " + ", ".join(f"{p.name} ({p.change_pct:+.0f}%)"
                                             for p in down[:3]) + ".")
    if unallocated > 0.005 * a.total_budget:
        insights.append(f"{unallocated:,.0f} could not be placed because every channel hit "
                        "its max_spend or the per-channel change limit.")
    if a.max_change_pct is not None:
        limited = [p.name for p in plans if abs(abs(p.change_pct) - a.max_change_pct) < 0.6]
        if limited:
            insights.append(f"Held to ±{a.max_change_pct:g}% this round: " + ", ".join(limited)
                            + ". Re-run with new results to keep moving budget.")
    if a.value_per_conversion and roi is not None:
        mcpa = [p for p in plans if p.marginal_cpa > a.value_per_conversion]
        if mcpa:
            insights.append("The last dollar in " + ", ".join(p.name for p in mcpa)
                            + " costs more than a conversion is worth; consider a smaller "
                              "total budget.")
    insights.append("Curves are fitted from one data point per channel using the "
                    "diminishing-returns exponent. Test changes in steps of 20-30% and re-fit "
                    "with real results.")
    return BudgetOutput(channels=plans, current_total_spend=_r(cur_spend),
                        current_conversions=_r(cur_conv, 1), projected_conversions=_r(proj, 1),
                        conversions_at_current_mix=_r(at_mix, 1),
                        uplift_vs_current_mix_pct=_r(uplift, 1), projected_cpa=_r(cpa),
                        projected_roi_pct=_r(roi, 1) if roi is not None else None,
                        unallocated=_r(unallocated), insights=insights)

