from __future__ import annotations

import itertools
import math

import pytest
from pydantic import ValidationError

from app.tools.base import ToolError
from app.tools.builtin.forecasting import (
    AbTestInput,
    AnomalyInput,
    ForecastInput,
    InventoryInput,
    MonteCarloInput,
    RfmInput,
    analyze_ab,
    compute_forecast,
    detect_anomalies,
    optimize_inventory,
    segment_rfm,
    simulate_cash,
)


# ----------------------------------------------------------------------------- forecast
def test_forecast_linear_trend_is_extrapolated() -> None:
    out = compute_forecast(ForecastInput(values=[100 + 10 * i for i in range(24)], horizon=3))
    assert out.method == "holt"
    assert [p.value for p in out.forecast] == pytest.approx([340, 350, 360], abs=0.01)
    assert out.backtest_mape_pct is not None and out.backtest_mape_pct < 1
    assert out.trend_per_period == pytest.approx(10, abs=0.5)
    assert any("rising" in i for i in out.insights)


def test_forecast_picks_seasonal_model_and_labels_months() -> None:
    ys = [1000 + 5 * i + 200 * math.sin(2 * math.pi * i / 12) for i in range(48)]
    out = compute_forecast(ForecastInput(values=ys, horizon=12, season_length=12,
                                         start_period="2023-01"))
    assert out.method == "holt_winters" and "gamma" in out.parameters
    assert out.forecast[0].label == "2027-01" and out.forecast[-1].label == "2027-12"
    expected = [1000 + 5 * i + 200 * math.sin(2 * math.pi * i / 12) for i in range(48, 60)]
    assert [p.value for p in out.forecast] == pytest.approx(expected, rel=1e-3)


def test_forecast_intervals_widen_with_horizon() -> None:
    ys = [100, 120, 90, 130, 110, 125, 95, 140, 115, 135, 105, 150]
    out = compute_forecast(ForecastInput(values=ys, horizon=6))
    widths = [p.upper - p.lower for p in out.forecast]
    assert all(b > a for a, b in itertools.pairwise(widths))
    assert all(p.lower <= p.value <= p.upper for p in out.forecast)


def test_forecast_short_history_falls_back_without_seasonality() -> None:
    out = compute_forecast(ForecastInput(values=[5, 6, 7, 8, 9, 10, 11], season_length=12))
    assert out.method == "holt" and any("two full seasons" in i for i in out.insights)
    with pytest.raises(ToolError):
        compute_forecast(ForecastInput(values=[5, 6, 7, 8, 9, 10, 11], season_length=12,
                                       method="holt_winters"))
    with pytest.raises(ValidationError):
        ForecastInput(values=[1, 2, 3, 4, 5, 6], method="holt_winters")


# ------------------------------------------------------------------------------ anomalies
def test_anomalies_flag_spike_and_drop_only() -> None:
    v = [100, 102, 99, 101, 250, 100, 98, 103, 101, 20, 100, 102]
    out = detect_anomalies(AnomalyInput(values=v, labels=[f"d{i}" for i in range(12)]))
    assert {(a.index, a.direction) for a in out.anomalies} == {(4, "spike"), (9, "drop")}
    assert out.anomalies[0].label == "d4" and out.anomalies[0].expected == pytest.approx(101)
    assert out.anomaly_count == 2 and "spike" in out.summary


def test_anomalies_none_on_flat_series_and_label_length_checked() -> None:
    assert detect_anomalies(AnomalyInput(values=[5.0] * 20)).anomaly_count == 0
    with pytest.raises(ValidationError):
        AnomalyInput(values=[1] * 10, labels=["a"])


# -------------------------------------------------------------------------------- A/B test
def test_ab_significant_win() -> None:
    out = analyze_ab(AbTestInput(control_visitors=10_000, control_conversions=500,
                                 variant_visitors=10_000, variant_conversions=600))
    assert out.significant and out.relative_lift_pct == 20
    assert out.p_value == pytest.approx(0.0019, abs=0.0002)
    assert out.confidence_interval_pp[0] > 0 and out.probability_variant_better_pct > 99
    assert out.sample_size_per_arm_needed == pytest.approx(8158, abs=20)
    assert "wins" in out.verdict and not out.sample_ratio_mismatch


