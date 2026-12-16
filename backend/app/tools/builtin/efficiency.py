"""Operational efficiency tools.

| tool              | technique                                                            |
|-------------------|----------------------------------------------------------------------|
| staffing_planner  | Erlang C queueing: agents for a service level, ASA, occupancy        |
| working_capital   | DSO / DIO / DPO, cash conversion cycle, cash released by each lever  |
| saas_spend_audit  | unused seats, overlapping tools, annual-billing savings, renewals    |
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolInput, ToolOutput


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


# ======================================================================== staffing planner
class StaffingInput(ToolInput):
    volumes: list[float] = Field(min_length=1, max_length=168,
                                 description="Contacts (calls, chats, tickets) arriving in "
                                             "each hour, e.g. one value per hour of the day.")
    avg_handle_time_seconds: float = Field(gt=0, le=86_400,
                                           description="Average handling time per contact, "
                                                       "seconds (talk + wrap-up).")
    target_answer_seconds: float = Field(default=20, ge=0, le=86_400,
                                         description="Answer-time target for the service "
                                                     "level, seconds.")
    target_service_level_pct: float = Field(default=80, gt=0, lt=100,
                                            description="Share of contacts to answer within "
                                                        "the target, %.")
    shrinkage_pct: float = Field(default=30, ge=0, lt=90,
                                 description="Paid time not available for contacts (breaks, "
                                             "training, leave), %.")
    max_occupancy_pct: float = Field(default=85, gt=10, le=100,
                                     description="Highest acceptable agent occupancy, %.")
    concurrency: int = Field(default=1, ge=1, le=6,
                             description="Contacts an agent handles at once (1 for calls, "
                                         "2-3 for chat).")
    hour_labels: list[str] | None = Field(default=None, max_length=168,
                                          description="Optional label per hour, e.g. 09:00.")
    hourly_cost: float | None = Field(default=None, gt=0, le=10_000,
                                      description="Loaded cost per agent hour, optional.")

    @model_validator(mode="after")
    def _labels(self) -> StaffingInput:
        if self.hour_labels is not None and len(self.hour_labels) != len(self.volumes):
            raise ValueError("hour_labels must have one label per volume")
        return self


class StaffingHour(ToolOutput):
    label: str
    volume: float
    traffic_erlangs: float
    agents_required: int
    agents_scheduled: int
    service_level_pct: float
    avg_wait_seconds: float
    occupancy_pct: float


class SensitivityRow(ToolOutput):
    agents: int
    service_level_pct: float
    avg_wait_seconds: float
    occupancy_pct: float


class StaffingOutput(ToolOutput):
    hours: list[StaffingHour]
    peak_label: str
    peak_agents_scheduled: int
    total_agent_hours: float
    peak_sensitivity: list[SensitivityRow]
    cost_total: float | None
    cost_per_contact: float | None
    insights: list[str]


class StaffingPlannerTool(Tool[StaffingInput, StaffingOutput]):
    name = "staffing_planner"
    description = ("Plan support or call-centre staffing with the Erlang C queueing model: "
                   "agents needed per hour to hit a service level (e.g. 80% answered in 20 s), "
                   "average wait, occupancy, agents to schedule after shrinkage, and cost per "
                   "contact.")
    input_model = StaffingInput
    output_model = StaffingOutput
    category = "operations"

    async def run(self, args: StaffingInput, ctx: ToolContext) -> StaffingOutput:
        return plan_staffing(args)


def erlang_c(agents: int, traffic: float) -> float:
    """Probability that a contact has to wait (Erlang C), via the stable Erlang B recursion."""
    if agents <= traffic:
        return 1.0
    b = 1.0
    for n in range(1, agents + 1):
        b = traffic * b / (n + traffic * b)
    return agents * b / (agents - traffic * (1 - b))


def _metrics(agents: int, traffic: float, aht: float, target: float) -> tuple[float, float, float]:
    if agents <= traffic:
        return 0.0, math.inf, 100.0
    pw = erlang_c(agents, traffic)
    sl = 1 - pw * math.exp(-(agents - traffic) * target / aht)
    asa = pw * aht / (agents - traffic)
    return sl * 100, asa, traffic / agents * 100


def plan_staffing(a: StaffingInput) -> StaffingOutput:
    aht = a.avg_handle_time_seconds
    labels = a.hour_labels or [f"Hour {i + 1}" for i in range(len(a.volumes))]
    hours: list[StaffingHour] = []
    for label, vol in zip(labels, a.volumes, strict=True):
        traffic = vol * aht / 3600 / a.concurrency
        if vol <= 0:
            hours.append(StaffingHour(label=label, volume=vol, traffic_erlangs=0,
                                      agents_required=0, agents_scheduled=0,
                                      service_level_pct=100, avg_wait_seconds=0,
                                      occupancy_pct=0))
            continue
        n = max(1, math.floor(traffic) + 1)
        while True:
            sl, asa, occ = _metrics(n, traffic, aht, a.target_answer_seconds)
            if sl >= a.target_service_level_pct and occ <= a.max_occupancy_pct:
                break
            n += 1
        scheduled = math.ceil(n / (1 - a.shrinkage_pct / 100) - 1e-9)
        hours.append(StaffingHour(label=label, volume=vol, traffic_erlangs=_r(traffic, 2),
                                  agents_required=n, agents_scheduled=scheduled,
                                  service_level_pct=_r(sl, 1), avg_wait_seconds=_r(asa, 1),
                                  occupancy_pct=_r(occ, 1)))
    peak = max(hours, key=lambda h: (h.agents_scheduled, h.volume))
    traffic = peak.traffic_erlangs
    sens = []
    if peak.agents_required:
        lo = max(math.floor(traffic) + 1, peak.agents_required - 2)
        for n in range(lo, peak.agents_required + 3):
            sl, asa, occ = _metrics(n, traffic, aht, a.target_answer_seconds)
            sens.append(SensitivityRow(agents=n, service_level_pct=_r(sl, 1),
                                       avg_wait_seconds=_r(asa, 1), occupancy_pct=_r(occ, 1)))
    total_hours = float(sum(h.agents_scheduled for h in hours))
    contacts = sum(a.volumes)
    cost = total_hours * a.hourly_cost if a.hourly_cost else None
    insights = [f"Peak at {peak.label}: {peak.agents_required} agents on contacts, "
                f"{peak.agents_scheduled} scheduled after {a.shrinkage_pct:g}% shrinkage."]
    if len(sens) >= 2:
        below = [s for s in sens if s.agents == peak.agents_required - 1]
        if below:
            insights.append(f"One agent fewer at peak drops the service level to "
                            f"{below[0].service_level_pct:.0f}% and the average wait to "
                            f"{below[0].avg_wait_seconds:.0f} s: queues are non-linear.")
    small = [h for h in hours if 0 < h.agents_required <= 3]
    if small and len(small) < len(hours):
        insights.append("Quiet hours need proportionally more agents per contact. Cross-train "
                        "or pool queues to share them.")
    if cost is not None and contacts:
        insights.append(f"Staffing cost {cost:,.0f}, or {cost / contacts:,.2f} per contact.")
    return StaffingOutput(hours=hours, peak_label=peak.label,
                          peak_agents_scheduled=peak.agents_scheduled,
                          total_agent_hours=total_hours, peak_sensitivity=sens,
                          cost_total=_r(cost) if cost is not None else None,
                          cost_per_contact=_r(cost / contacts) if cost is not None and contacts
                          else None, insights=insights)


# ======================================================================== working capital
class WorkingCapitalInput(ToolInput):
    annual_revenue: float = Field(gt=0, le=1e13, description="Revenue for the period "
                                                             "(normally a year).")
    cost_of_goods_sold: float = Field(ge=0, le=1e13, description="Cost of goods sold for the "
                                                                 "same period.")
    accounts_receivable: float = Field(ge=0, le=1e13, description="Money customers owe you "
                                                                  "today.")
    inventory: float = Field(default=0, ge=0, le=1e13, description="Inventory value today.")
    accounts_payable: float = Field(ge=0, le=1e13, description="Money you owe suppliers "
                                                               "today.")
    days_in_period: int = Field(default=365, ge=28, le=366,
                                description="Days covered by the revenue and COGS figures.")
    target_dso: float | None = Field(default=None, ge=0, le=365,
                                     description="Target days sales outstanding, optional.")
    target_dio: float | None = Field(default=None, ge=0, le=730,
                                     description="Target days inventory outstanding, "
                                                 "optional.")
    target_dpo: float | None = Field(default=None, ge=0, le=365,
                                     description="Target days payables outstanding, optional.")
    cost_of_capital_pct: float = Field(default=10, ge=0, le=100,
                                       description="Annual cost of financing working "
                                                   "capital, %.")


class Lever(ToolOutput):
    lever: str
    current_days: float
    target_days: float
    cash_released: float


class WorkingCapitalOutput(ToolOutput):
    dso_days: float
    dio_days: float | None
    dpo_days: float | None
    cash_conversion_cycle_days: float
    net_working_capital: float
    annual_carrying_cost: float
    levers: list[Lever]
    total_cash_released: float
    insights: list[str]


class WorkingCapitalTool(Tool[WorkingCapitalInput, WorkingCapitalOutput]):
    name = "working_capital"
    description = ("Analyse working capital: days sales outstanding, days inventory, days "
                   "payables, the cash conversion cycle, cash tied up and what it costs, and "
                   "how much cash faster collections, leaner stock or longer supplier terms "
                   "would release.")
    input_model = WorkingCapitalInput
    output_model = WorkingCapitalOutput
    category = "operations"

    async def run(self, args: WorkingCapitalInput, ctx: ToolContext) -> WorkingCapitalOutput:
        return analyze_working_capital(args)


def analyze_working_capital(a: WorkingCapitalInput) -> WorkingCapitalOutput:
    days = a.days_in_period
    daily_rev = a.annual_revenue / days
    daily_cogs = a.cost_of_goods_sold / days
    dso = a.accounts_receivable / daily_rev
    dio = a.inventory / daily_cogs if daily_cogs else None
    dpo = a.accounts_payable / daily_cogs if daily_cogs else None
    ccc = dso + (dio or 0) - (dpo or 0)
    nwc = a.accounts_receivable + a.inventory - a.accounts_payable
    carrying = max(0.0, nwc) * a.cost_of_capital_pct / 100
    levers: list[Lever] = []
    if a.target_dso is not None:
        levers.append(Lever(lever="Collect faster (DSO)", current_days=_r(dso, 1),
                            target_days=a.target_dso,
                            cash_released=_r((dso - a.target_dso) * daily_rev)))
    if a.target_dio is not None and dio is not None:
        levers.append(Lever(lever="Hold less stock (DIO)", current_days=_r(dio, 1),
                            target_days=a.target_dio,
                            cash_released=_r((dio - a.target_dio) * daily_cogs)))
    if a.target_dpo is not None and dpo is not None:
        levers.append(Lever(lever="Pay suppliers later (DPO)", current_days=_r(dpo, 1),
                            target_days=a.target_dpo,
                            cash_released=_r((a.target_dpo - dpo) * daily_cogs)))
    released = sum(lv.cash_released for lv in levers)
    insights = [f"Cash conversion cycle: {ccc:.0f} days. Each day is worth about "
                f"{daily_rev:,.0f} of revenue."]
    if dso > 45:
        insights.append(f"DSO of {dso:.0f} days is slow for most B2B terms (net 30): send "
                        "invoices on delivery, automate reminders, offer card or direct debit.")
    if dio is not None and dio > 90:
        insights.append(f"Inventory covers {dio:.0f} days of sales. Review slow movers and "
                        "reorder points.")
    if dpo is not None and dpo < 20 and a.accounts_payable:
        insights.append(f"You pay suppliers in {dpo:.0f} days. Negotiating to net 30-45 "
                        "funds growth for free, if it does not cost an early-payment discount.")
    if ccc < 0:
        insights.append("Negative cycle: customers fund your operations. Protect it as you "
                        "scale.")
    if released > 0:
        insights.append(f"Hitting the targets would release {released:,.0f} in cash and save "
                        f"about {released * a.cost_of_capital_pct / 100:,.0f} a year in "
                        "financing.")
    return WorkingCapitalOutput(dso_days=_r(dso, 1), dio_days=_r(dio, 1) if dio is not None
                                else None, dpo_days=_r(dpo, 1) if dpo is not None else None,
                                cash_conversion_cycle_days=_r(ccc, 1),
                                net_working_capital=_r(nwc), annual_carrying_cost=_r(carrying),
                                levers=levers, total_cash_released=_r(released),
                                insights=insights)


# ======================================================================== SaaS spend audit
class Subscription(ToolInput):
    name: str = Field(min_length=1, max_length=80, description="Product name.")
    category: str = Field(min_length=1, max_length=60,
                          description="What it is for, e.g. chat, crm, design, storage. Tools "
                                      "with the same category are treated as overlapping.")
    monthly_cost: float = Field(ge=0, le=1e9, description="Total cost per month (annual "
                                                          "plans: divide by 12).")
    seats: int | None = Field(default=None, ge=1, le=10_000_000,
                              description="Seats or licences paid for.")
    active_users: int | None = Field(default=None, ge=0, le=10_000_000,
                                     description="People who used it in the last 30-90 days.")
    billing: Literal["monthly", "annual"] = Field(default="monthly",
                                                  description="Billing cycle.")
    renewal_date: date | None = Field(default=None, description="Next renewal, YYYY-MM-DD.")
    owner: str | None = Field(default=None, max_length=80, description="Budget owner.")


class SaasAuditInput(ToolInput):
    subscriptions: list[Subscription] = Field(min_length=1, max_length=500,
                                              description="Software subscriptions.")
    annual_discount_pct: float = Field(default=15, ge=0, le=60,
                                       description="Typical discount for switching a "
                                                   "monthly plan to annual billing, %.")
    as_of: date | None = Field(default=None, description="Date for renewal look-ahead; "
                                                         "default today.")


class SubFinding(ToolOutput):
    name: str
    category: str
    monthly_cost: float
    utilisation_pct: float | None
    recommendation: str
    monthly_saving: float


class Overlap(ToolOutput):
    category: str
    tools: list[str]
    keep: str
    monthly_saving: float


class Renewal(ToolOutput):
    name: str
    renewal_date: str
    days_away: int
    monthly_cost: float


class SaasAuditOutput(ToolOutput):
    total_monthly: float
    total_annual: float
    savings_monthly: float
    savings_annual: float
    savings_by_type: dict[str, float]
    findings: list[SubFinding]
    overlaps: list[Overlap]
    upcoming_renewals: list[Renewal]
    insights: list[str]


class SaasSpendAuditTool(Tool[SaasAuditInput, SaasAuditOutput]):
    name = "saas_spend_audit"
    description = ("Audit software (SaaS) spend: unused seats to remove, overlapping tools in "
                   "the same category to consolidate, plans worth moving to annual billing, "
                   "and renewals in the next 60 days. Savings are de-duplicated.")
    input_model = SaasAuditInput
    output_model = SaasAuditOutput
    category = "operations"

    async def run(self, args: SaasAuditInput, ctx: ToolContext) -> SaasAuditOutput:
        return audit_saas(args)


def audit_saas(a: SaasAuditInput) -> SaasAuditOutput:
    today = a.as_of or datetime.now(UTC).date()
    subs = a.subscriptions
    rightsized: list[float] = []
    findings: list[SubFinding] = []
    seat_saving = 0.0
    for s in subs:
        cost = s.monthly_cost
        util = None
        rec, saving = "Keep.", 0.0
        if s.seats and s.active_users is not None:
            util = min(1.0, s.active_users / s.seats)
            unused = max(0, s.seats - s.active_users)
            if s.active_users == 0:
                rec, saving = "Nobody uses it: cancel.", cost
            elif unused and util < 0.9:
                saving = cost / s.seats * unused
                rec = f"Remove {unused} unused seat(s)."
                if s.billing == "annual":
                    rec += " Annual plan: reduce at renewal."
        rightsized.append(cost - saving)
        seat_saving += saving
        findings.append(SubFinding(name=s.name, category=s.category, monthly_cost=_r(cost),
                                   utilisation_pct=_r(util * 100, 1) if util is not None
                                   else None, recommendation=rec, monthly_saving=_r(saving)))

    by_cat: dict[str, list[int]] = defaultdict(list)
    for i, s in enumerate(subs):
        if rightsized[i] > 0:
            by_cat[s.category.strip().lower()].append(i)
    overlaps: list[Overlap] = []
    consolidation = 0.0
    dropped: set[int] = set()
    for cat, idx in by_cat.items():
        if len(idx) < 2:
            continue
        def users(i: int) -> int:
            u = subs[i].active_users
            return u if u is not None else (subs[i].seats or 0)

        def saving_if_kept(keep: int, idx: list[int] = idx) -> float:
            per_user = rightsized[keep] / max(1, users(keep))
            return sum(max(0.0, rightsized[i] - per_user * users(i)) for i in idx if i != keep)

        # Keep the tool whose consolidation saves the most (ties: the most-used tool).
        keep = max(idx, key=lambda i: (saving_if_kept(i), users(i)))
        k = subs[keep]
        saving = saving_if_kept(keep)
        dropped.update(i for i in idx if i != keep)
        if saving > 0:
            overlaps.append(Overlap(category=cat, tools=[subs[i].name for i in idx],
                                    keep=k.name, monthly_saving=_r(saving)))
            consolidation += saving
            per_user = rightsized[keep] / max(1, users(keep))
            for i in idx:
                if i != keep:
                    findings[i].recommendation += (f" Overlaps with {k.name}: move its users "
                                                   "there and cancel.")
                    findings[i].monthly_saving = _r(findings[i].monthly_saving + max(
                        0.0, rightsized[i] - per_user * users(i)))
        else:
            dropped -= set(idx)

    annual = 0.0
    for i, s in enumerate(subs):
        util = findings[i].utilisation_pct
        if (s.billing == "monthly" and i not in dropped and rightsized[i] > 0
                and (util is None or util >= 80)):
            saving = rightsized[i] * a.annual_discount_pct / 100
            if saving >= 5:
                annual += saving
                findings[i].recommendation += (f" Well used on a monthly plan: annual billing "
                                               f"saves about {saving:,.0f}/month.")
                findings[i].monthly_saving = _r(findings[i].monthly_saving + saving)

    renewals = []
    for s in subs:
        if s.renewal_date:
            days = (s.renewal_date - today).days
            if 0 <= days <= 60:
                renewals.append(Renewal(name=s.name, renewal_date=s.renewal_date.isoformat(),
                                        days_away=days, monthly_cost=_r(s.monthly_cost)))
    renewals.sort(key=lambda r: r.days_away)
    total = sum(s.monthly_cost for s in subs)
    savings = seat_saving + consolidation + annual
    findings.sort(key=lambda f: -f.monthly_saving)
    insights = [f"Software spend is {total:,.0f}/month ({total * 12:,.0f}/year). Identified "
                f"savings: {savings:,.0f}/month ({savings / total * 100 if total else 0:.0f}%)."]
    if overlaps:
        insights.append("Overlapping categories: " + ", ".join(
            f"{o.category} ({len(o.tools)} tools)" for o in overlaps) + ".")
    if renewals:
        insights.append(f"{len(renewals)} renewal(s) in the next 60 days. Negotiate or cancel "
                        f"before {renewals[0].renewal_date} ({renewals[0].name}).")
    no_usage = [s.name for s in subs if s.active_users is None]
    if no_usage:
        insights.append(f"{len(no_usage)} subscription(s) have no usage data; export it from "
                        "the admin console or your SSO provider to find more savings.")
    return SaasAuditOutput(total_monthly=_r(total), total_annual=_r(total * 12),
                           savings_monthly=_r(savings), savings_annual=_r(savings * 12),
                           savings_by_type={"unused_seats": _r(seat_saving),
                                            "consolidation": _r(consolidation),
                                            "annual_billing": _r(annual)},
                           findings=findings, overlaps=overlaps, upcoming_renewals=renewals,
                           insights=insights)
