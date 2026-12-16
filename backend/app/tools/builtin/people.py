"""People operations tools.

Deterministic, dependency-free Python. Pay-equity output is a screening analysis, not a legal
opinion; small groups are flagged rather than over-interpreted.

| tool                | technique                                                           |
|---------------------|---------------------------------------------------------------------|
| pay_equity          | salary bands, compa-ratios, raw and level-adjusted pay gaps         |
| attrition_analyzer  | annualised attrition by team and type, tenure at exit, cost         |
| recruiting_funnel   | stage conversion back-solve, time-to-fill, req open-by dates, load  |
| shift_scheduler     | scarcity-first greedy rostering with skills, rest and hour caps     |
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


def _today() -> dt.date:
    return datetime.now(UTC).date()


# ============================================================================ pay equity
class Employee(ToolInput):
    id: str = Field(min_length=1, max_length=80, description="Employee id or name.")
    level: str = Field(min_length=1, max_length=80, description="Job level or role band, e.g. "
                                                                "Engineer L2.")
    salary: float = Field(gt=0, le=1e9, description="Annual base salary.")
    group: str | None = Field(default=None, max_length=60,
                              description="Group to compare for pay equity (e.g. gender), "
                                          "optional.")


class MarketRate(ToolInput):
    level: str = Field(min_length=1, max_length=80, description="Level name, matching "
                                                                "employees' level.")
    midpoint: float = Field(gt=0, le=1e9, description="Market midpoint salary for the level.")


class PayEquityInput(ToolInput):
    employees: list[Employee] = Field(min_length=2, max_length=5000,
                                      description="Employees with level and salary.")
    market_rates: list[MarketRate] = Field(default_factory=list, max_length=200,
                                           description="Market midpoints by level; levels "
                                                       "without one use the internal median.")
    range_spread_pct: float = Field(default=40, ge=10, le=200,
                                    description="Band width, (max - min) / min, %.")


class Band(ToolOutput):
    level: str
    headcount: int
    minimum: float
    midpoint: float
    maximum: float
    midpoint_source: Literal["market", "internal median"]
    below_min: int
    above_max: int
    avg_compa_ratio: float


class EmployeePay(ToolOutput):
    id: str
    level: str
    group: str | None
    salary: float
    compa_ratio: float
    position: Literal["below range", "in range", "above range"]
    cost_to_minimum: float


class GroupGap(ToolOutput):
    group: str
    headcount: int
    mean_salary: float
    median_salary: float
    raw_gap_pct: float
    adjusted_gap_pct: float | None
    small_sample: bool


class PayEquityOutput(ToolOutput):
    bands: list[Band]
    employees: list[EmployeePay]
    reference_group: str | None
    groups: list[GroupGap]
    cost_to_bring_to_minimum: float
    insights: list[str]


class PayEquityTool(Tool[PayEquityInput, PayEquityOutput]):
    name = "pay_equity"
    description = ("Build salary bands (min, midpoint, max) per level from market midpoints or "
                   "internal medians, compute each employee's compa-ratio and position, the "
                   "cost to lift everyone to band minimum, and raw versus level-adjusted pay "
                   "gaps between groups (e.g. gender). A screening analysis, not legal advice.")
    input_model = PayEquityInput
    output_model = PayEquityOutput
    category = "people"

    async def run(self, args: PayEquityInput, ctx: ToolContext) -> PayEquityOutput:
        return analyze_pay(args)


def analyze_pay(a: PayEquityInput) -> PayEquityOutput:
    market = {m.level.lower(): m.midpoint for m in a.market_rates}
    by_level: dict[str, list[Employee]] = defaultdict(list)
    for e in a.employees:
        by_level[e.level].append(e)
    spread = a.range_spread_pct / 100
    bands: list[Band] = []
    rows: list[EmployeePay] = []
    for level, emps in sorted(by_level.items()):
        src: Literal["market", "internal median"] = (
            "market" if level.lower() in market else "internal median")
        mid = market.get(level.lower()) or statistics.median(e.salary for e in emps)
        lo = mid * 2 / (2 + spread)
        hi = lo * (1 + spread)
        below = above = 0
        crs: list[float] = []
        for e in emps:
            cr = e.salary / mid
            crs.append(cr)
            pos: Literal["below range", "in range", "above range"] = "in range"
            if e.salary < lo - 0.005:
                pos, below = "below range", below + 1
            elif e.salary > hi + 0.005:
                pos, above = "above range", above + 1
            rows.append(EmployeePay(id=e.id, level=level, group=e.group, salary=e.salary,
                                    compa_ratio=_r(cr, 3), position=pos,
                                    cost_to_minimum=_r(max(0.0, lo - e.salary))))
        bands.append(Band(level=level, headcount=len(emps), minimum=_r(lo), midpoint=_r(mid),
                          maximum=_r(hi), midpoint_source=src, below_min=below,
                          above_max=above, avg_compa_ratio=_r(statistics.mean(crs), 3)))
    cost = sum(r.cost_to_minimum for r in rows)

    grouped: dict[str, list[EmployeePay]] = defaultdict(list)
    for r in rows:
        if r.group:
            grouped[r.group].append(r)
    groups: list[GroupGap] = []
    ref: str | None = None
    ins: list[str] = []
    if len(grouped) >= 2:
        ref = max(grouped, key=lambda g: (len(grouped[g]), g))
        ref_mean = statistics.mean(r.salary for r in grouped[ref])
        for g, members in sorted(grouped.items(), key=lambda kv: -len(kv[1])):
            mean = statistics.mean(r.salary for r in members)
            # Adjusted: compare compa-ratios within the same levels only.
            diffs: list[float] = []
            weights: list[int] = []
            for level in {m.level for m in members}:
                mine = [m.compa_ratio for m in members if m.level == level]
                theirs = [m.compa_ratio for m in grouped[ref] if m.level == level]
                if mine and theirs:
                    diffs.append((statistics.mean(theirs) - statistics.mean(mine))
                                 / statistics.mean(theirs) * 100)
                    weights.append(len(mine))
            adj = (sum(d * w for d, w in zip(diffs, weights, strict=True)) / sum(weights)
                   if weights and g != ref else (0.0 if g == ref else None))
            groups.append(GroupGap(group=g, headcount=len(members), mean_salary=_r(mean),
                                   median_salary=_r(statistics.median(r.salary
                                                                      for r in members)),
                                   raw_gap_pct=_r((ref_mean - mean) / ref_mean * 100, 1),
                                   adjusted_gap_pct=_r(adj, 1) if adj is not None else None,
                                   small_sample=len(members) < 5))
        for gap in groups:
            if gap.group == ref:
                continue
            if gap.adjusted_gap_pct is not None and abs(gap.adjusted_gap_pct) >= 5:
                ins.append(f"{gap.group} earn {abs(gap.adjusted_gap_pct):.1f}% "
                           f"{'less' if gap.adjusted_gap_pct > 0 else 'more'} than {ref} at "
                           "the same levels: investigate pay decisions in those bands.")
            elif abs(gap.raw_gap_pct) >= 5:
                ins.append(f"{gap.group} have a {gap.raw_gap_pct:+.1f}% raw gap vs {ref}, but "
                           "it mostly disappears within levels: the gap is about "
                           "representation across levels, not like-for-like pay.")
        if any(gap.small_sample for gap in groups):
            ins.append("Some groups have fewer than 5 people; treat their gaps as indicative.")
    below_n = sum(b.below_min for b in bands)
    if below_n:
        ins.append(f"{below_n} employee(s) are below band minimum; lifting them costs "
                   f"{cost:,.0f} a year.")
    above_n = sum(b.above_max for b in bands)
    if above_n:
        ins.append(f"{above_n} employee(s) are above band maximum: consider promotion paths "
                   "or lump-sum awards instead of base increases.")
    if not ins:
        ins.append("Everyone is within band and no material gaps were found.")
    rows.sort(key=lambda r: (r.compa_ratio, r.id))
    return PayEquityOutput(bands=bands, employees=rows, reference_group=ref, groups=groups,
                           cost_to_bring_to_minimum=_r(cost), insights=ins)


# ============================================================================= attrition
class StaffRecord(ToolInput):
    id: str = Field(min_length=1, max_length=80, description="Employee id or name.")
    team: str = Field(default="All", max_length=80, description="Team or department.")
    hire_date: dt.date = Field(description="Start date, YYYY-MM-DD.")
    exit_date: dt.date | None = Field(default=None, description="Leaving date, YYYY-MM-DD, "
                                                                "if they left.")
    exit_type: Literal["voluntary", "involuntary"] | None = Field(
        default=None, description="Resigned (voluntary) or let go (involuntary).")
    regretted: bool | None = Field(default=None, description="Whether the company wanted to "
                                                             "keep them.")
    salary: float | None = Field(default=None, gt=0, le=1e9, description="Annual salary, "
                                                                         "optional.")

    @model_validator(mode="after")
    def _order(self) -> StaffRecord:
        if self.exit_date and self.exit_date < self.hire_date:
            raise ValueError("exit_date is before hire_date")
        return self


class AttritionInput(ToolInput):
    employees: list[StaffRecord] = Field(min_length=1, max_length=20000,
                                         description="Current and former employees.")
    period_start: dt.date = Field(description="Start of the period to analyse, YYYY-MM-DD.")
    period_end: dt.date = Field(description="End of the period, YYYY-MM-DD.")
    replacement_cost_pct: float = Field(default=33, ge=0, le=300,
                                        description="Cost to replace a leaver, % of annual "
                                                    "salary (recruiting, ramp-up, lost "
                                                    "output).")

    @model_validator(mode="after")
    def _period(self) -> AttritionInput:
        if self.period_end <= self.period_start:
            raise ValueError("period_end must be after period_start")
        return self


class TeamAttrition(ToolOutput):
    team: str
    avg_headcount: float
    leavers: int
    attrition_pct: float
    voluntary_pct: float
    flag: bool


class TenureBucket(ToolOutput):
    label: str
    leavers: int
    share_pct: float


class AttritionOutput(ToolOutput):
    period_days: int
    headcount_start: int
    headcount_end: int
    hires: int
    leavers: int
    attrition_pct: float
    voluntary_pct: float
    involuntary_pct: float
    regretted_pct: float | None
    first_year_retention_pct: float | None
    turnover_cost: float | None
    teams: list[TeamAttrition]
    tenure_at_exit: list[TenureBucket]
    insights: list[str]


class AttritionAnalyzerTool(Tool[AttritionInput, AttritionOutput]):
    name = "attrition_analyzer"
    description = ("Analyse employee turnover over a period: annualised attrition overall and "
                   "by team, voluntary vs involuntary vs regretted, tenure at exit (early "
                   "leavers point to hiring or onboarding problems), first-year retention of "
                   "hires, and the estimated cost of turnover.")
    input_model = AttritionInput
    output_model = AttritionOutput
    category = "people"

    async def run(self, args: AttritionInput, ctx: ToolContext) -> AttritionOutput:
        return analyze_attrition(args)


_TENURE: list[tuple[str, int]] = [("Under 90 days", 90), ("3-12 months", 365),
                                  ("1-2 years", 730), ("2-5 years", 1826), ("5+ years", 10**7)]


def _active(e: StaffRecord, d: dt.date) -> bool:
    return e.hire_date <= d and (e.exit_date is None or e.exit_date > d)


def analyze_attrition(a: AttritionInput) -> AttritionOutput:
    s, e_ = a.period_start, a.period_end
    days = (e_ - s).days
    ann = 365 / days

    def stats(emps: list[StaffRecord]) -> tuple[float, list[StaffRecord]]:
        start = sum(_active(x, s) for x in emps)
        end = sum(_active(x, e_) for x in emps)
        left = [x for x in emps if x.exit_date and s < x.exit_date <= e_]
        return (start + end) / 2, left

    avg, left = stats(a.employees)
    if avg == 0:
        raise ToolError("Nobody was employed during the period.", code="invalid_arguments")

    def rate(n: int, base: float) -> float:
        return n / base * ann * 100 if base else 0.0

    vol = [x for x in left if x.exit_type == "voluntary"]
    inv = [x for x in left if x.exit_type == "involuntary"]
    known_reg = [x for x in left if x.regretted is not None]
    reg = [x for x in known_reg if x.regretted]
    overall = rate(len(left), avg)
    teams: list[TeamAttrition] = []
    by_team: dict[str, list[StaffRecord]] = defaultdict(list)
    for x in a.employees:
        by_team[x.team].append(x)
    for team, emps in sorted(by_team.items()):
        t_avg, t_left = stats(emps)
        if t_avg == 0 and not t_left:
            continue
        t_rate = rate(len(t_left), t_avg)
        teams.append(TeamAttrition(team=team, avg_headcount=_r(t_avg, 1), leavers=len(t_left),
                                   attrition_pct=_r(t_rate, 1),
                                   voluntary_pct=_r(rate(sum(1 for x in t_left
                                                             if x.exit_type == "voluntary"),
                                                         t_avg), 1),
                                   flag=t_avg >= 3 and t_rate >= max(1.5 * overall, 10)))
    teams.sort(key=lambda t: -t.attrition_pct)
    buckets = [0] * len(_TENURE)
    for x in left:
        assert x.exit_date is not None
        ten = (x.exit_date - x.hire_date).days
        buckets[next(i for i, (_, lim) in enumerate(_TENURE) if ten < lim)] += 1
    tenure = [TenureBucket(label=lbl, leavers=n,
                           share_pct=_r(n / len(left) * 100, 1) if left else 0.0)
              for (lbl, _), n in zip(_TENURE, buckets, strict=True)]
    # First-year retention: hires at least a year before period end, still there a year on.
    cohort = [x for x in a.employees if x.hire_date <= e_ - timedelta(days=365)
              and x.hire_date >= s - timedelta(days=365 * 2)]
    fyr = (sum(1 for x in cohort if x.exit_date is None
               or (x.exit_date - x.hire_date).days >= 365) / len(cohort) * 100
           if cohort else None)
    salaries = [x.salary for x in a.employees if x.salary]
    avg_sal = statistics.mean(salaries) if salaries else None
    cost = (sum((x.salary or avg_sal or 0) for x in left) * a.replacement_cost_pct / 100
            if avg_sal else None)
    hires = sum(1 for x in a.employees if s < x.hire_date <= e_)
    ins = [f"Annualised attrition {overall:.1f}% ({len(left)} leaver(s) on an average "
           f"headcount of {avg:.1f})."]
    if vol:
        ins.append(f"Voluntary attrition is {rate(len(vol), avg):.1f}%; under about 10% a "
                   "year is typical for healthy small companies.")
    flagged = [t for t in teams if t.flag]
    if flagged:
        ins.append("Hotspots: " + ", ".join(f"{t.team} ({t.attrition_pct:.0f}%)"
                                            for t in flagged) + ". Run stay interviews and "
                   "check management, workload and pay in these teams.")
    if left and buckets[0] + buckets[1] >= len(left) / 2:
        ins.append(f"{buckets[0] + buckets[1]} of {len(left)} leavers went within their "
                   "first year: review role expectations at hiring and onboarding.")
    if cost:
        ins.append(f"Estimated turnover cost {cost:,.0f} at {a.replacement_cost_pct:g}% of "
                   "salary per leaver.")
    return AttritionOutput(period_days=days,
                           headcount_start=sum(_active(x, s) for x in a.employees),
                           headcount_end=sum(_active(x, e_) for x in a.employees), hires=hires,
                           leavers=len(left), attrition_pct=_r(overall, 1),
                           voluntary_pct=_r(rate(len(vol), avg), 1),
                           involuntary_pct=_r(rate(len(inv), avg), 1),
                           regretted_pct=_r(len(reg) / len(known_reg) * 100, 1)
                           if known_reg else None,
                           first_year_retention_pct=_r(fyr, 1) if fyr is not None else None,
                           turnover_cost=_r(cost) if cost else None, teams=teams,
                           tenure_at_exit=tenure, insights=ins)


# ===================================================================== recruiting funnel
class Opening(ToolInput):
    role: str = Field(min_length=1, max_length=120, description="Role title.")
    hires: int = Field(ge=1, le=1000, description="People to hire for this role.")
    start_by: dt.date = Field(description="Date they should start, YYYY-MM-DD.")


class FunnelStage(ToolInput):
    name: str = Field(min_length=1, max_length=60, description="Stage name, e.g. Phone screen.")
    pass_rate_pct: float = Field(gt=0, le=100, description="Share of candidates entering the "
                                                           "stage who pass it, %.")
    days: float = Field(ge=0, le=180, description="Typical days candidates spend in it.")
    interview_hours: float = Field(default=0, ge=0, le=40,
                                   description="Interviewer hours per candidate at this stage.")


_DEFAULT_STAGES = [
    FunnelStage(name="Application review", pass_rate_pct=25, days=5, interview_hours=0.1),
    FunnelStage(name="Recruiter screen", pass_rate_pct=50, days=5, interview_hours=0.5),
    FunnelStage(name="Interviews", pass_rate_pct=35, days=12, interview_hours=4),
    FunnelStage(name="Offer accepted", pass_rate_pct=80, days=7, interview_hours=0.5),
]


class RecruitingInput(ToolInput):
    openings: list[Opening] = Field(min_length=1, max_length=200,
                                    description="Roles to hire for.")
    stages: list[FunnelStage] = Field(default_factory=lambda: list(_DEFAULT_STAGES),
                                      min_length=1, max_length=10,
                                      description="Funnel stages in order. The last one ends "
                                                  "in an accepted offer. Default: review 25%, "
                                                  "screen 50%, interviews 35%, offer 80%.")
    notice_period_days: int = Field(default=30, ge=0, le=180,
                                    description="Days between offer acceptance and start.")
    sourcing_days: int = Field(default=10, ge=0, le=180,
                               description="Days to build the applicant pool after a req "
                                           "opens.")
    hires_per_recruiter_per_month: float = Field(default=4, gt=0, le=50,
                                                 description="Hires one recruiter can close "
                                                             "a month.")
    as_of: dt.date | None = Field(default=None, description="Planning date; default today.")


class RoleFunnel(ToolOutput):
    role: str
    hires: int
    stage_counts: list[int]
    applicants_needed: int
    interviewer_hours: float
    time_to_fill_days: int
    open_by: str
    status: Literal["on track", "open now", "late"]
    days_late: int


class RecruitingOutput(ToolOutput):
    stage_names: list[str]
    funnel_yield_pct: float
    time_to_fill_days: int
    roles: list[RoleFunnel]
    total_hires: int
    total_applicants: int
    total_interviewer_hours: float
    recruiters_needed: int
    insights: list[str]


class RecruitingFunnelTool(Tool[RecruitingInput, RecruitingOutput]):
    name = "recruiting_funnel"
    description = ("Plan hiring backwards from start dates: applicants needed at each funnel "
                   "stage, time to fill, the date each req must open, which roles are already "
                   "late, interviewer hours and recruiters needed.")
    input_model = RecruitingInput
    output_model = RecruitingOutput
    category = "people"

    async def run(self, args: RecruitingInput, ctx: ToolContext) -> RecruitingOutput:
        return plan_recruiting(args)


def plan_recruiting(a: RecruitingInput) -> RecruitingOutput:
    today = a.as_of or _today()
    yield_ = math.prod(s.pass_rate_pct / 100 for s in a.stages)
    ttf = round(a.sourcing_days + sum(s.days for s in a.stages) + a.notice_period_days)
    roles: list[RoleFunnel] = []
    for o in a.openings:
        # Back-solve: candidates entering stage k so that enough pass every later stage.
        counts: list[int] = []
        need = float(o.hires)
        for st in reversed(a.stages):
            need = math.ceil(need / (st.pass_rate_pct / 100) - 1e-9)
            counts.append(int(need))
        counts.reverse()
        hours = sum(c * s.interview_hours for c, s in zip(counts, a.stages, strict=True))
        open_by = o.start_by - timedelta(days=ttf)
        late = (today - open_by).days
        status: Literal["on track", "open now", "late"] = (
            "late" if late > 7 else "open now" if late >= -14 else "on track")
        roles.append(RoleFunnel(role=o.role, hires=o.hires, stage_counts=counts,
                                applicants_needed=counts[0], interviewer_hours=_r(hours, 1),
                                time_to_fill_days=ttf, open_by=open_by.isoformat(),
                                status=status, days_late=max(0, late)))
    roles.sort(key=lambda r: r.open_by)
    total = sum(r.hires for r in roles)
    last = max(o.start_by for o in a.openings)
    months = max(1.0, (last - today).days / 30.4)
    recruiters = math.ceil(total / (a.hires_per_recruiter_per_month * months) - 1e-9)
    ins = [f"End-to-end yield is {yield_ * 100:.1f}%: about {1 / yield_:.0f} applicants per "
           f"hire, and {ttf} days from opening a req to a start date."]
    behind = [r for r in roles if r.status == "late"]
    if behind:
        ins.append("Already late: " + ", ".join(f"{r.role} ({r.days_late} days)"
                                                for r in behind[:5]) + ". Open them now and "
                   "consider agencies, referrals or contractors to bridge the gap.")
    worst = min(a.stages, key=lambda s: s.pass_rate_pct)
    ins.append(f"The tightest stage is {worst.name} ({worst.pass_rate_pct:g}% pass). Better "
               "targeting or a clearer job spec here cuts applicants needed the most.")
    hrs = sum(r.interviewer_hours for r in roles)
    ins.append(f"Interview load: {hrs:,.0f} interviewer hours in total; spread it across the "
               "team before the busiest weeks.")
    return RecruitingOutput(stage_names=[s.name for s in a.stages],
                            funnel_yield_pct=_r(yield_ * 100, 2), time_to_fill_days=ttf,
                            roles=roles, total_hires=total,
                            total_applicants=sum(r.applicants_needed for r in roles),
                            total_interviewer_hours=_r(hrs, 1), recruiters_needed=recruiters,
                            insights=ins)


# ======================================================================== shift scheduler
_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class Shift(ToolInput):
    id: str = Field(min_length=1, max_length=40, description="Shift id, e.g. MON-AM.")
    day: str = Field(min_length=3, max_length=10, description="Weekday (Mon..Sun) or a date "
                                                              "YYYY-MM-DD; use one style for "
                                                              "all shifts.")
    start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="Start time HH:MM.")
    end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
                     description="End time HH:MM; earlier than start means overnight.")
    required: int = Field(ge=1, le=100, description="People needed on this shift.")
    skill: str | None = Field(default=None, max_length=40,
                              description="Skill every person on it must have, optional.")


class Staff(ToolInput):
    name: str = Field(min_length=1, max_length=80, description="Person's name.")
    max_hours: float = Field(gt=0, le=80, description="Most hours they can work in the "
                                                      "schedule.")
    available_days: list[str] = Field(default_factory=list, max_length=31,
                                      description="Days they can work (same style as shift "
                                                  "days); empty means any day.")
    skills: list[str] = Field(default_factory=list, max_length=20,
                              description="Skills they have.")
    hourly_rate: float | None = Field(default=None, gt=0, le=10_000,
                                      description="Hourly cost, optional.")
    unavailable_shifts: list[str] = Field(default_factory=list, max_length=200,
                                          description="Shift ids they cannot work.")


class ScheduleInput(ToolInput):
    shifts: list[Shift] = Field(min_length=1, max_length=300, description="Shifts to cover.")
    staff: list[Staff] = Field(min_length=1, max_length=200, description="People available.")
    min_rest_hours: float = Field(default=10, ge=0, le=48,
                                  description="Minimum hours off between two shifts.")
    max_shifts_per_day: int = Field(default=1, ge=1, le=3,
                                    description="Most shifts one person works per day.")


class ShiftAssignment(ToolOutput):
    shift_id: str
    day: str
    start: str
    end: str
    hours: float
    required: int
    assigned: list[str]
    unfilled: int
    reason: str | None


class StaffLoad(ToolOutput):
    name: str
    shifts: int
    hours: float
    max_hours: float
    utilisation_pct: float
    cost: float | None


class ScheduleOutput(ToolOutput):
    assignments: list[ShiftAssignment]
    staff: list[StaffLoad]
    coverage_pct: float
    unfilled_slots: int
    total_hours: float
    total_cost: float | None
    hours_spread: float
    insights: list[str]


class ShiftSchedulerTool(Tool[ScheduleInput, ScheduleOutput]):
    name = "shift_scheduler"
    description = ("Build a staff rota: assign people to shifts respecting availability, "
                   "skills, maximum hours, minimum rest between shifts and shifts per day, "
                   "filling the hardest-to-staff shifts first and spreading hours fairly. "
                   "Reports gaps with the reason, hours and cost per person.")
    input_model = ScheduleInput
    output_model = ScheduleOutput
    category = "people"

    async def run(self, args: ScheduleInput, ctx: ToolContext) -> ScheduleOutput:
        return build_schedule(args)


def _day_index(day: str) -> tuple[int, str]:
    d = day.strip().lower()
    if d[:3] in _DAYS and not d[:1].isdigit():
        return _DAYS.index(d[:3]), d[:3]
    try:
        return dt.date.fromisoformat(d).toordinal(), d
    except ValueError:
        raise ToolError(f"Unrecognised day '{day}'. Use Mon..Sun or YYYY-MM-DD.",
                        code="invalid_arguments") from None


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def build_schedule(a: ScheduleInput) -> ScheduleOutput:
    styles = {s.day.strip()[:1].isdigit() for s in a.shifts}
    if len(styles) > 1:
        raise ToolError("Mix of weekday names and dates in shift days; use one style.",
                        code="invalid_arguments")
    if len({s.id for s in a.shifts}) != len(a.shifts):
        raise ToolError("Shift ids must be unique.", code="invalid_arguments")
    info: dict[str, tuple[int, int, int, str]] = {}
    for s in a.shifts:
        idx, key = _day_index(s.day)
        st, en = _minutes(s.start), _minutes(s.end)
        if en <= st:
            en += 24 * 60
        info[s.id] = (idx * 1440 + st, idx * 1440 + en, idx, key)
    staff_days = {p.name: {_day_index(d)[1] for d in p.available_days} for p in a.staff}
    load: dict[str, list[str]] = {p.name: [] for p in a.staff}
    hours: dict[str, float] = dict.fromkeys(load, 0.0)
    person = {p.name: p for p in a.staff}

    def eligible(p: Staff, s: Shift, check_load: bool) -> str | None:
        start, end, idx, key = info[s.id]
        if staff_days[p.name] and key not in staff_days[p.name]:
            return "availability"
        if s.id in p.unavailable_shifts:
            return "availability"
        if s.skill and s.skill.lower() not in {k.lower() for k in p.skills}:
            return "skill"
        if not check_load:
            return None
        if hours[p.name] + (end - start) / 60 > p.max_hours + 1e-9:
            return "hours cap"
        same_day = 0
        for other in load[p.name]:
            o_start, o_end, o_idx, _ = info[other]
            if o_idx == idx:
                same_day += 1
            gap = max(start - o_end, o_start - end) / 60
            if gap < (a.min_rest_hours if o_idx != idx else 0) or (o_start < end and
                                                                   start < o_end):
                return "rest or overlap"
        if same_day >= a.max_shifts_per_day:
            return "shifts per day"
        return None

    # Scarcity first: shifts with the fewest eligible people per required slot.
    def scarcity(s: Shift) -> tuple[float, int, str]:
        n = sum(1 for p in a.staff if eligible(p, s, False) is None)
        return n / s.required, info[s.id][0], s.id

    assigned: dict[str, list[str]] = {s.id: [] for s in a.shifts}
    reasons: dict[str, str] = {}
    for s in sorted(a.shifts, key=scarcity):
        for _ in range(s.required):
            cands = [p for p in a.staff if p.name not in assigned[s.id]
                     and eligible(p, s, True) is None]
            if not cands:
                why = _most_common([eligible(p, s, True) for p in a.staff
                                    if p.name not in assigned[s.id]])
                reasons[s.id] = {"availability": "nobody available that day",
                                 "skill": f"nobody else with skill '{s.skill}'",
                                 "hours cap": "everyone eligible is at their hours cap",
                                 "rest or overlap": "minimum rest or overlapping shifts",
                                 "shifts per day": "everyone eligible already works that "
                                                   "day"}.get(why, "no eligible staff")
                break
            cands.sort(key=lambda p: (hours[p.name] / p.max_hours, p.hourly_rate or 0,
                                      p.name))
            pick = cands[0]
            assigned[s.id].append(pick.name)
            load[pick.name].append(s.id)
            hours[pick.name] += (info[s.id][1] - info[s.id][0]) / 60
    rows: list[ShiftAssignment] = []
    for s in sorted(a.shifts, key=lambda s: (info[s.id][0], s.id)):
        h = (info[s.id][1] - info[s.id][0]) / 60
        rows.append(ShiftAssignment(shift_id=s.id, day=s.day, start=s.start, end=s.end,
                                    hours=_r(h), required=s.required,
                                    assigned=sorted(assigned[s.id]),
                                    unfilled=s.required - len(assigned[s.id]),
                                    reason=reasons.get(s.id)))
    loads = [StaffLoad(name=n, shifts=len(load[n]), hours=_r(hours[n]),
                       max_hours=person[n].max_hours,
                       utilisation_pct=_r(hours[n] / person[n].max_hours * 100, 1),
                       cost=_cost(hours[n], person[n].hourly_rate)) for n in load]
    loads.sort(key=lambda x: (-x.hours, x.name))
    slots = sum(s.required for s in a.shifts)
    unfilled = sum(r.unfilled for r in rows)
    costs = [x.cost for x in loads if x.cost is not None]
    spread = statistics.pstdev([x.hours for x in loads]) if len(loads) > 1 else 0.0
    ins = [f"{slots - unfilled} of {slots} slots filled ({(slots - unfilled) / slots * 100:.0f}%"
           f" coverage) using {sum(hours.values()):,.1f} staff hours."]
    if unfilled:
        gaps = [r for r in rows if r.unfilled]
        ins.append("Gaps: " + "; ".join(f"{r.shift_id} short {r.unfilled} ({r.reason})"
                                        for r in gaps[:5]) + ". Hire, cross-train or adjust "
                   "availability for these.")
    idle = [x.name for x in loads if x.shifts == 0]
    if idle:
        ins.append("Not scheduled: " + ", ".join(idle[:8]) + ".")
    if costs:
        ins.append(f"Labour cost {sum(costs):,.0f} for the rota.")
    return ScheduleOutput(assignments=rows, staff=loads,
                          coverage_pct=_r((slots - unfilled) / slots * 100, 1),
                          unfilled_slots=unfilled, total_hours=_r(sum(hours.values())),
                          total_cost=_r(sum(costs)) if costs else None,
                          hours_spread=_r(spread), insights=ins)


def _cost(hours: float, rate: float | None) -> float | None:
    return _r(hours * rate) if rate else None


def _most_common(items: list[str | None]) -> str:
    counts: dict[str, int] = defaultdict(int)
    for i in items:
        if i:
            counts[i] += 1
    return max(counts, key=lambda k: counts[k]) if counts else ""
