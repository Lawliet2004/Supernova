"""Forecasting, statistics and lightweight machine-learning tools.

Everything here is deterministic, dependency-free Python (``statistics.NormalDist`` for the
normal distribution), so results are reproducible and testable. Simulations take a seed.

| tool                   | technique                                                       |
|------------------------|-----------------------------------------------------------------|
| time_series_forecast   | Holt / Holt-Winters exponential smoothing, grid-fitted, backtest |
| anomaly_detection      | rolling-median residuals scored with a robust (MAD) z-score      |
| ab_test_analyzer       | two-proportion z-test, Bayesian P(beat), sample size, SRM check  |
| monte_carlo_scenarios  | Monte Carlo cash simulation with triangular uncertainty          |
| inventory_optimizer    | EOQ, safety stock and reorder point at a target service level    |
| rfm_segmentation       | recency/frequency/monetary quintile scoring into segments        |
"""

from __future__ import annotations

import math
import random
import statistics
from collections import defaultdict
from statistics import NormalDist
from typing import Literal

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput

_N = NormalDist()


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


def _z(confidence_pct: float) -> float:
    return _N.inv_cdf(0.5 + confidence_pct / 200)


def _month_labels(start: str | None, count: int, offset: int) -> list[str | None]:
    if not start:
        return [None] * count
    y, m = int(start[:4]), int(start[5:7])
    out: list[str | None] = []
    for i in range(count):
        k = m - 1 + offset + i
        out.append(f"{y + k // 12:04d}-{k % 12 + 1:02d}")
    return out


# ===================================================================== time-series forecast
class ForecastInput(ToolInput):
    values: list[float] = Field(min_length=6, max_length=500,
                                description="Historical values in time order, oldest first, "
                                            "evenly spaced (e.g. monthly revenue).")
    horizon: int = Field(default=6, ge=1, le=60, description="Periods to forecast ahead.")
    season_length: int | None = Field(default=None, ge=2, le=52,
                                      description="Seasonal cycle length in periods, e.g. 12 for "
                                                  "monthly data with yearly seasonality, 7 for "
                                                  "daily data with weekly seasonality.")
    method: Literal["auto", "holt", "holt_winters"] = Field(
        default="auto", description="auto picks the method with the lower backtest error.")
    confidence_pct: float = Field(default=90, ge=50, le=99,
                                  description="Prediction-interval confidence, %.")
    start_period: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
                                     description="Optional YYYY-MM of the first value, to label "
                                                 "monthly forecasts.")

    @model_validator(mode="after")
    def _season(self) -> ForecastInput:
        if self.method == "holt_winters" and self.season_length is None:
            raise ValueError("holt_winters needs season_length")
        return self


class ForecastPoint(ToolOutput):
    step: int
    label: str | None
    value: float
    lower: float
    upper: float


class ForecastOutput(ToolOutput):
    method: str
    parameters: dict[str, float]
    forecast: list[ForecastPoint]
    fitted: list[float]
    backtest_mape_pct: float | None
    backtest_mae: float | None
    trend_per_period: float
    total_forecast: float
    insights: list[str]


class TimeSeriesForecastTool(Tool[ForecastInput, ForecastOutput]):
    name = "time_series_forecast"
    description = ("Forecast a time series (revenue, demand, sign-ups, tickets) with Holt or "
                   "seasonal Holt-Winters exponential smoothing. Returns point forecasts, "
                   "prediction intervals, backtest accuracy (MAPE) and the trend.")
    input_model = ForecastInput
    output_model = ForecastOutput
    timeout_s = 20.0
    category = "forecasting"

    async def run(self, args: ForecastInput, ctx: ToolContext) -> ForecastOutput:
        return compute_forecast(args)


_GRID = (0.05, 0.15, 0.3, 0.5, 0.7, 0.9)
_PHI = (0.9, 0.98, 1.0)


class _Fit:
    def __init__(self, params: dict[str, float], sse: float, fitted: list[float],
                 level: float, trend: float, seasonals: list[float], m: int) -> None:
        self.params, self.sse, self.fitted = params, sse, fitted
        self.level, self.trend, self.seasonals, self.m = level, trend, seasonals, m

    def predict(self, h: int) -> list[float]:
        phi = self.params.get("phi", 1.0)
        out, damp = [], 0.0
        n = len(self.fitted)
        for k in range(1, h + 1):
            damp += phi ** k
            season = self.seasonals[(n + k - 1) % self.m] if self.m else 0.0
            out.append(self.level + damp * self.trend + season)
        return out


