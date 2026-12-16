from __future__ import annotations

from datetime import date

import httpx
import pytest
import respx
from pydantic import ValidationError

from app.tools.base import ToolContext, ToolError
from app.tools.builtin.growth import (
    FundingRoundInput,
    HiringInput,
    NpvInput,
    PipelineInput,
    PricingInput,
    SaasMetricsInput,
    compute_funding_round,
    compute_hiring,
    compute_npv,
    compute_pipeline,
    compute_pricing,
    compute_saas_metrics,
)
from app.tools.builtin.operations import (
    BusinessDaysInput,
    BusinessDaysTool,
    InvoiceInput,
    build_invoice,
)


# --------------------------------------------------------------------------- funding
def test_funding_round_simple() -> None:
    out = compute_funding_round(FundingRoundInput(pre_money_valuation=8e6, investment=2e6))
    assert out.post_money_valuation == 10e6 and out.price_per_share == 0.8
    assert out.investor_shares == 2_500_000 and out.investor_pct == 20
    assert out.existing_holders_pct_post == 80 and out.dilution_of_existing_pct == 20


def test_funding_round_option_pool_shuffle() -> None:
    out = compute_funding_round(FundingRoundInput(pre_money_valuation=8e6, investment=2e6,
                                                  target_pool_pct=10))
    assert out.price_per_share == pytest.approx(0.7)
    assert out.new_pool_shares == 1_428_571
    assert out.pool_pct_post == pytest.approx(10, abs=0.01)
    assert out.investor_pct == pytest.approx(20, abs=0.01)
    assert out.existing_holders_pct_post == pytest.approx(70, abs=0.01)
    assert out.effective_pre_money == pytest.approx(7e6, rel=1e-6)
    assert out.notes  # explains the effective pre-money


def test_funding_round_existing_pool_counts() -> None:
    out = compute_funding_round(FundingRoundInput(pre_money_valuation=8e6, investment=2e6,
                                                  existing_pool_shares=2_000_000,
                                                  target_pool_pct=10))
    assert out.new_pool_shares == 0  # existing pool already covers 10% post


# ------------------------------------------------------------------------------- NPV
def test_npv_irr_payback() -> None:
    out = compute_npv(NpvInput(cash_flows=[-1000, 500, 500, 500], discount_rate_pct=10))
    assert out.npv == pytest.approx(243.43, abs=0.01)
    assert out.irr_pct == pytest.approx(23.38, abs=0.01)
    assert out.payback_periods == 2.0
    assert out.discounted_payback_periods == pytest.approx(2.35, abs=0.01)
    assert out.profitability_index == pytest.approx(1.243, abs=0.001)
    assert "Creates value" in out.verdict


def test_npv_no_irr_without_sign_change() -> None:
    out = compute_npv(NpvInput(cash_flows=[100, 100], discount_rate_pct=5))
    assert out.irr_pct is None and out.profitability_index is None


# ------------------------------------------------------------------------------ SaaS
def test_saas_metrics() -> None:
    out = compute_saas_metrics(SaasMetricsInput(starting_mrr=100_000, new_mrr=10_000,
                                                expansion_mrr=5_000, contraction_mrr=2_000,
                                                churned_mrr=3_000, customers_start=400,
                                                customers_churned=8))
    assert out.ending_mrr == 110_000 and out.mrr_growth_pct == 10
    assert out.gross_revenue_retention_pct == 95 and out.net_revenue_retention_pct == 100
    assert out.quick_ratio == 3 and out.logo_churn_pct == 2 and out.arr == 1_320_000


def test_saas_metrics_validation() -> None:
    with pytest.raises(ValidationError):
        SaasMetricsInput(starting_mrr=100, new_mrr=0, churned_mrr=200)


# --------------------------------------------------------------------------- pricing
def test_pricing_elastic_optimum() -> None:
    out = compute_pricing(PricingInput(current_price=30, current_units=100, unit_cost=10,
                                       price_elasticity=-2))
    assert out.profit_maximizing_price == 20  # c * e / (1 + e)
    assert out.expected_units == 225 and out.expected_profit == 2250
    assert out.current_profit == 2000 and out.profit_change_pct == 12.5
    assert len(out.curve) == 13


def test_pricing_inelastic_caps_at_range() -> None:
    out = compute_pricing(PricingInput(current_price=30, current_units=100, unit_cost=10,
                                       price_elasticity=-0.5))
    assert out.profit_maximizing_price == 60 and "inelastic" in out.notes[0]


# ---------------------------------------------------------------------------- hiring
def test_hiring_impact() -> None:
    out = compute_hiring(HiringInput(cash_balance=600_000, monthly_revenue=50_000,
                                     monthly_expenses=80_000,
                                     hires=[{"role": "Engineer", "monthly_cost": 10_000}]))
    assert out.baseline_runway_months == 20 and out.with_hires_runway_months == 15
    assert out.runway_change_months == -5 and out.added_monthly_cost == 10_000


