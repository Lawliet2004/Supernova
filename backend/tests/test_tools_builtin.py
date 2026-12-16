from __future__ import annotations

import httpx
import pytest
import respx
from pydantic import ValidationError

from app.tools.base import ToolContext, ToolError
from app.tools.builtin.finance import (
    CashRunwayInput,
    CustomerEconomicsInput,
    RevenueForecastInput,
    compute_cash_runway,
    compute_customer_economics,
    compute_revenue_forecast,
)
from app.tools.builtin.utility import safe_eval
from app.tools.builtin.web import WeatherInput, WeatherTool, WikipediaInput, WikipediaTool


# ------------------------------------------------------------------------ finance
def test_runway_simple_burn() -> None:
    out = compute_cash_runway(CashRunwayInput(cash_balance=100_000, monthly_revenue=10_000,
                                              monthly_expenses=30_000))
    assert out.net_burn_now == 20_000
    assert out.runway_months == 5.0
    assert out.status == "default_dead" and out.runs_out_within_horizon
    assert out.breakeven_month is None
    assert len(out.projection) == 36


def test_runway_fractional_month() -> None:
    out = compute_cash_runway(CashRunwayInput(cash_balance=50_000, monthly_revenue=0,
                                              monthly_expenses=20_000, horizon_months=12))
    assert out.runway_months == 2.5


def test_runway_profitable() -> None:
    out = compute_cash_runway(CashRunwayInput(cash_balance=10, monthly_revenue=50,
                                              monthly_expenses=40, horizon_months=6))
    assert out.status == "profitable" and out.runway_months is None
    assert out.breakeven_month == 1 and out.ending_cash == 70


def test_runway_growth_reaches_breakeven() -> None:
    out = compute_cash_runway(CashRunwayInput(cash_balance=200_000, monthly_revenue=10_000,
                                              monthly_expenses=30_000, revenue_growth_pct=15))
    assert out.status == "default_alive"
    assert out.breakeven_month == 9  # 10k * 1.15^8 ≈ 30.6k
    assert out.runway_months is None


def test_customer_economics() -> None:
    out = compute_customer_economics(CustomerEconomicsInput(
        arpa_monthly=100, gross_margin_pct=80, monthly_churn_pct=2, cac=1000))
    assert out.customer_lifetime_months == 50
    assert out.ltv == 4000 and out.ltv_to_cac == 4.0
    assert out.cac_payback_months == 12.5 and out.assessment == "healthy"
    assert any("12 months" in n for n in out.notes)


def test_customer_economics_unprofitable_and_no_cac() -> None:
    bad = compute_customer_economics(CustomerEconomicsInput(
        arpa_monthly=50, gross_margin_pct=50, monthly_churn_pct=10, cac=500))
    assert bad.assessment == "unprofitable" and bad.ltv == 250
    free = compute_customer_economics(CustomerEconomicsInput(
        arpa_monthly=50, gross_margin_pct=50, monthly_churn_pct=10, cac=0))
    assert free.assessment == "no_cac" and free.ltv_to_cac is None


def test_customer_economics_rejects_zero_churn() -> None:
    with pytest.raises(ValidationError):
        CustomerEconomicsInput(arpa_monthly=1, gross_margin_pct=1, monthly_churn_pct=0, cac=1)


def test_revenue_forecast() -> None:
    out = compute_revenue_forecast(RevenueForecastInput(current_mrr=10_000,
                                                        monthly_growth_pct=10, months=2))
    assert [p.base for p in out.series] == [11_000, 12_100]
    assert out.base.total_revenue == 23_100 and out.base.ending_arr == 145_200


def test_revenue_forecast_scenarios_and_churn() -> None:
    out = compute_revenue_forecast(RevenueForecastInput(
        current_mrr=1000, monthly_growth_pct=5, monthly_churn_pct=2, scenario_spread_pct=3,
        months=1))
    assert out.net_monthly_growth_pct == 3
    p = out.series[0]
    assert (p.downside, p.base, p.upside) == (1000, 1030, 1060)


# ----------------------------------------------------------------------- calculator
@pytest.mark.parametrize("expr,val", [("2+2", 4), ("(1200*12)/0.8", 18000), ("2**10", 1024),
                                      ("sqrt(16) + abs(-2)", 6), ("round(pi, 2)", 3.14),
                                      ("-3 % 5", 2), ("max(1, 9, 3)", 9)])