def _run_hw(y: list[float], a: float, b: float, g: float, phi: float, m: int) -> _Fit:
    """Additive (damped) Holt-Winters. The initial state describes the last period of the
    initialisation window (the first value for Holt, the first season for Holt-Winters);
    the recursion then predicts each later period one step ahead."""
    if m:
        mean1 = sum(y[:m]) / m
        trend = (sum(y[m:2 * m]) / m - mean1) / m
        mid = (m - 1) / 2
        seasonals = [v - (mean1 + trend * (i - mid)) for i, v in enumerate(y[:m])]
        level = mean1 + trend * mid  # level at the end of the first season
        start = m
    else:
        level, trend, seasonals, start = y[0], y[1] - y[0], [], 1
    fitted: list[float] = list(y[:start])  # the initialisation window is not a forecast
    sse = 0.0
    for t in range(start, len(y)):
        obs = y[t]
        s = seasonals[t % m] if m else 0.0
        pred = level + phi * trend + s
        fitted.append(pred)
        err = obs - pred
        sse += err * err
        prev = level
        level = a * (obs - s) + (1 - a) * (prev + phi * trend)
        trend = b * (level - prev) + (1 - b) * phi * trend
        if m:
            seasonals[t % m] = g * (obs - level) + (1 - g) * s
    params = {"alpha": a, "beta": b, "phi": phi}
    if m:
        params["gamma"] = g
    return _Fit(params, sse, fitted, level, trend, seasonals, m)


def _fit(y: list[float], m: int) -> _Fit:
    best: _Fit | None = None
    for a in _GRID:
        for b in _GRID:
            for phi in _PHI:
                for g in (_GRID if m else (0.0,)):
                    f = _run_hw(y, a, b, g, phi, m)
                    if best is None or f.sse < best.sse:
                        best = f
    assert best is not None
    return best


