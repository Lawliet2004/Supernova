from __future__ import annotations

import httpx
import pytest
import respx
from pydantic import ValidationError

from app.tools.base import ToolContext, ToolError
from app.tools.builtin.business import (
    BreakEvenInput,
    CurrencyConvertTool,
    CurrencyInput,
    HolidaysInput,
    LoanInput,
    MeetingInput,
    PublicHolidaysTool,
    compute_break_even,
    compute_loan,
    plan_meeting,
)


@pytest.fixture
def ctx() -> ToolContext:
    return ToolContext(http=httpx.AsyncClient(), user_agent="t")


# ---------------------------------------------------------------------- break-even
def test_break_even() -> None:
    out = compute_break_even(BreakEvenInput(fixed_costs=10_000, price_per_unit=50,
                                            variable_cost_per_unit=30, expected_units=600))
    assert out.contribution_margin_per_unit == 20 and out.contribution_margin_ratio_pct == 40
    assert out.break_even_units == 500 and out.break_even_revenue == 25_000
    assert out.expected_profit == 2_000 and out.margin_of_safety_pct == pytest.approx(16.7)


def test_break_even_negative_margin() -> None:
    out = compute_break_even(BreakEvenInput(fixed_costs=1, price_per_unit=10,
                                            variable_cost_per_unit=12))
    assert out.break_even_units is None and "loses money" in out.notes[0]


# --------------------------------------------------------------------------- loans
def test_loan_standard_mortgage() -> None:
    out = compute_loan(LoanInput(principal=100_000, annual_rate_pct=6, term_months=360))
    assert out.monthly_payment == pytest.approx(599.55, abs=0.01)
    assert out.total_interest == pytest.approx(115_838.19, abs=1.0)
    assert out.months_to_payoff == 360 and len(out.yearly) == 30
    assert out.yearly[-1].ending_balance == 0


def test_loan_zero_rate_and_extra_payments() -> None:
    zero = compute_loan(LoanInput(principal=1200, annual_rate_pct=0, term_months=12))
    assert zero.monthly_payment == 100 and zero.total_interest == 0
    extra = compute_loan(LoanInput(principal=100_000, annual_rate_pct=6, term_months=360,
                                   extra_monthly_payment=200))
    assert extra.months_to_payoff < 360 and extra.interest_saved_by_extra > 30_000


# ------------------------------------------------------------------ meeting planner
def test_meeting_overlap_kolkata_london() -> None:
    out = plan_meeting(MeetingInput(date="2026-11-27", duration_minutes=60, participants=[
        {"name": "Priya", "timezone": "Asia/Kolkata"},
        {"name": "Tom", "timezone": "Europe/London"}]))
    # Kolkata 09-18 = 03:30-12:30 UTC; London 09-18 = 09:00-18:00 UTC -> 09:00-12:30
    assert out.overlap_minutes == 210
    assert out.slots[0].start_utc == "09:00"
    assert out.slots[0].local[0].start == "Fri 14:30"


def test_meeting_handles_dst() -> None:
    summer = plan_meeting(MeetingInput(date="2026-07-15", participants=[
        {"timezone": "Europe/London", "work_start": "09:00", "work_end": "10:00"},
        {"timezone": "UTC", "work_start": "07:00", "work_end": "12:00"}]))
    assert summer.slots[0].start_utc == "08:00"  # London is UTC+1 in July


def test_meeting_no_overlap() -> None:
    out = plan_meeting(MeetingInput(date="2026-11-27", participants=[
        {"timezone": "America/Los_Angeles", "work_start": "09:00", "work_end": "12:00"},
        {"timezone": "Asia/Tokyo", "work_start": "09:00", "work_end": "12:00"}]))
    assert out.slots == [] and out.note


def test_meeting_validation() -> None:
    with pytest.raises(ValidationError):
        MeetingInput(date="2026-11-27", participants=[{"timezone": "UTC"}])  # need 2+
    with pytest.raises(ValidationError):
        MeetingInput(date="2026-11-27", participants=[
            {"timezone": "UTC", "work_start": "18:00", "work_end": "09:00"},
            {"timezone": "UTC"}])
    with pytest.raises(ToolError):
        plan_meeting(MeetingInput(date="2026-11-27", participants=[
            {"timezone": "Mars/Olympus"}, {"timezone": "UTC"}]))


# ------------------------------------------------------------------------- currency
FX = "https://api.frankfurter.dev/v1/latest"


@respx.mock
async def test_currency_convert(ctx: ToolContext) -> None:
    route = respx.get(FX).respond(json={"amount": 1.0, "base": "USD", "date": "2026-11-26",
                                        "rates": {"EUR": 0.9, "INR": 92.5}})
    out = await CurrencyConvertTool().run(
        CurrencyInput(amount=100, from_currency="usd", to_currencies=["eur", "INR"]), ctx)
    assert out.converted == {"EUR": 90.0, "INR": 9250.0} and out.rate_date == "2026-11-26"
    assert route.calls[0].request.url.params["symbols"] == "EUR,INR"


@respx.mock
async def test_currency_unknown_code(ctx: ToolContext) -> None:
    respx.get(FX).respond(404, json={"message": "not found"})
    with pytest.raises(ToolError) as e:
        await CurrencyConvertTool().run(
            CurrencyInput(amount=1, from_currency="XXX", to_currencies=["EUR"]), ctx)
    assert e.value.code == "invalid_arguments"


async def test_currency_same_code_needs_no_network(ctx: ToolContext) -> None:
    out = await CurrencyConvertTool().run(
        CurrencyInput(amount=5, from_currency="EUR", to_currencies=["EUR"]), ctx)
    assert out.converted == {"EUR": 5}


def test_currency_validation() -> None:
    with pytest.raises(ValidationError):
        CurrencyInput(amount=1, from_currency="EURO", to_currencies=["USD"])
    with pytest.raises(ValidationError):
        CurrencyInput(amount=1, from_currency="EUR", to_currencies=["US"])


# ------------------------------------------------------------------------- holidays
@respx.mock
async def test_holidays(ctx: ToolContext) -> None:
    respx.get("https://date.nager.at/api/v3/PublicHolidays/2099/DE").respond(json=[
        {"date": "2099-01-01", "localName": "Neujahr", "name": "New Year's Day", "global": True},
        {"date": "2099-10-03", "localName": "Tag der Deutschen Einheit",
         "name": "German Unity Day", "global": True}])
    out = await PublicHolidaysTool().run(HolidaysInput(country_code="de", year=2099), ctx)
    assert out.country_code == "DE" and next(h.local_name for h in out.holidays) == "Neujahr"


@respx.mock
async def test_holidays_unsupported_country_is_honest(ctx: ToolContext) -> None:
    respx.get("https://date.nager.at/api/v3/PublicHolidays/2026/IN").respond(204)
    with pytest.raises(ToolError) as e:
        await PublicHolidaysTool().run(HolidaysInput(country_code="IN", year=2026), ctx)
    assert e.value.code == "not_found" and "India" in str(e.value)
