"""Growth, fundraising and sales tools. Pure, deterministic maths."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Literal

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput
from app.tools.builtin.finance import CashRunwayInput, compute_cash_runway


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


# ------------------------------------------------------------------------ funding round
class FundingRoundInput(ToolInput):
    pre_money_valuation: float = Field(gt=0, le=1e13, description="Pre-money valuation.")
    investment: float = Field(gt=0, le=1e12, description="Amount raised in this round.")
    existing_shares: int = Field(default=10_000_000, gt=0, le=10**12,
                                 description="Fully diluted shares before the round.")
    existing_pool_shares: int = Field(default=0, ge=0, le=10**12,
                                      description="Unallocated option-pool shares already in "
                                                  "existing_shares.")
    target_pool_pct: float = Field(default=0, ge=0, le=30,
                                   description="Option pool size investors require post-money, "
                                               "% (created pre-money, 'option pool shuffle').")

    @model_validator(mode="after")
    def _pool(self) -> FundingRoundInput:
        if self.existing_pool_shares > self.existing_shares:
            raise ValueError("existing_pool_shares cannot exceed existing_shares")
        return self


class FundingRoundOutput(ToolOutput):
    post_money_valuation: float
    price_per_share: float
    investor_shares: int
    investor_pct: float
    new_pool_shares: int
    pool_pct_post: float
    existing_holders_pct_post: float
    dilution_of_existing_pct: float
    effective_pre_money: float
    total_shares_post: int
    notes: list[str]


class FundingRoundTool(Tool[FundingRoundInput, FundingRoundOutput]):
    name = "funding_round"
    description = ("Model a priced equity round: post-money, share price, investor ownership, "
                   "dilution and the effect of an option-pool top-up created pre-money.")
    input_model = FundingRoundInput
    output_model = FundingRoundOutput
    category = "fundraising"

    async def run(self, args: FundingRoundInput, ctx: ToolContext) -> FundingRoundOutput:
        return compute_funding_round(args)


def compute_funding_round(a: FundingRoundInput) -> FundingRoundOutput:
    post = a.pre_money_valuation + a.investment
    k = a.target_pool_pct / 100 * post / a.pre_money_valuation
    if k >= 1:
        raise ToolError("That option pool is larger than the pre-money company.",
                        code="invalid_arguments")
    new_pool = max(0.0, (k * a.existing_shares - a.existing_pool_shares) / (1 - k))
    pre_shares = a.existing_shares + new_pool
    price = a.pre_money_valuation / pre_shares
    investor = a.investment / price
    total = pre_shares + investor
    existing_non_pool = a.existing_shares - a.existing_pool_shares
    notes: list[str] = []
    if new_pool > 0:
        effective = a.pre_money_valuation - new_pool * price
        notes.append(f"The {a.target_pool_pct:g}% pool top-up is carved out of the pre-money, "
                     f"lowering the effective pre-money to {effective:,.0f}.")
    if a.investment / post > 0.3:
        notes.append("Selling more than 30% in one round is unusually high dilution.")
    return FundingRoundOutput(
        post_money_valuation=_r(post),
        price_per_share=round(price, 6),
        investor_shares=round(investor),
        investor_pct=_r(investor / total * 100),
        new_pool_shares=round(new_pool),
        pool_pct_post=_r((a.existing_pool_shares + new_pool) / total * 100),
        existing_holders_pct_post=_r(existing_non_pool / total * 100),
        dilution_of_existing_pct=_r((1 - a.existing_shares / total) * 100),
        effective_pre_money=_r(a.pre_money_valuation - new_pool * price),
        total_shares_post=round(total),
        notes=notes,
    )


# ------------------------------------------------------------------------------ NPV / IRR
class NpvInput(ToolInput):
    cash_flows: list[float] = Field(min_length=2, max_length=240,
                                    description="Cash flow per period starting at period 0 "
                                                "(usually a negative investment), e.g. "
                                                "[-10000, 3000, 4000, 5000].")
    discount_rate_pct: float = Field(ge=-50, le=100,
                                     description="Discount rate per period, % (e.g. 10).")
    period: Literal["year", "quarter", "month"] = Field(default="year",
                                                        description="Length of one period.")


class NpvOutput(ToolOutput):
    npv: float
    irr_pct: float | None
    payback_periods: float | None
    discounted_payback_periods: float | None
    profitability_index: float | None
    period: str
    verdict: str


class NpvIrrTool(Tool[NpvInput, NpvOutput]):
    name = "npv_irr"
    description = ("Appraise an investment from its cash flows: net present value, internal "
                   "rate of return, payback and discounted payback, profitability index.")
    input_model = NpvInput
    output_model = NpvOutput
    category = "finance"

    async def run(self, args: NpvInput, ctx: ToolContext) -> NpvOutput:
        return compute_npv(args)


def _npv(rate: float, flows: list[float]) -> float:
    return sum(cf / (1 + rate) ** t for t, cf in enumerate(flows))


def _irr(flows: list[float]) -> float | None:
    """Bisection on the first sign change of NPV between -99% and +1000%."""
    grid = [-0.99, -0.5, -0.2, 0.0, 0.05, 0.1, 0.2, 0.35, 0.5, 0.75, 1.0, 2.0, 5.0, 10.0]
    vals = [_npv(r, flows) for r in grid]
    for i in range(len(grid) - 1):
        lo, flo, hi, fhi = grid[i], vals[i], grid[i + 1], vals[i + 1]
        if flo == 0:
            return lo
        if flo * fhi < 0:
            for _ in range(200):
                mid = (lo + hi) / 2
                fm = _npv(mid, flows)
                if abs(fm) < 1e-9 or hi - lo < 1e-12:
                    break
                if flo * fm < 0:
                    hi = mid
                else:
                    lo, flo = mid, fm
            return (lo + hi) / 2
    return None


def _payback(flows: list[float]) -> float | None:
    cum = flows[0]
    if cum >= 0:
        return 0.0
    for t in range(1, len(flows)):
        prev, cum = cum, cum + flows[t]
        if cum >= 0:
            return t - 1 + (-prev / flows[t] if flows[t] else 0)
    return None


def compute_npv(a: NpvInput) -> NpvOutput:
    r = a.discount_rate_pct / 100
    if r <= -1:
        raise ToolError("Discount rate must be above -100%.", code="invalid_arguments")
    flows = a.cash_flows
    npv = _npv(r, flows)
    irr = _irr(flows)
    discounted = [cf / (1 + r) ** t for t, cf in enumerate(flows)]
    pi = None
    if flows[0] < 0:
        pi = sum(discounted[1:]) / -flows[0]
    verdict = ("Creates value at this discount rate (NPV > 0)." if npv > 0 else
               "Destroys value at this discount rate (NPV < 0)." if npv < 0 else
               "Breaks even at this discount rate.")
    return NpvOutput(npv=_r(npv), irr_pct=None if irr is None else _r(irr * 100),
                     payback_periods=None if (p := _payback(flows)) is None else _r(p),
                     discounted_payback_periods=None if (dp := _payback(discounted)) is None
                     else _r(dp),
                     profitability_index=None if pi is None else _r(pi, 3),
                     period=a.period, verdict=verdict)


# -------------------------------------------------------------------------- SaaS metrics
class SaasMetricsInput(ToolInput):
    starting_mrr: float = Field(gt=0, le=1e12, description="MRR at the start of the month.")
    new_mrr: float = Field(ge=0, le=1e12, description="MRR from new customers this month.")
    expansion_mrr: float = Field(default=0, ge=0, le=1e12,
                                 description="Upgrades/upsell from existing customers.")
    contraction_mrr: float = Field(default=0, ge=0, le=1e12,
                                   description="Downgrades from existing customers.")
    churned_mrr: float = Field(ge=0, le=1e12, description="MRR lost to cancellations.")
    customers_start: int | None = Field(default=None, ge=1, le=10**9,
                                        description="Optional customer count at month start.")
    customers_churned: int | None = Field(default=None, ge=0, le=10**9,
                                          description="Optional customers lost this month.")

    @model_validator(mode="after")
    def _bounds(self) -> SaasMetricsInput:
        if self.contraction_mrr + self.churned_mrr > self.starting_mrr + self.expansion_mrr:
            raise ValueError("contraction + churn cannot exceed starting MRR plus expansion")
        if self.customers_churned is not None and self.customers_start is not None and \
                self.customers_churned > self.customers_start:
            raise ValueError("customers_churned cannot exceed customers_start")
        return self


class SaasMetricsOutput(ToolOutput):
    ending_mrr: float
    net_new_mrr: float
    mrr_growth_pct: float
    gross_revenue_retention_pct: float
    net_revenue_retention_pct: float
    annualized_nrr_pct: float
    quick_ratio: float | None
    logo_churn_pct: float | None
    arr: float
    insights: list[str]


class SaasMetricsTool(Tool[SaasMetricsInput, SaasMetricsOutput]):
    name = "saas_metrics"
    description = ("Turn a monthly MRR bridge (new, expansion, contraction, churn) into SaaS "
                   "health metrics: net new MRR, growth, GRR, NRR, quick ratio and logo churn.")
    input_model = SaasMetricsInput
    output_model = SaasMetricsOutput
    category = "growth"

    async def run(self, args: SaasMetricsInput, ctx: ToolContext) -> SaasMetricsOutput:
        return compute_saas_metrics(args)


def compute_saas_metrics(a: SaasMetricsInput) -> SaasMetricsOutput:
    lost = a.contraction_mrr + a.churned_mrr
    gained = a.new_mrr + a.expansion_mrr
    net_new = gained - lost
    ending = a.starting_mrr + net_new
    grr = (a.starting_mrr - lost) / a.starting_mrr * 100
    nrr = (a.starting_mrr + a.expansion_mrr - lost) / a.starting_mrr * 100
    quick = gained / lost if lost else None
    logo = (a.customers_churned / a.customers_start * 100
            if a.customers_churned is not None and a.customers_start else None)
    insights: list[str] = []
    if quick is not None:
        insights.append("Quick ratio ≥ 4: efficient, durable growth." if quick >= 4 else
                        "Quick ratio 1-4: growing, but churn is eating a lot of new revenue."
                        if quick >= 1 else "Quick ratio < 1: MRR is shrinking.")
    if nrr >= 100:
        insights.append("NRR ≥ 100%: existing customers grow revenue even without new sales.")
    elif nrr < 98:
        insights.append("NRR below 98% a month compounds into heavy annual losses; "
                        "prioritise retention and expansion.")
    return SaasMetricsOutput(
        ending_mrr=_r(ending), net_new_mrr=_r(net_new),
        mrr_growth_pct=_r(net_new / a.starting_mrr * 100),
        gross_revenue_retention_pct=_r(grr), net_revenue_retention_pct=_r(nrr),
        annualized_nrr_pct=_r(((nrr / 100) ** 12) * 100, 1),
        quick_ratio=None if quick is None else _r(quick),
        logo_churn_pct=None if logo is None else _r(logo),
        arr=_r(ending * 12), insights=insights,
    )


# ------------------------------------------------------------------------ pricing optimizer
class PricingInput(ToolInput):
    current_price: float = Field(gt=0, le=1e9, description="Current price per unit.")
    current_units: float = Field(gt=0, le=1e12, description="Units sold per period at that price.")
    unit_cost: float = Field(ge=0, le=1e9, description="Variable cost per unit.")
    price_elasticity: float = Field(ge=-10, le=-0.1,
                                    description="Price elasticity of demand (negative), e.g. "
                                                "-1.5 means +10% price → about -15% units.")
    min_price: float | None = Field(default=None, gt=0, description="Lowest price to consider.")
    max_price: float | None = Field(default=None, gt=0, description="Highest price to consider.")


class PricePoint(ToolOutput):
    price: float
    units: float
    revenue: float
    profit: float


class PricingOutput(ToolOutput):
    profit_maximizing_price: float
    expected_units: float
    expected_profit: float
    current_profit: float
    profit_change_pct: float | None
    revenue_maximizing_price: float
    curve: list[PricePoint]
    notes: list[str]


class PricingOptimizerTool(Tool[PricingInput, PricingOutput]):
    name = "pricing_optimizer"
    description = ("Find the profit-maximising and revenue-maximising price under a "
                   "constant-elasticity demand model, with a price/profit curve.")
    input_model = PricingInput
    output_model = PricingOutput
    category = "growth"

    async def run(self, args: PricingInput, ctx: ToolContext) -> PricingOutput:
        return compute_pricing(args)


def compute_pricing(a: PricingInput) -> PricingOutput:
    lo = a.min_price or a.current_price * 0.5
    hi = a.max_price or a.current_price * 2
    if lo >= hi:
        raise ToolError("min_price must be below max_price.", code="invalid_arguments")
    e = a.price_elasticity

    def units(p: float) -> float:
        return float(a.current_units * (p / a.current_price) ** e)

    def profit(p: float) -> float:
        return (p - a.unit_cost) * units(p)

    notes: list[str] = []
    if e < -1:
        best = a.unit_cost * e / (1 + e)
        if a.unit_cost == 0:
            best = lo
        rev_best = lo
    else:
        best = hi
        rev_best = hi if e > -1 else a.current_price
        notes.append("Demand is inelastic here: the model keeps favouring higher prices, so the "
                     "result is capped at the top of the range. Real demand usually becomes "
                     "elastic as price rises; test increases gradually.")
    best = min(max(best, lo), hi)
    curve = [PricePoint(price=_r(p), units=_r(units(p)), revenue=_r(p * units(p)),
                        profit=_r(profit(p)))
             for p in (lo + (hi - lo) * i / 12 for i in range(13))]
    current_profit = profit(a.current_price)
    change = None if current_profit == 0 else \
        (profit(best) - current_profit) / abs(current_profit) * 100
    notes.append("Elasticity is an estimate: validate with an A/B test or a small cohort before "
                 "changing prices for everyone.")
    return PricingOutput(profit_maximizing_price=_r(best), expected_units=_r(units(best)),
                         expected_profit=_r(profit(best)), current_profit=_r(current_profit),
                         profit_change_pct=None if change is None else _r(change, 1),
                         revenue_maximizing_price=_r(rev_best), curve=curve, notes=notes)


# --------------------------------------------------------------------------- hiring impact
class Hire(ToolInput):
    role: str = Field(min_length=1, max_length=80, description="Role, e.g. 'Senior engineer'.")
    monthly_cost: float = Field(gt=0, le=1e8,
                                description="Fully loaded monthly cost (salary, tax, benefits).")
    start_month: int = Field(default=1, ge=1, le=120,
                             description="Month the hire starts (1 = next month).")


class HiringInput(ToolInput):
    cash_balance: float = Field(ge=0, le=1e13, description="Cash in the bank today.")
    monthly_revenue: float = Field(ge=0, le=1e12, description="Revenue per month now.")
    monthly_expenses: float = Field(ge=0, le=1e12, description="Spend per month now, before hires.")
    hires: list[Hire] = Field(min_length=1, max_length=50, description="Planned hires.")
    revenue_growth_pct: float = Field(default=0, ge=-100, le=100,
                                      description="Month-over-month revenue growth, %.")
    horizon_months: int = Field(default=36, ge=1, le=120, description="Months to project.")


class HiringOutput(ToolOutput):
    baseline_runway_months: float | None
    with_hires_runway_months: float | None
    runway_change_months: float | None
    added_monthly_cost: float
    baseline_breakeven_month: int | None
    with_hires_breakeven_month: int | None
    cash_at_horizon_baseline: float
    cash_at_horizon_with_hires: float
    summary: str


class HiringImpactTool(Tool[HiringInput, HiringOutput]):
    name = "hiring_impact"
    description = ("Show how a hiring plan changes cash runway and breakeven compared with "
                   "not hiring, given each hire's monthly cost and start month.")
    input_model = HiringInput
    output_model = HiringOutput
    category = "finance"

    async def run(self, args: HiringInput, ctx: ToolContext) -> HiringOutput:
        return compute_hiring(args)


def compute_hiring(a: HiringInput) -> HiringOutput:
    base_in = CashRunwayInput(cash_balance=a.cash_balance, monthly_revenue=a.monthly_revenue,
                              monthly_expenses=a.monthly_expenses,
                              revenue_growth_pct=a.revenue_growth_pct,
                              horizon_months=a.horizon_months)
    base = compute_cash_runway(base_in)
    scen = compute_cash_runway(base_in, lambda m: sum(h.monthly_cost for h in a.hires
                                                      if m >= h.start_month))
    added = sum(h.monthly_cost for h in a.hires)
    change = None
    if base.runway_months is not None and scen.runway_months is not None:
        change = _r(scen.runway_months - base.runway_months, 1)
    if scen.runway_months is None:
        summary = f"With these hires the cash lasts beyond the {a.horizon_months}-month horizon."
    elif base.runway_months is None:
        summary = (f"These hires take you from no cash-out within {a.horizon_months} months to "
                   f"running out in month {math.ceil(scen.runway_months)}.")
    else:
        summary = (f"Runway goes from {base.runway_months} to {scen.runway_months} months "
                   f"({change:+} months).")
    return HiringOutput(
        baseline_runway_months=base.runway_months, with_hires_runway_months=scen.runway_months,
        runway_change_months=change, added_monthly_cost=_r(added),
        baseline_breakeven_month=base.breakeven_month,
        with_hires_breakeven_month=scen.breakeven_month,
        cash_at_horizon_baseline=base.ending_cash, cash_at_horizon_with_hires=scen.ending_cash,
        summary=summary)


# ------------------------------------------------------------------------ pipeline forecast
Stage = Literal["lead", "qualified", "proposal", "negotiation", "won", "lost"]
STAGE_PROBABILITY: dict[str, float] = {"lead": 10, "qualified": 25, "proposal": 50,
                                       "negotiation": 75, "won": 100, "lost": 0}


class Deal(ToolInput):
    name: str = Field(min_length=1, max_length=120, description="Deal or account name.")
    value: float = Field(gt=0, le=1e12, description="Deal value.")
    stage: Stage = Field(description="lead, qualified, proposal, negotiation, won or lost.")
    probability_pct: float | None = Field(default=None, ge=0, le=100,
                                          description="Override the stage's default win "
                                                      "probability, %.")
    expected_close: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
                                       description="Expected close month YYYY-MM.")


class PipelineInput(ToolInput):
    deals: list[Deal] = Field(min_length=1, max_length=500, description="Deals in the pipeline.")
    target: float | None = Field(default=None, gt=0, description="Optional sales target.")


class StageSummary(ToolOutput):
    stage: str
    deals: int
    value: float
    weighted: float


class PipelineOutput(ToolOutput):
    open_pipeline: float
    weighted_forecast: float
    closed_won: float
    by_stage: list[StageSummary]
    by_month: dict[str, float]
    top_deals: list[str]
    coverage_ratio: float | None
    gap_to_target: float | None
    notes: list[str]


class PipelineForecastTool(Tool[PipelineInput, PipelineOutput]):
    name = "pipeline_forecast"
    description = ("Forecast sales from a deal pipeline: probability-weighted revenue by stage "
                   "and close month, coverage against a target and the deals that matter most.")
    input_model = PipelineInput
    output_model = PipelineOutput
    category = "growth"

    async def run(self, args: PipelineInput, ctx: ToolContext) -> PipelineOutput:
        return compute_pipeline(args)


def compute_pipeline(a: PipelineInput) -> PipelineOutput:
    stages: dict[str, list[float]] = {s: [0, 0.0, 0.0] for s in STAGE_PROBABILITY}
    months: dict[str, float] = defaultdict(float)
    weighted_deals: list[tuple[float, str]] = []
    for d in a.deals:
        p = (d.probability_pct if d.probability_pct is not None else STAGE_PROBABILITY[d.stage])
        w = d.value * p / 100
        s = stages[d.stage]
        s[0] += 1
        s[1] += d.value
        s[2] += w
        if d.stage not in ("won", "lost"):
            months[d.expected_close or "unscheduled"] += w
            weighted_deals.append((w, f"{d.name} ({d.stage}, {p:g}%)"))
    open_value = sum(stages[s][1] for s in ("lead", "qualified", "proposal", "negotiation"))
    open_weighted = sum(stages[s][2] for s in ("lead", "qualified", "proposal", "negotiation"))
    won = stages["won"][1]
    notes: list[str] = []
    coverage = gap = None
    if a.target:
        remaining = max(a.target - won, 0)
        coverage = _r(open_value / remaining, 2) if remaining else None
        gap = _r(max(remaining - open_weighted, 0))
        if coverage is not None and coverage < 3:
            notes.append("Pipeline coverage below 3x the remaining target is usually too thin.")
    if stages["lead"][1] > 0.5 * max(open_value, 1):
        notes.append("Over half of the open pipeline is unqualified leads; qualify them early.")
    weighted_deals.sort(reverse=True)
    return PipelineOutput(
        open_pipeline=_r(open_value), weighted_forecast=_r(open_weighted), closed_won=_r(won),
        by_stage=[StageSummary(stage=k, deals=int(v[0]), value=_r(v[1]), weighted=_r(v[2]))
                  for k, v in stages.items() if v[0]],
        by_month={k: _r(v) for k, v in sorted(months.items())},
        top_deals=[name for _, name in weighted_deals[:5]],
        coverage_ratio=coverage, gap_to_target=gap, notes=notes)