def _backtest(y: list[float], m: int, h: int) -> tuple[float | None, float | None]:
    hold = min(h, max(len(y) // 4, 1))
    train = y[:-hold]
    if len(train) < max(2 * m, 4):
        return None, None
    pred = _fit(train, m).predict(hold)
    actual = y[-hold:]
    mae = sum(abs(p - a) for p, a in zip(pred, actual, strict=True)) / hold
    nz = [(p, a) for p, a in zip(pred, actual, strict=True) if a != 0]
    mape = sum(abs(p - a) / abs(a) for p, a in nz) / len(nz) * 100 if nz else None
    return mape, mae


def compute_forecast(a: ForecastInput) -> ForecastOutput:
    y = list(a.values)
    m_season = a.season_length or 0
    if a.method == "holt_winters" and len(y) < 2 * m_season:
        raise ToolError(f"Holt-Winters needs at least two full seasons "
                        f"({2 * m_season} values).", code="invalid_arguments")
    candidates: list[int] = []
    if a.method in ("auto", "holt"):
        candidates.append(0)
    if a.method in ("auto", "holt_winters") and m_season and len(y) >= 2 * m_season:
        candidates.append(m_season)
    scored = []
    for m in candidates:
        mape, mae = _backtest(y, m, a.horizon)
        scored.append((mae if mae is not None else math.inf, m, mape, mae))
    scored.sort(key=lambda s: s[0])
    _, m, mape, mae = scored[0]
    fit = _fit(y, m)
    preds = fit.predict(a.horizon)
    start = m or 1
    resid = [obs - f for obs, f in zip(y[start:], fit.fitted[start:], strict=True)]
    sigma = statistics.pstdev(resid) if len(resid) > 1 else 0.0
    z = _z(a.confidence_pct)
    labels = _month_labels(a.start_period, a.horizon, len(y))
    points = [ForecastPoint(step=k + 1, label=labels[k], value=_r(p),
                            lower=_r(p - z * sigma * math.sqrt(k + 1)),
                            upper=_r(p + z * sigma * math.sqrt(k + 1)))
              for k, p in enumerate(preds)]
    insights: list[str] = []
    method = "holt_winters" if m else "holt"
    if a.method == "auto" and len(scored) > 1:
        insights.append(f"Chose {method.replace('_', '-')} because it had the lower backtest "
                        "error.")
    elif a.season_length and not m:
        insights.append("Not enough history for seasonality (needs two full seasons); used a "
                        "trend-only model.")
    if mape is not None:
        quality = ("excellent" if mape < 5 else "good" if mape < 10 else
                   "fair" if mape < 20 else "weak")
        insights.append(f"Backtest error (MAPE) {mape:.1f}%: {quality} accuracy on the most "
                        "recent periods.")
    level = abs(sum(y[-min(len(y), 6):]) / min(len(y), 6)) or 1.0
    if fit.trend / level > 0.01:
        insights.append(f"Underlying trend is rising by about {fit.trend:,.2f} per period.")
    elif fit.trend / level < -0.01:
        insights.append(f"Underlying trend is falling by about {abs(fit.trend):,.2f} per period.")
    else:
        insights.append("The series is broadly flat once noise is removed.")
    insights.append("Intervals widen with the horizon; plan with the lower bound when cash is "
                    "at stake.")
    return ForecastOutput(method=method, parameters={k: _r(v, 3) for k, v in fit.params.items()},
                          forecast=points, fitted=[_r(f) for f in fit.fitted],
                          backtest_mape_pct=None if mape is None else _r(mape),
                          backtest_mae=None if mae is None else _r(mae),
                          trend_per_period=_r(fit.trend), total_forecast=_r(sum(preds)),
                          insights=insights)


# ========================================================================= anomaly detection
class AnomalyInput(ToolInput):
    values: list[float] = Field(min_length=8, max_length=5000,
                                description="Metric values in time order (e.g. daily spend, "
                                            "orders, logins, error counts).")
    labels: list[str] | None = Field(default=None, max_length=5000,
                                     description="Optional label per value (dates, ids), same "
                                                 "length as values.")
    sensitivity: Literal["low", "medium", "high"] = Field(
        default="medium", description="high flags smaller deviations (more alerts).")
    window: int = Field(default=7, ge=3, le=90,
                        description="Rolling window for the expected value, e.g. 7 for daily "
                                    "data with weekly patterns.")

    @model_validator(mode="after")
    def _len(self) -> AnomalyInput:
        if self.labels is not None and len(self.labels) != len(self.values):
            raise ValueError("labels must have the same length as values")
        return self


class Anomaly(ToolOutput):
    index: int
    label: str | None
    value: float
    expected: float
    deviation_pct: float | None
    direction: Literal["spike", "drop"]
    score: float


class AnomalyOutput(ToolOutput):
    anomalies: list[Anomaly]
    anomaly_count: int
    anomaly_rate_pct: float
    threshold: float
    expected: list[float]
    summary: str


class AnomalyDetectionTool(Tool[AnomalyInput, AnomalyOutput]):
    name = "anomaly_detection"
    description = ("Find unusual spikes and drops in a metric (spend, sales, traffic, logins, "
                   "errors) using a rolling median baseline and a robust z-score that ignores "
                   "outliers when learning what is normal.")
    input_model = AnomalyInput
    output_model = AnomalyOutput
    category = "forecasting"

    async def run(self, args: AnomalyInput, ctx: ToolContext) -> AnomalyOutput:
        return detect_anomalies(args)


_THRESH = {"low": 5.0, "medium": 3.5, "high": 2.5}


def detect_anomalies(a: AnomalyInput) -> AnomalyOutput:
    y = a.values
    n = len(y)
    half = a.window // 2
    expected = [statistics.median(y[max(0, i - half): min(n, i + half + 1)]) for i in range(n)]
    resid = [v - e for v, e in zip(y, expected, strict=True)]
    med = statistics.median(resid)
    mad = statistics.median([abs(r - med) for r in resid])
    scale = mad / 0.6745 if mad > 0 else (
        sum(abs(r - med) for r in resid) / n * 1.2533)
    thr = _THRESH[a.sensitivity]
    found: list[Anomaly] = []
    if scale > 0:
        for i, (v, e, r) in enumerate(zip(y, expected, resid, strict=True)):
            score = (r - med) / scale
            if abs(score) >= thr:
                found.append(Anomaly(index=i, label=a.labels[i] if a.labels else None,
                                     value=v, expected=_r(e),
                                     deviation_pct=_r((v - e) / abs(e) * 100, 1) if e else None,
                                     direction="spike" if score > 0 else "drop",
                                     score=_r(score)))
    found.sort(key=lambda x: -abs(x.score))
    if not found:
        summary = "No anomalies at this sensitivity; the metric stayed within its normal range."
    else:
        top = found[0]
        where = top.label or f"point {top.index + 1}"
        summary = (f"{len(found)} anomal{'y' if len(found) == 1 else 'ies'} found. The largest "
                   f"is a {top.direction} at {where}: {top.value:,.2f} vs about "
                   f"{top.expected:,.2f} expected.")
    return AnomalyOutput(anomalies=found[:100], anomaly_count=len(found),
                         anomaly_rate_pct=_r(len(found) / n * 100), threshold=thr,
                         expected=[_r(e) for e in expected], summary=summary)


# ============================================================================== A/B testing
class AbTestInput(ToolInput):
    control_visitors: int = Field(gt=0, le=10**10, description="Visitors in control (A).")
    control_conversions: int = Field(ge=0, le=10**10, description="Conversions in control (A).")
    variant_visitors: int = Field(gt=0, le=10**10, description="Visitors in variant (B).")
    variant_conversions: int = Field(ge=0, le=10**10, description="Conversions in variant (B).")
    confidence_pct: float = Field(default=95, ge=80, le=99.9,
                                  description="Required confidence level, %.")
    expected_split_pct: float = Field(default=50, gt=0, lt=100,
                                      description="Planned share of traffic sent to B, %, used "
                                                  "to detect sample-ratio mismatch.")

    @model_validator(mode="after")
    def _bounds(self) -> AbTestInput:
        if self.control_conversions > self.control_visitors or \
                self.variant_conversions > self.variant_visitors:
            raise ValueError("conversions cannot exceed visitors")
        return self


class AbTestOutput(ToolOutput):
    control_rate_pct: float
    variant_rate_pct: float
    absolute_lift_pp: float
    relative_lift_pct: float | None
    p_value: float
    z_score: float
    significant: bool
    confidence_interval_pp: tuple[float, float]
    probability_variant_better_pct: float
    sample_size_per_arm_needed: int | None
    sample_ratio_mismatch: bool
    verdict: str


class AbTestAnalyzerTool(Tool[AbTestInput, AbTestOutput]):
    name = "ab_test_analyzer"
    description = ("Analyse an A/B test on conversion rates: lift, p-value, confidence "
                   "interval, Bayesian probability that B beats A, the sample size needed and a "
                   "sample-ratio-mismatch check.")
    input_model = AbTestInput
    output_model = AbTestOutput
    category = "forecasting"

    async def run(self, args: AbTestInput, ctx: ToolContext) -> AbTestOutput:
        return analyze_ab(args)


def analyze_ab(a: AbTestInput) -> AbTestOutput:
    n1, n2 = a.control_visitors, a.variant_visitors
    p1, p2 = a.control_conversions / n1, a.variant_conversions / n2
    pooled = (a.control_conversions + a.variant_conversions) / (n1 + n2)
    se_pool = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2))
    z = (p2 - p1) / se_pool if se_pool else 0.0
    p_value = 2 * (1 - _N.cdf(abs(z)))
    alpha = 1 - a.confidence_pct / 100
    se = math.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2)
    zc = _z(a.confidence_pct)
    ci = (_r((p2 - p1 - zc * se) * 100, 3), _r((p2 - p1 + zc * se) * 100, 3))
    # Beta(1 + conversions, 1 + misses) posteriors, compared with a normal approximation.
    def beta_moments(c: int, n: int) -> tuple[float, float]:
        al, be = 1 + c, 1 + n - c
        return al / (al + be), al * be / ((al + be) ** 2 * (al + be + 1))
    m1, v1 = beta_moments(a.control_conversions, n1)
    m2, v2 = beta_moments(a.variant_conversions, n2)
    p_better = _N.cdf((m2 - m1) / math.sqrt(v1 + v2))
    # Sample size to detect the observed effect at 80% power.
    needed = None
    if p1 != p2:
        pbar = (p1 + p2) / 2
        za, zb = _z(a.confidence_pct), _N.inv_cdf(0.8)
        needed = math.ceil((za * math.sqrt(2 * pbar * (1 - pbar)) +
                            zb * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2 / (p2 - p1) ** 2)
    # Sample-ratio mismatch: chi-square (1 df) against the planned split.
    total = n1 + n2
    exp2 = total * a.expected_split_pct / 100
    exp1 = total - exp2
    chi2 = (n1 - exp1) ** 2 / exp1 + (n2 - exp2) ** 2 / exp2
    srm = 2 * (1 - _N.cdf(math.sqrt(chi2))) < 0.001
    significant = p_value < alpha
    if srm:
        verdict = ("Sample-ratio mismatch: traffic split differs from the plan, so the result is "
                   "unreliable. Fix assignment and re-run.")
    elif significant:
        verdict = (f"B {'wins' if p2 > p1 else 'loses'}: the difference is statistically "
                   f"significant at {a.confidence_pct:g}% confidence.")
    elif needed and needed > min(n1, n2):
        verdict = (f"Not significant yet. About {needed:,} visitors per arm are needed to detect "
                   "a difference this size; keep the test running.")
    else:
        verdict = "No meaningful difference detected between A and B."
    return AbTestOutput(control_rate_pct=_r(p1 * 100, 3), variant_rate_pct=_r(p2 * 100, 3),
                        absolute_lift_pp=_r((p2 - p1) * 100, 3),
                        relative_lift_pct=_r((p2 - p1) / p1 * 100, 2) if p1 else None,
                        p_value=_r(p_value, 5), z_score=_r(z, 3), significant=significant,
                        confidence_interval_pp=ci,
                        probability_variant_better_pct=_r(p_better * 100, 1),
                        sample_size_per_arm_needed=needed, sample_ratio_mismatch=srm,
                        verdict=verdict)


# ========================================================================= Monte Carlo cash
class Triangular(ToolInput):
    low: float = Field(ge=-100, le=200, description="Pessimistic value, %.")
    likely: float = Field(ge=-100, le=200, description="Most likely value, %.")
    high: float = Field(ge=-100, le=200, description="Optimistic value, %.")

    @model_validator(mode="after")
    def _order(self) -> Triangular:
        if not self.low <= self.likely <= self.high:
            raise ValueError("need low <= likely <= high")
        return self


class MonteCarloInput(ToolInput):
    starting_cash: float = Field(ge=0, le=1e13, description="Cash in the bank today.")
    monthly_revenue: float = Field(ge=0, le=1e12, description="Revenue per month now.")
    monthly_costs: float = Field(ge=0, le=1e12, description="Total costs per month now.")
    revenue_growth_pct: Triangular = Field(description="Monthly revenue growth range, % "
                                                       "(low / likely / high).")
    cost_growth_pct: Triangular = Field(default_factory=lambda: Triangular(low=0, likely=0,
                                                                           high=0),
                                        description="Monthly cost growth range, %.")
    revenue_volatility_pct: float = Field(default=5, ge=0, le=100,
                                          description="Random month-to-month noise in revenue, "
                                                      "% standard deviation.")
    months: int = Field(default=24, ge=1, le=60, description="Months to simulate.")
    simulations: int = Field(default=4000, ge=100, le=20000, description="Number of runs.")
    seed: int = Field(default=42, ge=0, le=2**31, description="Random seed (reproducible).")


class FanPoint(ToolOutput):
    month: int
    p10: float
    p50: float
    p90: float


class MonteCarloOutput(ToolOutput):
    probability_cash_out_pct: float
    median_cash_out_month: int | None
    ending_cash_p10: float
    ending_cash_p50: float
    ending_cash_p90: float
    probability_profitable_at_end_pct: float
    fan: list[FanPoint]
    summary: str


class MonteCarloTool(Tool[MonteCarloInput, MonteCarloOutput]):
    name = "monte_carlo_scenarios"
    description = ("Stress-test a cash plan with a Monte Carlo simulation: thousands of runs "
                   "with uncertain revenue growth, cost growth and noise. Returns the chance of "
                   "running out of cash, P10/P50/P90 outcomes and a fan chart.")
    input_model = MonteCarloInput
    output_model = MonteCarloOutput
    timeout_s = 20.0
    category = "forecasting"

    async def run(self, args: MonteCarloInput, ctx: ToolContext) -> MonteCarloOutput:
        return simulate_cash(args)


def _pct(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def simulate_cash(a: MonteCarloInput) -> MonteCarloOutput:
    rng = random.Random(a.seed)  # noqa: S311 - simulation, not security
    rg, cg = a.revenue_growth_pct, a.cost_growth_pct
    by_month: list[list[float]] = [[] for _ in range(a.months)]
    out_months: list[int] = []
    ending: list[float] = []
    profitable = 0
    for _ in range(a.simulations):
        g_rev = rng.triangular(rg.low, rg.high, rg.likely) / 100
        g_cost = rng.triangular(cg.low, cg.high, cg.likely) / 100
        cash, rev, cost = a.starting_cash, a.monthly_revenue, a.monthly_costs
        out_at: int | None = None
        for m in range(a.months):
            rev = max(0.0, rev * (1 + g_rev))
            cost = max(0.0, cost * (1 + g_cost))
            noisy = max(0.0, rev * (1 + rng.gauss(0, a.revenue_volatility_pct / 100)))
            cash += noisy - cost
            by_month[m].append(cash)
            if out_at is None and cash < 0:
                out_at = m + 1
        if out_at is not None:
            out_months.append(out_at)
        ending.append(cash)
        profitable += rev > cost
    ending.sort()
    fan = []
    for m, vals in enumerate(by_month):
        vals.sort()
        fan.append(FanPoint(month=m + 1, p10=_r(_pct(vals, 0.1)), p50=_r(_pct(vals, 0.5)),
                            p90=_r(_pct(vals, 0.9))))
    p_out = len(out_months) / a.simulations * 100
    med_out = int(statistics.median(out_months)) if out_months else None
    if p_out < 5:
        summary = (f"Low risk: fewer than 5% of {a.simulations:,} runs run out of cash within "
                   f"{a.months} months.")
    elif p_out < 30:
        summary = (f"Moderate risk: {p_out:.0f}% of runs run out of cash, typically around "
                   f"month {med_out}. Keep a buffer or line up financing early.")
    else:
        summary = (f"High risk: {p_out:.0f}% of runs run out of cash, typically around month "
                   f"{med_out}. Cut burn or raise before then.")
    return MonteCarloOutput(probability_cash_out_pct=_r(p_out, 1), median_cash_out_month=med_out,
                            ending_cash_p10=_r(_pct(ending, 0.1)),
                            ending_cash_p50=_r(_pct(ending, 0.5)),
                            ending_cash_p90=_r(_pct(ending, 0.9)),
                            probability_profitable_at_end_pct=_r(profitable / a.simulations
                                                                 * 100, 1),
                            fan=fan, summary=summary)


# ======================================================================= inventory optimizer
class InventoryInput(ToolInput):
    avg_daily_demand: float = Field(gt=0, le=1e9, description="Average units sold per day.")
    demand_std_daily: float = Field(default=0, ge=0, le=1e9,
                                    description="Standard deviation of daily demand, units.")
    lead_time_days: float = Field(gt=0, le=365, description="Supplier lead time in days.")
    lead_time_std_days: float = Field(default=0, ge=0, le=180,
                                      description="Standard deviation of lead time, days.")
    unit_cost: float = Field(gt=0, le=1e9, description="Purchase cost per unit.")
    order_cost: float = Field(ge=0, le=1e9, description="Fixed cost to place one order "
                                                        "(shipping, admin).")
    holding_cost_pct: float = Field(default=25, gt=0, le=100,
                                    description="Yearly holding cost as % of unit cost "
                                                "(storage, capital, shrinkage).")
    service_level_pct: float = Field(default=95, ge=50, le=99.9,
                                     description="Target chance of not stocking out during a "
                                                 "lead time, %.")
    current_stock: float | None = Field(default=None, ge=0, le=1e12,
                                        description="Optional units on hand now.")


class InventoryOutput(ToolOutput):
    economic_order_quantity: float
    safety_stock: float
    reorder_point: float
    orders_per_year: float
    days_between_orders: float
    annual_ordering_cost: float
    annual_holding_cost: float
    annual_total_cost: float
    days_of_cover: float | None
    reorder_now: bool | None
    notes: list[str]


class InventoryOptimizerTool(Tool[InventoryInput, InventoryOutput]):
    name = "inventory_optimizer"
    description = ("Plan stock levels: economic order quantity (EOQ), safety stock and reorder "
                   "point for a target service level, with yearly ordering and holding costs.")
    input_model = InventoryInput
    output_model = InventoryOutput
    category = "forecasting"

    async def run(self, args: InventoryInput, ctx: ToolContext) -> InventoryOutput:
        return optimize_inventory(args)


def optimize_inventory(a: InventoryInput) -> InventoryOutput:
    annual = a.avg_daily_demand * 365
    h = a.unit_cost * a.holding_cost_pct / 100
    eoq = math.sqrt(2 * annual * a.order_cost / h) if a.order_cost > 0 else a.avg_daily_demand
    z = _N.inv_cdf(a.service_level_pct / 100)  # one-sided: P(Z <= z) = service level
    sigma_lt = math.sqrt(a.lead_time_days * a.demand_std_daily ** 2 +
                         a.avg_daily_demand ** 2 * a.lead_time_std_days ** 2)
    safety = z * sigma_lt
    rop = a.avg_daily_demand * a.lead_time_days + safety
    orders = annual / eoq
    ordering = orders * a.order_cost
    holding = (eoq / 2 + safety) * h
    notes: list[str] = []
    cover = reorder = None
    if a.current_stock is not None:
        cover = _r(a.current_stock / a.avg_daily_demand, 1)
        reorder = a.current_stock <= rop
        if reorder:
            notes.append(f"Stock is at or below the reorder point: order about {eoq:,.0f} units "
                         "now.")
    if a.demand_std_daily == 0 and a.lead_time_std_days == 0:
        notes.append("With no demand or lead-time variability given, safety stock is zero. Add "
                     "the standard deviations to protect against stock-outs.")
    if a.service_level_pct >= 99:
        notes.append("Service levels above 99% need disproportionately more safety stock.")
    return InventoryOutput(economic_order_quantity=_r(eoq), safety_stock=_r(safety),
                           reorder_point=_r(rop), orders_per_year=_r(orders),
                           days_between_orders=_r(365 / orders, 1),
                           annual_ordering_cost=_r(ordering), annual_holding_cost=_r(holding),
                           annual_total_cost=_r(ordering + holding), days_of_cover=cover,
                           reorder_now=reorder, notes=notes)


# ========================================================================= RFM segmentation
class Customer(ToolInput):
    id: str = Field(min_length=1, max_length=80, description="Customer id or name.")
    recency_days: float = Field(ge=0, le=36500, description="Days since last purchase.")
    frequency: float = Field(ge=0, le=1e7, description="Number of purchases.")
    monetary: float = Field(ge=0, le=1e12, description="Total spend.")


class RfmInput(ToolInput):
    customers: list[Customer] = Field(min_length=5, max_length=10000,
                                      description="Customers with recency, frequency and "
                                                  "monetary value.")


class SegmentSummary(ToolOutput):
    segment: str
    customers: int
    share_pct: float
    revenue: float
    revenue_share_pct: float
    avg_recency_days: float
    action: str


class ScoredCustomer(ToolOutput):
    id: str
    r: int
    f: int
    m: int
    segment: str


class RfmOutput(ToolOutput):
    segments: list[SegmentSummary]
    customers: list[ScoredCustomer]
    top_20pct_revenue_share_pct: float
    insights: list[str]


class RfmSegmentationTool(Tool[RfmInput, RfmOutput]):
    name = "rfm_segmentation"
    description = ("Segment customers by recency, frequency and monetary value (RFM) into "
                   "Champions, Loyal, At risk, Hibernating and more, with revenue per segment "
                   "and a recommended action for each.")
    input_model = RfmInput
    output_model = RfmOutput
    timeout_s = 15.0
    category = "forecasting"

    async def run(self, args: RfmInput, ctx: ToolContext) -> RfmOutput:
        return segment_rfm(args)


SEGMENT_ACTIONS = {
    "Champions": "Reward them; ask for reviews and referrals; early access to new products.",
    "Loyal": "Upsell higher tiers and enrol them in a loyalty programme.",
    "Potential loyalists": "Offer membership or bundles to build the habit.",
    "New customers": "Onboard well: welcome series and a quick second-purchase incentive.",
    "Can't lose them": "Win them back personally before a competitor does.",
    "At risk": "Send a personalised reactivation offer and ask what changed.",
    "Need attention": "Time-limited offers based on past purchases.",
    "Hibernating": "Low-cost reactivation campaign; otherwise deprioritise.",
}


def _quintile(values: list[float], reverse: bool = False) -> list[int]:
    """Score 1-5 by rank, ties sharing the same score."""
    n = len(values)
    order = sorted(range(n), key=lambda i: values[i])
    scores = [0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        mid = (i + j) / 2
        s = min(5, int(mid / n * 5) + 1)
        for k in range(i, j + 1):
            scores[order[k]] = 6 - s if reverse else s
        i = j + 1
    return scores


def _segment(r: int, f: int, m: int) -> str:
    fm = (f + m) / 2
    if r >= 4 and fm >= 4:
        return "Champions"
    if r <= 2 and f >= 4 and m >= 4:
        return "Can't lose them"
    if r <= 2 and fm >= 3:
        return "At risk"
    if r <= 2:
        return "Hibernating"
    if r >= 4 and f <= 1:
        return "New customers"
    if fm >= 3.5:
        return "Loyal"
    if r >= 3 and fm >= 2:
        return "Potential loyalists"
    return "Need attention"


def segment_rfm(a: RfmInput) -> RfmOutput:
    cs = a.customers
    rs = _quintile([c.recency_days for c in cs], reverse=True)
    fs = _quintile([c.frequency for c in cs])
    ms = _quintile([c.monetary for c in cs])
    scored = [ScoredCustomer(id=c.id, r=r, f=f, m=m, segment=_segment(r, f, m))
              for c, r, f, m in zip(cs, rs, fs, ms, strict=True)]
    total_rev = sum(c.monetary for c in cs) or 1.0
    groups: dict[str, list[int]] = defaultdict(list)
    for i, s in enumerate(scored):
        groups[s.segment].append(i)
    segments = sorted(
        (SegmentSummary(segment=name, customers=len(ix), share_pct=_r(len(ix) / len(cs) * 100, 1),
                        revenue=_r(sum(cs[i].monetary for i in ix)),
                        revenue_share_pct=_r(sum(cs[i].monetary for i in ix) / total_rev * 100, 1),
                        avg_recency_days=_r(sum(cs[i].recency_days for i in ix) / len(ix), 1),
                        action=SEGMENT_ACTIONS[name])
         for name, ix in groups.items()), key=lambda s: -s.revenue)
    by_spend = sorted((c.monetary for c in cs), reverse=True)
    top = sum(by_spend[:max(1, len(cs) // 5)]) / total_rev * 100
    insights = [f"The top 20% of customers bring {top:.0f}% of revenue."]
    risk = [s for s in segments if s.segment in ("At risk", "Can't lose them")]
    if risk:
        rev = sum(s.revenue_share_pct for s in risk)
        insights.append(f"{rev:.0f}% of revenue sits with lapsing high-value customers "
                        "(At risk / Can't lose them): prioritise win-back.")
    priority = {"Can't lose them": 0, "At risk": 1, "Champions": 2}
    ordered = sorted(scored, key=lambda s: (priority.get(s.segment, 9), -(s.f + s.m)))
    return RfmOutput(segments=segments, customers=ordered[:200],
                     top_20pct_revenue_share_pct=_r(top, 1), insights=insights)


__all__ = [
    "AbTestAnalyzerTool",
    "AnomalyDetectionTool",
    "InventoryOptimizerTool",
    "MonteCarloTool",
    "RfmSegmentationTool",
    "TimeSeriesForecastTool",
]
