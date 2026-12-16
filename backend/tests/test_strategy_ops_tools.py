from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from app.tools.base import ToolError
from app.tools.builtin.compliance import (
    CarbonInput,
    ContractInput,
    SpendItem,
    compute_footprint,
    scan_contract,
)
from app.tools.builtin.efficiency import (
    SaasAuditInput,
    StaffingInput,
    Subscription,
    WorkingCapitalInput,
    analyze_working_capital,
    audit_saas,
    erlang_c,
    plan_staffing,
)
from app.tools.builtin.strategy import (
    Criterion,
    DecisionInput,
    KeyResult,
    MarketSizingInput,
    Objective,
    OkrInput,
    ProjectInput,
    ProjectTask,
    decide,
    estimate_project,
    score_okrs,
    size_market,
)


# ------------------------------------------------------------------------- decision matrix
def test_decision_matrix_ranks_flags_dominated_and_sensitivity() -> None:
    out = decide(DecisionInput(options=["A", "B", "C"], criteria=[
        Criterion(name="Cost", weight=40, direction="lower_better", scores=[100, 80, 120]),
        Criterion(name="Quality", weight=60, scores=[8, 7, 6])]))
    assert [r.option for r in out.ranking] == ["A", "B", "C"]
    assert out.ranking[0].score == 80 and out.margin_points == 10
    assert out.dominated == ["C"]
    cost = out.sensitivity[0]
    assert cost.flips_winner_at == "1.55x weight" and cost.new_winner == "B"
    assert not out.robust


def test_decision_matrix_robust_and_shape_checked() -> None:
    out = decide(DecisionInput(options=["X", "Y"], criteria=[
        Criterion(name="Speed", weight=1, scores=[10, 1]),
        Criterion(name="Fit", weight=1, scores=[9, 2])]))
    assert out.robust and out.winner == "X"
    with pytest.raises(ValidationError):
        DecisionInput(options=["X", "Y"], criteria=[Criterion(name="a", weight=1,
                                                              scores=[1, 2, 3])])
    with pytest.raises(ValidationError):
        DecisionInput(options=["X", "x"], criteria=[Criterion(name="a", weight=1,
                                                              scores=[1, 2])])


# --------------------------------------------------------------------------- market sizing
def test_market_sizing_both_ways_and_projection() -> None:
    out = size_market(MarketSizingInput(target_customers=50_000, annual_price=1_200,
                                        total_market_value=200e6, serviceable_pct=40,
                                        obtainable_pct=5, years=5))
    bu, td = out.approaches
    assert (bu.tam, bu.sam, bu.som) == (60e6, 24e6, 1.2e6)
    assert td.som == 4e6 and out.gap_ratio == pytest.approx(3.33, abs=0.01)
    assert out.customers_needed == 1000
    assert out.projection[-1].som == pytest.approx(1.2e6)  # no growth: ramp ends at SOM
    assert out.projection[0].som < out.projection[1].som < out.projection[-1].som
    assert any("more than 3x" in i for i in out.insights)


def test_market_sizing_needs_an_approach() -> None:
    with pytest.raises(ValidationError):
        MarketSizingInput(serviceable_pct=10, obtainable_pct=1)
    with pytest.raises(ValidationError):
        MarketSizingInput(target_customers=10, serviceable_pct=10, obtainable_pct=1)


# ----------------------------------------------------------------------- project estimator
def _tasks() -> list[ProjectTask]:
    return [ProjectTask(id="design", optimistic=3, most_likely=5, pessimistic=10),
            ProjectTask(id="build", optimistic=10, most_likely=15, pessimistic=30,
                        depends_on=["design"]),
            ProjectTask(id="content", optimistic=5, most_likely=8, pessimistic=20,
                        depends_on=["design"]),
            ProjectTask(id="launch", optimistic=1, most_likely=2, pessimistic=4,
                        depends_on=["build", "content"])]


def test_project_critical_path_slack_and_simulation() -> None:
    out = estimate_project(ProjectInput(tasks=_tasks(), deadline_days=28,
                                        start_date=date(2026, 12, 1)))
    assert out.critical_path == ["design", "build", "launch"]
    # PERT: 5.5 + 16.67 + 2.17
    assert out.expected_duration_days == pytest.approx(24.3, abs=0.05)
    t = {x.id: x for x in out.tasks}
    assert t["content"].slack_days == pytest.approx(7.2, abs=0.05) and not t["content"].critical
    assert t["design"].criticality_pct == 100
    assert out.p50_days <= out.p80_days <= out.p95_days
    assert out.deadline_probability_pct is not None and 60 < out.deadline_probability_pct < 95
    assert out.finish_date_p50 is not None and out.finish_date_p50 >= "2026-12-31"
    again = estimate_project(ProjectInput(tasks=_tasks(), deadline_days=28))
    assert again.p80_days == out.p80_days  # seeded, reproducible


