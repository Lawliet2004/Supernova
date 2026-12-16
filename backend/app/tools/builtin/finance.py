"""Deterministic business-finance tools. Pure math, no network, fully unit-testable."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput

Money = float


def _r(x: float) -> float:
    return round(x, 2)


# --------------------------------------------------------------------------------- runway
class CashRunwayInput(ToolInput):
    cash_balance: Money = Field(ge=0, le=1e13, description="Cash in the bank today.")
    monthly_revenue: Money = Field(ge=0, le=1e12, description="Revenue collected per month now.")
    monthly_expenses: Money = Field(ge=0, le=1e12, description="Total spend per month now.")
    revenue_growth_pct: float = Field(
        default=0.0, ge=-100, le=100, description="Expected month-over-month revenue growth, %."
    )
    expense_growth_pct: float = Field(
        default=0.0, ge=-100, le=100, description="Expected month-over-month expense growth, %."
    )
    horizon_months: int = Field(default=36, ge=1, le=120, description="Months to project.")


class RunwayPoint(ToolOutput):
    month: int
    revenue: float
    expenses: float
    net: float
    cash: float


class CashRunwayOutput(ToolOutput):
    net_burn_now: float = Field(description="Expenses minus revenue this month (>0 = burning).")
    runway_months: float | None = Field(
        description="Months until cash < 0; null if not within the horizon."
    )
    runs_out_within_horizon: bool
    breakeven_month: int | None = Field(description="First month revenue >= expenses, if any.")
    ending_cash: float
    status: Literal["profitable", "default_alive", "default_dead"]
    projection: list[RunwayPoint]


class CashRunwayTool(Tool[CashRunwayInput, CashRunwayOutput]):
    name = "cash_runway"
    description = (
        "Project a company's cash runway month by month from current cash, revenue, expenses "
        "and optional growth rates. Returns runway in months, breakeven month and a projection."
    )
    input_model = CashRunwayInput
    output_model = CashRunwayOutput
    category = "finance"

    async def run(self, args: CashRunwayInput, ctx: ToolContext) -> CashRunwayOutput:
        return compute_cash_runway(args)


def compute_cash_runway(a: CashRunwayInput,
                        extra_expense: Callable[[int], float] | None = None) -> CashRunwayOutput:
    """``extra_expense(month)`` adds scenario costs (e.g. new hires) on top of the base burn."""
    cash, rev, exp = a.cash_balance, a.monthly_revenue, a.monthly_expenses
    rg, eg = 1 + a.revenue_growth_pct / 100, 1 + a.expense_growth_pct / 100
    points: list[RunwayPoint] = []
    runway: float | None = None
    breakeven: int | None = None
    for m in range(1, a.horizon_months + 1):
        month_exp = exp + (extra_expense(m) if extra_expense else 0.0)
        net = rev - month_exp
        if breakeven is None and net >= 0:
            breakeven = m
        before = cash
        cash += net
        if runway is None and cash < 0:
            runway = (m - 1) + (before / -net if net < 0 else 0)
        points.append(RunwayPoint(month=m, revenue=_r(rev), expenses=_r(month_exp),
                                  net=_r(net), cash=_r(cash)))
        rev, exp = rev * rg, exp * eg

    burn_now = points[0].expenses - points[0].revenue
    if burn_now <= 0:
        status: Literal["profitable", "default_alive", "default_dead"] = "profitable"
    elif breakeven is not None and runway is None:
        status = "default_alive"
    else:
        status = "default_dead" if runway is not None else "default_alive"
    return CashRunwayOutput(
        net_burn_now=_r(burn_now),
        runway_months=None if runway is None else round(runway, 1),
        runs_out_within_horizon=runway is not None,
        breakeven_month=breakeven,
        ending_cash=_r(cash),
        status=status,
        projection=points,
    )


# --------------------------------------------------------------------- customer economics
class CustomerEconomicsInput(ToolInput):
    arpa_monthly: Money = Field(gt=0, le=1e9, description="Average revenue per customer per month.")
    gross_margin_pct: float = Field(gt=0, le=100, description="Gross margin, % (e.g. 75).")
    monthly_churn_pct: float = Field(
        gt=0, le=100, description="Share of customers lost per month, % (must be > 0)."
    )
    cac: Money = Field(ge=0, le=1e9, description="Customer acquisition cost per new customer.")


class CustomerEconomicsOutput(ToolOutput):
    customer_lifetime_months: float
    gross_profit_per_month: float
    ltv: float
    ltv_to_cac: float | None
    cac_payback_months: float | None
    assessment: Literal["healthy", "marginal", "unprofitable", "no_cac"]
    notes: list[str]


class CustomerEconomicsTool(Tool[CustomerEconomicsInput, CustomerEconomicsOutput]):
    name = "customer_economics"
    description = (
        "Compute unit economics for a subscription business: customer lifetime, LTV, LTV:CAC "
        "ratio and CAC payback period, with a plain-language assessment."
    )
    input_model = CustomerEconomicsInput
    output_model = CustomerEconomicsOutput
    category = "finance"

    async def run(self, args: CustomerEconomicsInput, ctx: ToolContext) -> CustomerEconomicsOutput:
        return compute_customer_economics(args)


def compute_customer_economics(a: CustomerEconomicsInput) -> CustomerEconomicsOutput:
    lifetime = 100 / a.monthly_churn_pct
    gp = a.arpa_monthly * a.gross_margin_pct / 100
    ltv = gp * lifetime
    notes: list[str] = []
    if a.cac == 0:
        ratio, payback = None, None
        assessment: Literal["healthy", "marginal", "unprofitable", "no_cac"] = "no_cac"
        notes.append("CAC is 0, so LTV:CAC and payback are undefined.")
    else:
        ratio = ltv / a.cac
        payback = a.cac / gp
        assessment = "healthy" if ratio >= 3 else "marginal" if ratio >= 1 else "unprofitable"
        if payback > 12:
            notes.append("CAC payback above 12 months ties up a lot of cash.")
        if payback > lifetime:
            notes.append("Customers churn before repaying their acquisition cost.")
    if a.monthly_churn_pct > 5:
        notes.append("Monthly churn above 5% is high for most B2B SaaS businesses.")
    return CustomerEconomicsOutput(
        customer_lifetime_months=round(lifetime, 1),
        gross_profit_per_month=_r(gp),
        ltv=_r(ltv),
        ltv_to_cac=None if ratio is None else round(ratio, 2),
        cac_payback_months=None if payback is None else round(payback, 1),
        assessment=assessment,
        notes=notes,
    )


# ------------------------------------------------------------------------ revenue forecast
class RevenueForecastInput(ToolInput):
    current_mrr: Money = Field(ge=0, le=1e12, description="Monthly recurring revenue today.")
    monthly_growth_pct: float = Field(
        ge=-50, le=100, description="Expected gross new-revenue growth per month, %."
    )
    months: int = Field(default=12, ge=1, le=60, description="Months to forecast.")
    monthly_churn_pct: float = Field(
        default=0.0, ge=0, le=100, description="Revenue churn per month, % (subtracted)."
    )
    scenario_spread_pct: float = Field(
        default=0.0, ge=0, le=50,
        description="Growth +/- this many points for upside/downside scenarios.",
    )

    @model_validator(mode="after")
    def _sane(self) -> RevenueForecastInput:
        if self.monthly_growth_pct - self.monthly_churn_pct - self.scenario_spread_pct < -100:
            raise ValueError("downside growth below -100% per month is impossible")
        return self


class ForecastPoint(ToolOutput):
    month: int
    downside: float
    base: float
    upside: float


class ScenarioSummary(ToolOutput):
    ending_mrr: float
    ending_arr: float
    total_revenue: float


class RevenueForecastOutput(ToolOutput):
    net_monthly_growth_pct: float
    series: list[ForecastPoint]
    downside: ScenarioSummary
    base: ScenarioSummary
    upside: ScenarioSummary


class RevenueForecastTool(Tool[RevenueForecastInput, RevenueForecastOutput]):
    name = "revenue_forecast"
    description = (
        "Forecast monthly recurring revenue (MRR) over N months using compound net growth "
        "(growth minus churn), with optional downside/upside scenarios."
    )
    input_model = RevenueForecastInput
    output_model = RevenueForecastOutput
    category = "finance"

    async def run(self, args: RevenueForecastInput, ctx: ToolContext) -> RevenueForecastOutput:
        return compute_revenue_forecast(args)


def compute_revenue_forecast(a: RevenueForecastInput) -> RevenueForecastOutput:
    net = a.monthly_growth_pct - a.monthly_churn_pct
    rates = {"downside": net - a.scenario_spread_pct, "base": net,
             "upside": net + a.scenario_spread_pct}
    values = dict.fromkeys(rates, a.current_mrr)
    totals = dict.fromkeys(rates, 0.0)
    series: list[ForecastPoint] = []
    for m in range(1, a.months + 1):
        for k, r in rates.items():
            values[k] *= 1 + r / 100
            totals[k] += values[k]
        series.append(ForecastPoint(month=m, **{k: _r(v) for k, v in values.items()}))
    if any(v > 1e15 for v in values.values()):
        raise ToolError("Forecast overflowed realistic bounds; reduce growth or months.",
                        code="out_of_range")
    summ = {k: ScenarioSummary(ending_mrr=_r(values[k]), ending_arr=_r(values[k] * 12),
                               total_revenue=_r(totals[k])) for k in rates}
    return RevenueForecastOutput(net_monthly_growth_pct=round(net, 4), series=series, **summ)