def test_ab_not_significant_and_srm() -> None:
    out = analyze_ab(AbTestInput(control_visitors=1000, control_conversions=50,
                                 variant_visitors=1000, variant_conversions=55))
    assert not out.significant and "Not significant" in out.verdict
    srm = analyze_ab(AbTestInput(control_visitors=10_000, control_conversions=500,
                                 variant_visitors=12_000, variant_conversions=600))
    assert srm.sample_ratio_mismatch and "mismatch" in srm.verdict
    with pytest.raises(ValidationError):
        AbTestInput(control_visitors=10, control_conversions=11, variant_visitors=10,
                    variant_conversions=1)


# ----------------------------------------------------------------------------- Monte Carlo
def _mc(**kw: object) -> MonteCarloInput:
    base: dict[str, object] = {"starting_cash": 500_000, "monthly_revenue": 40_000,
                               "monthly_costs": 70_000,
                               "revenue_growth_pct": {"low": 0, "likely": 3, "high": 6}}
    return MonteCarloInput.model_validate(base | kw)


def test_monte_carlo_is_reproducible_and_ordered() -> None:
    a, b = simulate_cash(_mc()), simulate_cash(_mc())
    assert a == b  # same seed, same answer
    assert a.ending_cash_p10 < a.ending_cash_p50 < a.ending_cash_p90
    assert 0 < a.probability_cash_out_pct < 50 and len(a.fan) == 24
    assert all(p.p10 <= p.p50 <= p.p90 for p in a.fan)


def test_monte_carlo_certain_outcomes() -> None:
    doomed = simulate_cash(_mc(monthly_revenue=0, revenue_volatility_pct=0,
                               revenue_growth_pct={"low": 0, "likely": 0, "high": 0}))
    assert doomed.probability_cash_out_pct == 100 and doomed.median_cash_out_month == 8
    safe = simulate_cash(_mc(monthly_revenue=90_000))
    assert safe.probability_cash_out_pct == 0 and "Low risk" in safe.summary


def test_triangular_order_validated() -> None:
    with pytest.raises(ValidationError):
        _mc(revenue_growth_pct={"low": 5, "likely": 1, "high": 6})


# ------------------------------------------------------------------------------ inventory
def test_inventory_eoq_safety_stock_reorder() -> None:
    out = optimize_inventory(InventoryInput(avg_daily_demand=20, demand_std_daily=5,
                                            lead_time_days=10, unit_cost=50, order_cost=100,
                                            current_stock=150))
    assert out.economic_order_quantity == pytest.approx(math.sqrt(2 * 7300 * 100 / 12.5), 0.01)
    assert out.safety_stock == pytest.approx(1.6449 * 5 * math.sqrt(10), 0.01)
    assert out.reorder_point == pytest.approx(200 + out.safety_stock, 0.01)
    assert out.reorder_now is True and out.days_of_cover == 7.5


def test_inventory_no_variability_note() -> None:
    out = optimize_inventory(InventoryInput(avg_daily_demand=10, lead_time_days=5, unit_cost=2,
                                            order_cost=20))
    assert out.safety_stock == 0 and out.reorder_now is None and out.notes


# ------------------------------------------------------------------------------------ RFM
def test_rfm_segments() -> None:
    customers = [
        {"id": "champ", "recency_days": 2, "frequency": 40, "monetary": 9000},
        {"id": "champ2", "recency_days": 5, "frequency": 30, "monetary": 7000},
        {"id": "lapsed_vip", "recency_days": 300, "frequency": 35, "monetary": 8000},
        {"id": "new", "recency_days": 1, "frequency": 1, "monetary": 50},
        {"id": "gone", "recency_days": 400, "frequency": 1, "monetary": 20},
        {"id": "mid", "recency_days": 60, "frequency": 8, "monetary": 900},
        {"id": "mid2", "recency_days": 90, "frequency": 6, "monetary": 600},
        {"id": "low", "recency_days": 200, "frequency": 2, "monetary": 100},
        {"id": "low2", "recency_days": 250, "frequency": 3, "monetary": 150},
        {"id": "x", "recency_days": 30, "frequency": 4, "monetary": 400},
    ]
    out = segment_rfm(RfmInput(customers=customers))
    seg = {c.id: c.segment for c in out.customers}
    assert seg["champ"] == "Champions" and seg["lapsed_vip"] == "Can't lose them"
    assert seg["new"] == "New customers" and seg["gone"] == "Hibernating"
    assert out.customers[0].id == "lapsed_vip"  # win-back first
    assert sum(s.customers for s in out.segments) == 10
    assert sum(s.revenue_share_pct for s in out.segments) == pytest.approx(100, abs=0.5)
    assert out.top_20pct_revenue_share_pct > 60