def test_hiring_start_month_is_respected() -> None:
    late = compute_hiring(HiringInput(cash_balance=600_000, monthly_revenue=50_000,
                                      monthly_expenses=80_000,
                                      hires=[{"role": "AE", "monthly_cost": 10_000,
                                              "start_month": 11}]))
    assert late.with_hires_runway_months == pytest.approx(17.5)


# -------------------------------------------------------------------------- pipeline
def test_pipeline_forecast() -> None:
    out = compute_pipeline(PipelineInput(target=200_000, deals=[
        {"name": "Acme", "value": 100_000, "stage": "proposal", "expected_close": "2026-12"},
        {"name": "Beta", "value": 50_000, "stage": "lead"},
        {"name": "Cora", "value": 20_000, "stage": "won"},
        {"name": "Dune", "value": 30_000, "stage": "negotiation", "probability_pct": 90}]))
    assert out.open_pipeline == 180_000 and out.weighted_forecast == 82_000
    assert out.closed_won == 20_000 and out.coverage_ratio == 1.0 and out.gap_to_target == 98_000
    assert out.by_month["2026-12"] == 50_000 and out.top_deals[0].startswith("Acme")
    assert any("coverage" in n for n in out.notes)


def test_pipeline_rejects_bad_stage() -> None:
    with pytest.raises(ValidationError):
        PipelineInput(deals=[{"name": "x", "value": 1, "stage": "maybe"}])


# --------------------------------------------------------------------- business days
@pytest.fixture
def ctx() -> ToolContext:
    return ToolContext(http=httpx.AsyncClient(), user_agent="t")


async def test_business_days_add_and_count(ctx: ToolContext) -> None:
    tool = BusinessDaysTool()
    added = await tool.run(BusinessDaysInput(start_date="2026-11-27", add_business_days=5), ctx)
    assert added.end_date == "2026-12-04" and added.calendar_days == 7
    counted = await tool.run(BusinessDaysInput(start_date="2026-11-27", end_date="2026-12-04"),
                             ctx)
    assert counted.business_days == 5


async def test_business_days_custom_weekend(ctx: ToolContext) -> None:
    out = await BusinessDaysTool().run(BusinessDaysInput(
        start_date="2026-11-26", add_business_days=1, weekend_days=[4, 5]), ctx)
    assert out.end_date == "2026-11-29"  # Thu + 1 skips Fri/Sat


@respx.mock
async def test_business_days_skips_public_holidays(ctx: ToolContext) -> None:
    respx.get("https://date.nager.at/api/v3/PublicHolidays/2026/DE").respond(json=[
        {"date": "2026-12-25", "name": "Christmas Day", "global": True}])
    respx.get(url__regex=r"https://date\.nager\.at/api/v3/PublicHolidays/20(25|27)/DE").respond(
        json=[])
    out = await BusinessDaysTool().run(BusinessDaysInput(
        start_date="2026-12-24", add_business_days=1, country_code="de"), ctx)
    assert out.end_date == "2026-12-28" and out.holidays_skipped == ["2026-12-25 Christmas Day"]


@respx.mock
async def test_business_days_unsupported_country_still_counts(ctx: ToolContext) -> None:
    respx.get(url__regex=r"https://date\.nager\.at/.*").respond(204)
    out = await BusinessDaysTool().run(BusinessDaysInput(
        start_date="2026-11-27", add_business_days=5, country_code="IN"), ctx)
    assert out.end_date == "2026-12-04" and out.note and "IN" in out.note


def test_business_days_needs_exactly_one_mode() -> None:
    with pytest.raises(ValidationError):
        BusinessDaysInput(start_date="2026-01-01")
    with pytest.raises(ValidationError):
        BusinessDaysInput(start_date="2026-01-01", end_date="2026-01-05", add_business_days=2)


# --------------------------------------------------------------------------- invoice
def test_invoice_totals() -> None:
    inv = build_invoice(InvoiceInput(
        seller_name="Jarvis Labs", client_name="Acme", currency="inr", tax_rate_pct=18,
        tax_label="GST", discount_pct=10, payment_terms_days=30,
        line_items=[{"description": "Consulting", "quantity": 2, "unit_price": 1500},
                    {"description": "Licences", "quantity": 10, "unit_price": 120.5}]),
        today=date(2026, 11, 27))
    assert inv.subtotal == 4205 and inv.discount == 420.5 and inv.taxable_amount == 3784.5
    assert inv.tax == 681.21 and inv.total == 4465.71
    assert inv.currency == "INR" and inv.due_date == "2026-12-27"
    assert inv.invoice_number.startswith("INV-20261127-")


def test_invoice_number_validation() -> None:
    with pytest.raises(ValidationError):
        InvoiceInput(seller_name="a", client_name="b", currency="USD",
                     invoice_number="<script>", line_items=[{"description": "x", "quantity": 1,
                                                              "unit_price": 1}])
    with pytest.raises(ToolError):
        build_invoice(InvoiceInput(seller_name="a", client_name="b", currency="USD",
                                   issue_date="2026-02-30",
                                   line_items=[{"description": "x", "quantity": 1,
                                                "unit_price": 1}]))