def test_project_rejects_cycles_and_unknown_dependencies() -> None:
    with pytest.raises(ToolError, match="cycle"):
        estimate_project(ProjectInput(tasks=[
            ProjectTask(id="a", optimistic=1, most_likely=1, pessimistic=1, depends_on=["b"]),
            ProjectTask(id="b", optimistic=1, most_likely=1, pessimistic=1, depends_on=["a"])]))
    with pytest.raises(ToolError, match="unknown task"):
        estimate_project(ProjectInput(tasks=[ProjectTask(id="a", optimistic=1, most_likely=1,
                                                         pessimistic=1, depends_on=["z"])]))
    with pytest.raises(ValidationError):
        ProjectTask(id="a", optimistic=5, most_likely=2, pessimistic=9)


# ------------------------------------------------------------------------------------ OKRs
def test_okr_progress_handles_decreasing_targets_and_pace() -> None:
    out = score_okrs(OkrInput(objectives=[Objective(title="Grow", key_results=[
        KeyResult(name="MRR to 100k", start=50_000, target=100_000, current=70_000),
        KeyResult(name="Churn to 2%", start=5, target=2, current=4),
        KeyResult(name="Ship SSO", start=0, target=1, current=1)])], elapsed_pct=50))
    krs = {k.name: k for k in out.objectives[0].key_results}
    assert krs["MRR to 100k"].progress_pct == 40 and krs["MRR to 100k"].status == "on_track"
    assert krs["Churn to 2%"].score == pytest.approx(0.33, abs=0.01)
    assert krs["Churn to 2%"].projected_score == pytest.approx(0.67, abs=0.01)
    assert krs["Ship SSO"].status == "done"
    assert out.objectives[0].score == pytest.approx((0.4 + 0.33 + 1) / 3, abs=0.01)
    with pytest.raises(ValidationError):
        KeyResult(name="flat", start=1, target=1, current=1)


# ------------------------------------------------------------------------------- staffing
def test_erlang_c_matches_textbook_value() -> None:
    # 10 Erlangs on 12 agents: P(wait) ≈ 0.4494 (standard Erlang C tables).
    assert erlang_c(12, 10) == pytest.approx(0.4494, abs=0.0005)
    assert erlang_c(5, 6) == 1.0


def test_staffing_meets_service_level_with_minimum_agents() -> None:
    out = plan_staffing(StaffingInput(volumes=[0, 60, 200], avg_handle_time_seconds=240,
                                      hour_labels=["08:00", "09:00", "10:00"], hourly_cost=25))
    off, h9, h10 = out.hours
    assert off.agents_required == 0 and off.agents_scheduled == 0
    assert h9.traffic_erlangs == 4 and h9.agents_required == 7 and h9.service_level_pct >= 80
    assert h10.agents_required == 17 and h10.agents_scheduled == 25  # 17 / 0.7 rounded up
    assert out.peak_label == "10:00"
    fewer = next(s for s in out.peak_sensitivity if s.agents == 16)
    assert fewer.service_level_pct < 80
    assert out.cost_total == out.total_agent_hours * 25
    with pytest.raises(ValidationError):
        StaffingInput(volumes=[1, 2], avg_handle_time_seconds=60, hour_labels=["a"])


# ------------------------------------------------------------------------ working capital
def test_working_capital_cycle_and_levers() -> None:
    out = analyze_working_capital(WorkingCapitalInput(
        annual_revenue=3_650_000, cost_of_goods_sold=1_825_000, accounts_receivable=600_000,
        inventory=400_000, accounts_payable=100_000, target_dso=40, target_dio=60,
        target_dpo=35))
    assert (out.dso_days, out.dio_days, out.dpo_days) == (60, 80, 20)
    assert out.cash_conversion_cycle_days == 120 and out.net_working_capital == 900_000
    assert [lv.cash_released for lv in out.levers] == [200_000, 100_000, 75_000]
    assert out.total_cash_released == 375_000 and out.annual_carrying_cost == 90_000


def test_working_capital_service_business_without_cogs() -> None:
    out = analyze_working_capital(WorkingCapitalInput(annual_revenue=1_000_000,
                                                      cost_of_goods_sold=0,
                                                      accounts_receivable=50_000,
                                                      accounts_payable=0))
    assert out.dio_days is None and out.dpo_days is None
    assert out.cash_conversion_cycle_days == pytest.approx(18.25, abs=0.06)  # 50k / 1M * 365


