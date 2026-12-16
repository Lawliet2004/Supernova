"""Strategy and planning tools.

Deterministic Python; the project simulation takes a seed so results are reproducible.

| tool              | technique                                                               |
|-------------------|-------------------------------------------------------------------------|
| decision_matrix   | weighted multi-criteria scoring, Pareto dominance, weight sensitivity   |
| market_sizing     | TAM / SAM / SOM, top-down and bottom-up, reconciliation, ramp           |
| project_estimator | PERT three-point estimates, critical path (CPM), Monte Carlo schedule   |
| okr_scorer        | key-result progress, pace vs time elapsed, projected end-of-period score|
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from statistics import NormalDist
from typing import Literal

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


# ========================================================================= decision matrix
class Criterion(ToolInput):
    name: str = Field(min_length=1, max_length=60, description="Criterion, e.g. Cost.")
    weight: float = Field(gt=0, le=100, description="Relative importance (any scale).")
    direction: Literal["higher_better", "lower_better"] = Field(
        default="higher_better", description="Whether a higher raw value is better (quality) "
                                             "or worse (cost, risk, time).")
    scores: list[float] = Field(min_length=2, max_length=20,
                                description="Raw value for each option, in the same order as "
                                            "options (e.g. price in $, or a 1-10 rating).")


class DecisionInput(ToolInput):
    options: list[str] = Field(min_length=2, max_length=20,
                               description="Options being compared, e.g. vendors or plans.")
    criteria: list[Criterion] = Field(min_length=1, max_length=20,
                                      description="Criteria with weights and a raw score per "
                                                  "option.")

    @model_validator(mode="after")
    def _shape(self) -> DecisionInput:
        if len({o.strip().lower() for o in self.options}) != len(self.options):
            raise ValueError("option names must be unique")
        for c in self.criteria:
            if len(c.scores) != len(self.options):
                raise ValueError(f"criterion '{c.name}' needs one score per option "
                                 f"({len(self.options)})")
        return self


class RankedOption(ToolOutput):
    option: str
    score: float
    rank: int
    strengths: list[str]
    weaknesses: list[str]


class Sensitivity(ToolOutput):
    criterion: str
    weight_share_pct: float
    flips_winner_at: str | None
    new_winner: str | None


class DecisionOutput(ToolOutput):
    ranking: list[RankedOption]
    winner: str
    margin_points: float
    robust: bool
    sensitivity: list[Sensitivity]
    dominated: list[str]
    insights: list[str]


class DecisionMatrixTool(Tool[DecisionInput, DecisionOutput]):
    name = "decision_matrix"
    description = ("Compare options (vendors, hires, locations, plans) on weighted criteria. "
                   "Normalises raw values (cost can be 'lower is better'), ranks the options, "
                   "flags options that are beaten on every criterion, and tests how much a "
                   "weight must change before the winner changes.")
    input_model = DecisionInput
    output_model = DecisionOutput
    category = "strategy"

    async def run(self, args: DecisionInput, ctx: ToolContext) -> DecisionOutput:
        return decide(args)


def _normalised(a: DecisionInput) -> list[list[float]]:
    rows = []
    for c in a.criteria:
        lo, hi = min(c.scores), max(c.scores)
        if hi == lo:
            rows.append([1.0] * len(c.scores))
            continue
        span = hi - lo
        rows.append([(v - lo) / span if c.direction == "higher_better" else (hi - v) / span
                     for v in c.scores])
    return rows


def _totals(norm: list[list[float]], weights: list[float]) -> list[float]:
    wsum = sum(weights)
    n = len(norm[0])
    return [sum(norm[c][o] * weights[c] for c in range(len(weights))) / wsum * 100
            for o in range(n)]


def _top(scores: list[float]) -> int:
    return max(range(len(scores)), key=lambda i: (scores[i], -i))


def decide(a: DecisionInput) -> DecisionOutput:
    norm = _normalised(a)
    weights = [c.weight for c in a.criteria]
    totals = _totals(norm, weights)
    order = sorted(range(len(a.options)), key=lambda i: -totals[i])
    win = order[0]
    margin = totals[win] - totals[order[1]]
    wsum = sum(weights)

    ranking = []
    for rank, i in enumerate(order, 1):
        strengths = [c.name for k, c in enumerate(a.criteria)
                     if norm[k][i] >= 0.999 and len(set(c.scores)) > 1]
        weaknesses = [c.name for k, c in enumerate(a.criteria)
                      if norm[k][i] <= 0.001 and len(set(c.scores)) > 1]
        ranking.append(RankedOption(option=a.options[i], score=_r(totals[i], 1), rank=rank,
                                    strengths=strengths, weaknesses=weaknesses))

    sensitivity: list[Sensitivity] = []
    robust = True
    factors = [x / 20 for x in range(0, 101)]  # 0x .. 5x the weight, in 0.05 steps
    for k, c in enumerate(a.criteria):
        flip_at: str | None = None
        new_winner: str | None = None
        # Search outward from 1x so the smallest change that flips the winner is reported.
        for f in sorted(factors, key=lambda f: abs(math.log(f)) if f else 99):
            w = list(weights)
            w[k] = c.weight * f
            if sum(w) == 0:
                continue
            t = _top(_totals(norm, w))
            if t != win:
                flip_at = f"{f:g}x weight"
                new_winner = a.options[t]
                if 0.5 <= f <= 2:
                    robust = False
                break
        sensitivity.append(Sensitivity(criterion=c.name,
                                       weight_share_pct=_r(c.weight / wsum * 100, 1),
                                       flips_winner_at=flip_at, new_winner=new_winner))

    dominated = []
    for i in range(len(a.options)):
        for j in range(len(a.options)):
            if i == j:
                continue
            if all(norm[k][j] >= norm[k][i] for k in range(len(a.criteria))) and any(
                    norm[k][j] > norm[k][i] for k in range(len(a.criteria))):
                dominated.append(a.options[i])
                break

    insights = [f"{a.options[win]} wins with {totals[win]:.1f}/100, "
                f"{margin:.1f} points ahead of {a.options[order[1]]}."]
    if margin < 5:
        insights.append("The top two are within 5 points: treat it as a tie and decide on "
                        "the criterion that matters most, or gather better data.")
    if robust:
        insights.append("The result is robust: halving or doubling any single weight does "
                        "not change the winner.")
    else:
        fragile = [s for s in sensitivity if s.flips_winner_at and s.new_winner]
        if fragile:
            s0 = fragile[0]
            insights.append(f"Sensitive to '{s0.criterion}': at {s0.flips_winner_at} the "
                            f"winner becomes {s0.new_winner}. Agree that weight explicitly.")
    if dominated:
        insights.append("Drop " + ", ".join(dominated) + ": another option is at least as "
                        "good on every criterion.")
    return DecisionOutput(ranking=ranking, winner=a.options[win], margin_points=_r(margin, 1),
                          robust=robust, sensitivity=sensitivity, dominated=dominated,
                          insights=insights)


# =========================================================================== market sizing
class MarketSizingInput(ToolInput):
    target_customers: float | None = Field(default=None, gt=0, le=1e12,
                                           description="Bottom-up: number of potential "
                                                       "customers (companies or people).")
    annual_price: float | None = Field(default=None, gt=0, le=1e10,
                                       description="Bottom-up: average annual revenue per "
                                                   "customer (ACV).")
    total_market_value: float | None = Field(default=None, gt=0, le=1e15,
                                             description="Top-down: total annual spend in the "
                                                         "market from an industry report.")
    serviceable_pct: float = Field(gt=0, le=100,
                                   description="Share of the total market you can actually "
                                               "serve (geography, segment, product fit), %.")
    obtainable_pct: float = Field(gt=0, le=100,
                                  description="Share of the serviceable market you can win "
                                              "by the end of the horizon, %.")
    years: int = Field(default=5, ge=1, le=15, description="Horizon to reach that share.")
    market_growth_pct: float = Field(default=0, ge=-50, le=200,
                                     description="Annual market growth, %.")

    @model_validator(mode="after")
    def _approach(self) -> MarketSizingInput:
        bottom = self.target_customers is not None and self.annual_price is not None
        if (self.target_customers is None) != (self.annual_price is None):
            raise ValueError("bottom-up sizing needs both target_customers and annual_price")
        if not bottom and self.total_market_value is None:
            raise ValueError("give target_customers and annual_price (bottom-up), "
                             "total_market_value (top-down), or both")
        return self


class Sizing(ToolOutput):
    approach: Literal["bottom_up", "top_down"]
    tam: float
    sam: float
    som: float


class SizingYear(ToolOutput):
    year: int
    tam: float
    sam: float
    som: float
    customers: float | None


class MarketSizingOutput(ToolOutput):
    approaches: list[Sizing]
    primary: Literal["bottom_up", "top_down"]
    gap_ratio: float | None
    customers_needed: float | None
    projection: list[SizingYear]
    insights: list[str]


class MarketSizingTool(Tool[MarketSizingInput, MarketSizingOutput]):
    name = "market_sizing"
    description = ("Size a market as TAM, SAM and SOM, bottom-up (customers x price) and/or "
                   "top-down (industry spend), reconcile the two, and project the obtainable "
                   "revenue year by year with market growth. Useful for pitch decks and "
                   "business plans.")
    input_model = MarketSizingInput
    output_model = MarketSizingOutput
    category = "strategy"

    async def run(self, args: MarketSizingInput, ctx: ToolContext) -> MarketSizingOutput:
        return size_market(args)


def size_market(a: MarketSizingInput) -> MarketSizingOutput:
    approaches: list[Sizing] = []
    sp, op = a.serviceable_pct / 100, a.obtainable_pct / 100
    if a.target_customers is not None and a.annual_price is not None:
        tam = a.target_customers * a.annual_price
        approaches.append(Sizing(approach="bottom_up", tam=_r(tam), sam=_r(tam * sp),
                                 som=_r(tam * sp * op)))
    if a.total_market_value is not None:
        tam = a.total_market_value
        approaches.append(Sizing(approach="top_down", tam=_r(tam), sam=_r(tam * sp),
                                 som=_r(tam * sp * op)))
    primary = approaches[0]
    gap = None
    insights: list[str] = []
    if len(approaches) == 2:
        bu, td = approaches
        gap = max(bu.tam, td.tam) / min(bu.tam, td.tam)
        insights.append(f"Bottom-up TAM is {bu.tam / td.tam * 100:.0f}% of the top-down "
                        "figure.")
        if gap > 3:
            insights.append("The two approaches differ by more than 3x: check the customer "
                            "count, the price, or what the industry report includes.")
    insights.append(f"SOM is {primary.som:,.0f} a year by year {a.years}"
                    + (" before market growth." if a.market_growth_pct else "."))
    g = 1 + a.market_growth_pct / 100
    projection = []
    for y in range(1, a.years + 1):
        tam_y = primary.tam * g ** y
        share = op * (y / a.years) ** 1.5  # slower start, then the ramp accelerates
        som_y = tam_y * sp * share
        projection.append(SizingYear(
            year=y, tam=_r(tam_y), sam=_r(tam_y * sp), som=_r(som_y),
            customers=_r(som_y / a.annual_price, 0) if a.annual_price else None))
    customers_needed = (primary.som / a.annual_price) if a.annual_price else None
    if customers_needed is not None:
        insights.append(f"Reaching SOM means about {customers_needed:,.0f} paying customers.")
    if a.obtainable_pct > 10:
        insights.append(f"An obtainable share above 10% ({a.obtainable_pct:g}%) is ambitious; "
                        "investors will ask what justifies it.")
    insights.append("Investors trust bottom-up sizing more: lead with it and use the top-down "
                    "figure as a sanity check.")
    return MarketSizingOutput(approaches=approaches, primary=primary.approach,
                              gap_ratio=_r(gap, 2) if gap else None,
                              customers_needed=_r(customers_needed, 0)
                              if customers_needed is not None else None,
                              projection=projection, insights=insights)


# ======================================================================= project estimator
class ProjectTask(ToolInput):
    id: str = Field(min_length=1, max_length=40, description="Short unique task id.")
    name: str | None = Field(default=None, max_length=120, description="Task description.")
    optimistic: float = Field(ge=0, le=10_000, description="Best-case duration (days).")
    most_likely: float = Field(ge=0, le=10_000, description="Most likely duration (days).")
    pessimistic: float = Field(ge=0, le=10_000, description="Worst-case duration (days).")
    depends_on: list[str] = Field(default_factory=list, max_length=50,
                                  description="Ids of tasks that must finish first.")

    @model_validator(mode="after")
    def _order(self) -> ProjectTask:
        if not self.optimistic <= self.most_likely <= self.pessimistic:
            raise ValueError(f"task {self.id}: need optimistic ≤ most_likely ≤ pessimistic")
        return self


class ProjectInput(ToolInput):
    tasks: list[ProjectTask] = Field(min_length=1, max_length=200,
                                     description="Tasks with three-point estimates and "
                                                 "dependencies.")
    deadline_days: float | None = Field(default=None, gt=0, le=100_000,
                                        description="Target duration in days, for the "
                                                    "probability of finishing on time.")
    start_date: date | None = Field(default=None,
                                    description="Optional YYYY-MM-DD start; durations are then "
                                                "treated as working days (Mon-Fri).")
    simulations: int = Field(default=3000, ge=200, le=20_000,
                             description="Monte Carlo runs.")
    seed: int = Field(default=42, description="Random seed, for reproducible results.")

    @model_validator(mode="after")
    def _ids(self) -> ProjectInput:
        ids = [t.id for t in self.tasks]
        if len(set(ids)) != len(ids):
            raise ValueError("task ids must be unique")
        return self


class TaskSchedule(ToolOutput):
    id: str
    name: str | None
    expected_days: float
    early_start: float
    early_finish: float
    slack_days: float
    critical: bool
    criticality_pct: float


class ProjectOutput(ToolOutput):
    expected_duration_days: float
    std_dev_days: float
    p50_days: float
    p80_days: float
    p95_days: float
    critical_path: list[str]
    deadline_probability_pct: float | None
    pert_deadline_probability_pct: float | None
    finish_date_p50: str | None
    finish_date_p80: str | None
    tasks: list[TaskSchedule]
    insights: list[str]


class ProjectEstimatorTool(Tool[ProjectInput, ProjectOutput]):
    name = "project_estimator"
    description = ("Estimate a project schedule from tasks with best / likely / worst-case "
                   "durations and dependencies. Finds the critical path, slack per task, "
                   "P50/P80/P95 durations by Monte Carlo, the chance of meeting a deadline, "
                   "and how often each task ends up critical.")
    input_model = ProjectInput
    output_model = ProjectOutput
    timeout_s = 20.0
    category = "strategy"

    async def run(self, args: ProjectInput, ctx: ToolContext) -> ProjectOutput:
        return estimate_project(args)


def _topo(tasks: list[ProjectTask]) -> list[int]:
    index = {t.id: i for i, t in enumerate(tasks)}
    for t in tasks:
        for d in t.depends_on:
            if d not in index:
                raise ToolError(f"Task {t.id} depends on unknown task '{d}'.",
                                code="invalid_arguments")
            if d == t.id:
                raise ToolError(f"Task {t.id} depends on itself.", code="invalid_arguments")
    indeg = [len(set(t.depends_on)) for t in tasks]
    children: list[list[int]] = [[] for _ in tasks]
    for i, t in enumerate(tasks):
        for d in set(t.depends_on):
            children[index[d]].append(i)
    queue = [i for i, n in enumerate(indeg) if n == 0]
    order: list[int] = []
    while queue:
        i = queue.pop(0)
        order.append(i)
        for c in children[i]:
            indeg[c] -= 1
            if indeg[c] == 0:
                queue.append(c)
    if len(order) != len(tasks):
        stuck = [tasks[i].id for i in range(len(tasks)) if i not in set(order)]
        raise ToolError("The dependencies contain a cycle involving: " + ", ".join(stuck[:10]),
                        code="invalid_arguments")
    return order


def _add_workdays(start: date, days: float) -> date:
    d, left = start, math.ceil(days - 1e-9)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    while left > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            left -= 1
    return d


def _sample(rng: random.Random, t: ProjectTask) -> float:
    o, m, p = t.optimistic, t.most_likely, t.pessimistic
    if p == o:
        return o
    alpha = 1 + 4 * (m - o) / (p - o)
    beta = 1 + 4 * (p - m) / (p - o)
    return o + rng.betavariate(alpha, beta) * (p - o)


def estimate_project(a: ProjectInput) -> ProjectOutput:
    tasks = a.tasks
    order = _topo(tasks)
    index = {t.id: i for i, t in enumerate(tasks)}
    deps = [[index[d] for d in set(t.depends_on)] for t in tasks]
    te = [(t.optimistic + 4 * t.most_likely + t.pessimistic) / 6 for t in tasks]
    var = [((t.pessimistic - t.optimistic) / 6) ** 2 for t in tasks]

    def forward(dur: list[float]) -> tuple[list[float], list[float], list[int]]:
        es, ef, pred = [0.0] * len(tasks), [0.0] * len(tasks), [-1] * len(tasks)
        for i in order:
            if deps[i]:
                p = max(deps[i], key=lambda d: ef[d])
                es[i], pred[i] = ef[p], p
            ef[i] = es[i] + dur[i]
        return es, ef, pred

    es, ef, pred = forward(te)
    total = max(ef)
    succ: list[list[int]] = [[] for _ in tasks]
    for i, ds in enumerate(deps):
        for d in ds:
            succ[d].append(i)
    lf = [total] * len(tasks)
    for i in reversed(order):
        if succ[i]:
            lf[i] = min(lf[s] - te[s] for s in succ[i])
    slack = [lf[i] - ef[i] for i in range(len(tasks))]
    end = max(range(len(tasks)), key=lambda i: ef[i])
    path = []
    node = end
    while node != -1:
        path.append(node)
        node = pred[node]
    path.reverse()
    sigma = math.sqrt(sum(var[i] for i in path))

    rng = random.Random(a.seed)  # noqa: S311 - simulation, not crypto
    finishes: list[float] = []
    crit = [0] * len(tasks)
    for _ in range(a.simulations):
        dur = [_sample(rng, t) for t in tasks]
        _, sef, spred = forward(dur)
        last = max(range(len(tasks)), key=lambda i: sef[i])
        finishes.append(sef[last])
        node = last
        while node != -1:
            crit[node] += 1
            node = spred[node]
    finishes.sort()

    def pct(q: float) -> float:
        return finishes[min(len(finishes) - 1, int(q * len(finishes)))]

    p50, p80, p95 = pct(0.5), pct(0.8), pct(0.95)
    mc_prob = pert_prob = None
    if a.deadline_days is not None:
        mc_prob = sum(f <= a.deadline_days for f in finishes) / len(finishes) * 100
        pert_prob = (NormalDist(total, sigma).cdf(a.deadline_days) * 100 if sigma
                     else (100.0 if total <= a.deadline_days else 0.0))

    schedule = [TaskSchedule(id=t.id, name=t.name, expected_days=_r(te[i], 1),
                             early_start=_r(es[i], 1), early_finish=_r(ef[i], 1),
                             slack_days=_r(max(0.0, slack[i]), 1), critical=slack[i] < 1e-6,
                             criticality_pct=_r(crit[i] / a.simulations * 100, 1))
                for i, t in enumerate(tasks)]
    insights = [f"Expected duration {total:.1f} days on the critical path "
                f"({' → '.join(tasks[i].id for i in path)}); plan for {p80:.0f} days to be "
                "80% sure."]
    if p50 > total + 0.5:
        insights.append(f"The simulation's median ({p50:.1f} days) is later than the PERT "
                        "estimate: parallel paths can each delay the finish (merge bias).")
    if mc_prob is not None and a.deadline_days is not None:
        insights.append(f"Chance of finishing within {a.deadline_days:g} days: {mc_prob:.0f}%."
                        + (" Cut scope or add people to critical tasks." if mc_prob < 50
                           else ""))
    hidden = [s for s in schedule if not s.critical and s.criticality_pct >= 25]
    if hidden:
        insights.append("Watch " + ", ".join(s.id for s in hidden[:5]) + ": not on the "
                        "expected critical path, but critical in at least 25% of simulations.")
    risky = max(range(len(tasks)), key=lambda i: var[i] if i in path else -1)
    if var[risky] > 0:
        insights.append(f"Biggest uncertainty on the critical path: {tasks[risky].id} "
                        f"(±{math.sqrt(var[risky]):.1f} days). Break it down or de-risk it "
                        "first.")
    f50 = f80 = None
    if a.start_date:
        f50 = _add_workdays(a.start_date, p50).isoformat()
        f80 = _add_workdays(a.start_date, p80).isoformat()
    return ProjectOutput(expected_duration_days=_r(total, 1), std_dev_days=_r(sigma, 1),
                         p50_days=_r(p50, 1), p80_days=_r(p80, 1), p95_days=_r(p95, 1),
                         critical_path=[tasks[i].id for i in path],
                         deadline_probability_pct=_r(mc_prob, 1) if mc_prob is not None
                         else None,
                         pert_deadline_probability_pct=_r(pert_prob, 1)
                         if pert_prob is not None else None,
                         finish_date_p50=f50, finish_date_p80=f80, tasks=schedule,
                         insights=insights)


# ============================================================================== OKR scorer
class KeyResult(ToolInput):
    name: str = Field(min_length=1, max_length=160, description="Key result.")
    start: float = Field(description="Value at the start of the period.")
    target: float = Field(description="Target value (can be lower than start, e.g. churn).")
    current: float = Field(description="Value today.")
    weight: float = Field(default=1, gt=0, le=100, description="Relative weight in the "
                                                               "objective.")

    @model_validator(mode="after")
    def _distinct(self) -> KeyResult:
        if self.start == self.target:
            raise ValueError(f"key result '{self.name}': target must differ from start")
        return self


class Objective(ToolInput):
    title: str = Field(min_length=1, max_length=160, description="Objective.")
    owner: str | None = Field(default=None, max_length=80, description="Owner, optional.")
    key_results: list[KeyResult] = Field(min_length=1, max_length=10,
                                         description="Measurable key results.")


class OkrInput(ToolInput):
    objectives: list[Objective] = Field(min_length=1, max_length=50,
                                        description="Objectives and their key results.")
    elapsed_pct: float | None = Field(default=None, ge=0, le=100,
                                      description="Share of the period that has passed, %, "
                                                  "for pace tracking (e.g. 50 at mid-quarter).")


Status = Literal["on_track", "at_risk", "off_track", "done"]


class KrScore(ToolOutput):
    name: str
    progress_pct: float
    score: float
    projected_score: float | None
    status: Status


class ObjectiveScore(ToolOutput):
    title: str
    owner: str | None
    score: float
    status: Status
    key_results: list[KrScore]


class OkrOutput(ToolOutput):
    objectives: list[ObjectiveScore]
    overall_score: float
    status_counts: dict[str, int]
    insights: list[str]


class OkrScorerTool(Tool[OkrInput, OkrOutput]):
    name = "okr_scorer"
    description = ("Score OKRs: progress of each key result from start to target (works for "
                   "targets that go down, like churn), weighted objective scores on the 0-1 "
                   "scale, pace against time elapsed, projected end-of-period score and "
                   "on-track / at-risk / off-track status.")
    input_model = OkrInput
    output_model = OkrOutput
    category = "strategy"

    async def run(self, args: OkrInput, ctx: ToolContext) -> OkrOutput:
        return score_okrs(args)


def _status(progress: float, elapsed: float | None) -> Status:
    if progress >= 1:
        return "done"
    if elapsed is None or elapsed <= 0:
        return "on_track" if progress >= 0.7 else "at_risk" if progress >= 0.4 else "off_track"
    gap = elapsed / 100 - progress
    return "on_track" if gap <= 0.1 else "at_risk" if gap <= 0.25 else "off_track"


def score_okrs(a: OkrInput) -> OkrOutput:
    objectives: list[ObjectiveScore] = []
    lagging: list[str] = []
    for obj in a.objectives:
        krs: list[KrScore] = []
        for kr in obj.key_results:
            progress = (kr.current - kr.start) / (kr.target - kr.start)
            score = max(0.0, min(1.0, progress))
            projected = None
            if a.elapsed_pct:
                projected = _r(max(0.0, min(1.5, progress / (a.elapsed_pct / 100))), 2)
            st = _status(progress, a.elapsed_pct)
            if st == "off_track":
                lagging.append(kr.name)
            krs.append(KrScore(name=kr.name, progress_pct=_r(progress * 100, 1),
                               score=_r(score, 2), projected_score=projected, status=st))
        wsum = sum(kr.weight for kr in obj.key_results)
        oscore = sum(k.score * kr.weight for k, kr in zip(krs, obj.key_results, strict=True)
                     ) / wsum
        ost = _status(oscore, a.elapsed_pct)
        objectives.append(ObjectiveScore(title=obj.title, owner=obj.owner, score=_r(oscore, 2),
                                         status=ost, key_results=krs))
    overall = sum(o.score for o in objectives) / len(objectives)
    counts = {s: sum(o.status == s for o in objectives)
              for s in ("done", "on_track", "at_risk", "off_track")}
    insights = [f"Overall score {overall:.2f} on the 0-1 scale"
                + (f" with {a.elapsed_pct:g}% of the period gone." if a.elapsed_pct is not None
                   else ". Add elapsed_pct to track pace.")]
    if lagging:
        insights.append("Off track: " + "; ".join(lagging[:5]) + ". Re-plan or re-scope these "
                        "in the next check-in.")
    if a.elapsed_pct is None or a.elapsed_pct >= 90:
        if overall > 0.9:
            insights.append("Scores above 0.9 at the end of a period usually mean the OKRs "
                            "were not ambitious enough; 0.6-0.7 is the usual stretch target.")
    done = sum(k.status == "done" for o in objectives for k in o.key_results)
    if done:
        insights.append(f"{done} key result(s) already hit target.")
    return OkrOutput(objectives=objectives, overall_score=_r(overall, 2), status_counts=counts,
                     insights=insights)