def test_calculator(expr: str, val: float) -> None:
    assert safe_eval(expr) == pytest.approx(val)


@pytest.mark.parametrize("expr", ["__import__('os').system('x')", "().__class__",
                                  "open('f')", "a + 1", "9**9**9", "10**1000", "1/0",
                                  "lambda: 1", "[1,2]", "'a' * 3", "sqrt(-1)"])
def test_calculator_rejects(expr: str) -> None:
    with pytest.raises(ToolError):
        safe_eval(expr)


# ------------------------------------------------------------------------- network
@pytest.fixture
async def ctx() -> ToolContext:
    return ToolContext(http=httpx.AsyncClient(), user_agent="jarvis-test")


GEO = "https://geocoding-api.open-meteo.com/v1/search"
FC = "https://api.open-meteo.com/v1/forecast"
FORECAST_JSON = {
    "current": {"temperature_2m": 31.2, "apparent_temperature": 35.0,
                "relative_humidity_2m": 70, "wind_speed_10m": 9.5, "weather_code": 2},
    "daily": {"time": ["2026-11-27"], "weather_code": [61], "temperature_2m_max": [32.0],
              "temperature_2m_min": [24.1], "precipitation_probability_max": [60]},
}


@respx.mock
async def test_weather(ctx: ToolContext) -> None:
    respx.get(GEO).respond(json={"results": [{"name": "Kolkata", "country": "India",
                                              "latitude": 22.5, "longitude": 88.3}]})
    route = respx.get(FC).respond(json=FORECAST_JSON)
    out = await WeatherTool().run(WeatherInput(location="Kolkata", days=1), ctx)
    assert out.location == "Kolkata" and out.condition == "partly cloudy"
    assert out.daily[0].condition == "light rain"
    assert route.calls[0].request.headers["user-agent"] == "jarvis-test"


@respx.mock
async def test_weather_unknown_place(ctx: ToolContext) -> None:
    respx.get(GEO).respond(json={})
    with pytest.raises(ToolError) as e:
        await WeatherTool().run(WeatherInput(location="Nowhereville"), ctx)
    assert e.value.code == "not_found"


@respx.mock
async def test_weather_retries_via_registry(ctx: ToolContext) -> None:
    from app.tools.registry import ToolRegistry

    respx.get(GEO).mock(side_effect=[httpx.Response(503),
                                     httpx.Response(200, json={"results": [
                                         {"name": "Paris", "latitude": 1, "longitude": 2}]})])
    respx.get(FC).respond(json=FORECAST_JSON)
    reg = ToolRegistry()
    reg.register(WeatherTool())
    res = await reg.execute("get_weather", {"location": "Paris"}, ctx)
    assert res.ok and res.attempts == 2


@respx.mock
async def test_weather_network_failure_is_transient(ctx: ToolContext) -> None:
    from app.tools.base import TransientToolError

    respx.get(GEO).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(TransientToolError):
        await WeatherTool().run(WeatherInput(location="Paris"), ctx)


@respx.mock
async def test_wikipedia(ctx: ToolContext) -> None:
    respx.get("https://hi.wikipedia.org/w/rest.php/v1/search/title").respond(
        json={"pages": [{"key": "भारत"}]})
    respx.get(url__regex=r"https://hi\.wikipedia\.org/api/rest_v1/page/summary/.+").respond(
        json={"title": "भारत", "extract": "भारत दक्षिण एशिया में स्थित देश है।",
              "content_urls": {"desktop": {"page": "https://hi.wikipedia.org/wiki/भारत"}}})
    out = await WikipediaTool().run(WikipediaInput(query="India", language="hi"), ctx)
    assert out.title == "भारत" and out.language == "hi" and out.url.startswith("https://hi.")


@respx.mock
async def test_wikipedia_not_found(ctx: ToolContext) -> None:
    respx.get("https://en.wikipedia.org/w/rest.php/v1/search/title").respond(json={"pages": []})
    with pytest.raises(ToolError) as e:
        await WikipediaTool().run(WikipediaInput(query="zzzxqq"), ctx)
    assert e.value.code == "not_found"


@pytest.mark.parametrize("lang", ["en.evil.com", "EN", "e", "en/../x", "en@x"])
def test_wikipedia_language_cannot_change_host(lang: str) -> None:
    with pytest.raises(ValidationError):
        WikipediaInput(query="x", language=lang)


def test_calculator_bad_arity() -> None:
    with pytest.raises(ToolError):
        safe_eval("sqrt()")