# ----------------------------------------------------------------------- SaaS spend audit
def test_saas_audit_rightsizes_consolidates_and_lists_renewals() -> None:
    out = audit_saas(SaasAuditInput(as_of=date(2026, 11, 28), subscriptions=[
        Subscription(name="Slack", category="chat", monthly_cost=800, seats=100,
                     active_users=60),
        Subscription(name="Teams", category="Chat", monthly_cost=300, seats=50,
                     active_users=20),
        Subscription(name="Figma", category="design", monthly_cost=450, seats=10,
                     active_users=10, renewal_date=date(2026, 12, 20)),
        Subscription(name="Old CRM", category="crm", monthly_cost=200, seats=5,
                     active_users=0)]))
    assert out.savings_by_type["unused_seats"] == 320 + 180 + 200
    # Teams is cheaper per user (6 vs 8): moving Slack's 60 users saves 480 - 360.
    assert out.overlaps[0].keep == "Teams" and out.overlaps[0].monthly_saving == 120
    assert out.savings_by_type["annual_billing"] == pytest.approx(450 * 0.15)
    assert [r.name for r in out.upcoming_renewals] == ["Figma"]
    assert out.upcoming_renewals[0].days_away == 22
    crm = next(f for f in out.findings if f.name == "Old CRM")
    assert crm.recommendation.startswith("Nobody uses it")
    assert out.savings_monthly == pytest.approx(sum(out.savings_by_type.values()))


# ------------------------------------------------------------------------ contract scanner
_CONTRACT = (
    "This Agreement shall automatically renew for successive one-year terms unless either "
    "party gives 90 days' prior written notice. Provider may modify these terms at any time. "
    "Customer shall indemnify and hold harmless Provider. Fees are payable net 45. Provider "
    "may increase the fees annually. Provider will process personal data on Customer's "
    "behalf. This Agreement is governed by the laws of the State of Delaware, without regard "
    "to conflicts. In no event shall Provider's aggregate liability exceed the fees paid in "
    "the 12 months preceding the claim.")


def test_contract_scanner_flags_risky_clauses_and_terms() -> None:
    out = scan_contract(ContractInput(text=_CONTRACT))
    sev = {f.check: f.severity for f in out.findings}
    assert sev["Automatic renewal"] == "high"  # 90 days' notice
    assert sev["Unilateral changes"] == "high"
    assert sev["Indemnity"] == "medium" and sev["Price increases"] == "medium"
    assert sev["Data protection terms"] == "medium"  # personal data, no DPA
    assert sev["Liability cap"] == "info"
    terms = {k.term: k.value for k in out.key_terms}
    assert terms["Notice period"] == "90 days" and terms["Payment terms"] == "45 days"
    assert terms["Governing law"] == "the State of Delaware"
    assert terms["Liability cap"] == "12 months of fees"
    assert any("breach-notification" in m for m in out.missing_protections)
    assert out.risk_level == "high" and "not legal advice" in out.disclaimer


def test_contract_scanner_role_changes_severity_and_clean_text_is_low() -> None:
    text = ("The Supplier assigns all right, title and interest in the deliverables to the "
            "Client. Each party shall indemnify the other. This agreement is subject to a "
            "data processing agreement under the GDPR. Payment within 30 days of invoice.")
    vendor = scan_contract(ContractInput(text=text, party_role="vendor"))
    buyer = scan_contract(ContractInput(text=text, party_role="customer"))
    assert {f.check: f.severity for f in vendor.findings}["IP assignment"] == "high"
    assert {f.check: f.severity for f in buyer.findings}["IP assignment"] == "info"
    assert {f.check: f.severity for f in buyer.findings}["Indemnity"] == "low"
    assert buyer.risk_score < vendor.risk_score


# ------------------------------------------------------------------------ carbon footprint
def test_carbon_scopes_intensity_and_levers() -> None:
    out = compute_footprint(CarbonInput(reporting_year=2026, electricity_kwh=120_000,
                                        grid_kg_per_kwh=0.2, renewable_pct=50,
                                        natural_gas_kwh=80_000, diesel_litres=3_000,
                                        flight_km=200_000, employees=40, revenue=5e6,
                                        spend_items=[SpendItem(category="Cloud", amount=10_000,
                                                               kg_per_unit=0.5)]))
    assert out.scope_2_location_tonnes == 24 and out.scope_2_market_tonnes == 12
    assert out.scope_1_tonnes == pytest.approx(80_000 * 0.183 / 1000 + 3_000 * 2.68 / 1000)
    assert out.scope_3_tonnes == pytest.approx(30 + 5)
    assert out.total_tonnes == pytest.approx(out.scope_1_tonnes + 12 + 35, abs=0.01)
    assert out.lines[0].source == "Business travel: flights"
    assert out.tonnes_per_employee == pytest.approx(out.total_tonnes / 40, abs=0.01)
    assert out.levers[0].tonnes_saved > 0 and 0 < out.levers_cover_target_pct <= 100
    assert any("default factors" in i for i in out.insights)


def test_carbon_overrides_and_validation() -> None:
    out = compute_footprint(CarbonInput(reporting_year=2026, flight_km=1000,
                                        factor_overrides={"flight_km": 0.25}))
    assert out.total_tonnes == 0.25 and out.lines[0].factor_source == "override"
    with pytest.raises(ValidationError):
        CarbonInput(reporting_year=2026, electricity_kwh=100)  # no grid factor
    with pytest.raises(ValidationError):
        CarbonInput(reporting_year=2026)  # no activity
    with pytest.raises(ValidationError):
        CarbonInput(reporting_year=2026, car_km=1, factor_overrides={"unicorn": 1})
