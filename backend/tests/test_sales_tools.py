from __future__ import annotations

import itertools

import pytest
from pydantic import ValidationError

from app.tools.builtin.revenue import (
    Account,
    BudgetInput,
    Channel,
    ChurnInput,
    Cohort,
    CohortInput,
    CommissionInput,
    CommissionTier,
    Lead,
    LeadScoringInput,
    NpsInput,
    NpsResponse,
    Rep,
    allocate_budget,
    analyze_cohorts,
    analyze_nps,
    calculate_commissions,
    score_churn,
    score_leads,
)


# ---------------------------------------------------------------------------- lead scoring
def test_hot_lead_outranks_cold_lead_with_reasons() -> None:
    hot = Lead(id="hot", company_size=200, industry="SaaS", seniority="vp", demo_requested=True,
               budget_confirmed=True, pricing_page_views=4, website_visits_30d=12,
               email_engagement_pct=60)
    cold = Lead(id="cold", company_size=5, seniority="individual", website_visits_30d=2,
                days_since_last_activity=120)
    out = score_leads(LeadScoringInput(leads=[cold, hot], target_industries=["saas"]))
    assert [x.id for x in out.leads] == ["hot", "cold"]
    top = out.leads[0]
    # fit 20 (size) + 15 (industry) + 13 (vp); intent 18 + 10 + 9 + 5 + 4.8
    assert top.fit == 48 and top.intent == pytest.approx(46.8)
    assert top.grade == "A" and top.is_mql and "requested a demo" in top.reasons
    assert "demo" in top.next_action.lower()
    assert out.leads[1].grade == "D" and "inactive for 120 days" in out.leads[1].reasons
    assert out.grade_counts == {"A": 1, "B": 0, "C": 0, "D": 1} and out.mql_count == 1


def test_recency_decay_halves_intent_and_no_targets_is_neutral() -> None:
    base = {"id": "x", "demo_requested": True, "budget_confirmed": True, "industry": "Retail"}
    fresh = score_leads(LeadScoringInput(leads=[Lead(**base)])).leads[0]
    stale = score_leads(LeadScoringInput(leads=[Lead(**base, days_since_last_activity=45)])
                        ).leads[0]
    assert stale.intent == pytest.approx(fresh.intent * 0.5)
    assert fresh.fit == 7.5  # industry known but no target list
    with pytest.raises(ValidationError):
        LeadScoringInput(leads=[Lead(id="a")], ideal_company_size_min=500,
                         ideal_company_size_max=10)


# ------------------------------------------------------------------------------ churn risk
def test_churn_ranks_risky_renewal_first_and_explains() -> None:
    risky = Account(id="risky", mrr=2000, logins_last_30d=10, logins_prev_30d=100,
                    seats_purchased=50, seats_active=10, nps_score=3, days_to_renewal=30)
    healthy = Account(id="healthy", mrr=5000, logins_last_30d=120, logins_prev_30d=100,
                      nps_score=10, tenure_months=36)
    out = score_churn(ChurnInput(accounts=[healthy, risky]))
    first = out.accounts[0]
    assert first.id == "risky" and first.level == "high" and first.renewal_soon
    assert first.drivers[0] == "usage down 90% month on month"
    assert first.playbook.startswith("Renewal in 30 days.")
    assert out.accounts[1].level == "low" and out.accounts[1].risk_pct < 5
    assert out.total_arr == 84_000 and out.arr_at_high_risk == 24_000
    assert out.expected_arr_loss == pytest.approx(
        sum(a.expected_arr_loss for a in out.accounts), abs=0.05)


def test_inactive_account_and_failed_payments_raise_risk() -> None:
    quiet = score_churn(ChurnInput(accounts=[Account(id="q", mrr=100, logins_last_30d=0,
                                                     logins_prev_30d=0)])).accounts[0]
    billing = score_churn(ChurnInput(accounts=[Account(id="b", mrr=100, logins_last_30d=50,
                                                       logins_prev_30d=50,
                                                       payment_failures_90d=3)])).accounts[0]
    assert "no logins in 60 days" in quiet.drivers
    assert billing.drivers == ["3 failed payment(s)"] and billing.level == "medium"
    assert "billing" in billing.playbook.lower()


# ------------------------------------------------------------------------ cohort retention
def test_cohort_curve_is_size_weighted_and_projected() -> None:
    out = analyze_cohorts(CohortInput(cohorts=[
        Cohort(label="Jan", size=100, retained=[80, 70, 65, 62, 60]),
        Cohort(label="Feb", size=120, retained=[100, 88, 82, 78]),
        Cohort(label="Mar", size=90, retained=[78, 70, 66]),
    ], monthly_revenue_per_customer=50, gross_margin_pct=80))
    assert out.matrix[0].retention_pct[:2] == [80.0, 70.0]
    assert out.month_1_pct == pytest.approx((80 + 100 + 78) / 310 * 100, abs=0.05)
    assert out.month_6_pct is None and out.month_12_pct is None
    observed = [p for p in out.curve if not p.projected]
    projected = [p for p in out.curve if p.projected]
    assert len(observed) == 5 and observed[-1].cohorts == 1
    assert len(projected) == 19 and projected[-1].month == 24
    assert all(b.retention_pct <= a.retention_pct for a, b in itertools.pairwise(projected))
    assert projected[0].retention_pct <= observed[-1].retention_pct
    assert out.best_cohort == "Mar" and out.worst_cohort == "Jan"
    assert out.ltv == pytest.approx(out.expected_lifetime_months * 50 * 0.8, rel=1e-3)


def test_cohort_flags_impossible_data() -> None:
    out = analyze_cohorts(CohortInput(cohorts=[Cohort(label="A", size=10, retained=[12, 9])]))
    assert any("more retained customers" in i for i in out.insights)


# -------------------------------------------------------------------------- commissions
def test_tiered_commission_bands() -> None:
    out = calculate_commissions(CommissionInput(reps=[
        Rep(name="Asha", quota=100_000, bookings=120_000, base_salary=50_000),
        Rep(name="Ben", quota=100_000, bookings=40_000)]))
    asha, ben = out.reps
    # 50k @ 5% + 50k @ 10% + 20k @ 15%
    assert asha.commission == 10_500 and asha.effective_rate_pct == 8.75
    assert asha.total_compensation == 60_500
    assert [b.bookings_in_tier for b in asha.breakdown] == [50_000, 50_000, 20_000, 0]
    assert ben.commission == 2_000 and ben.total_compensation is None
    assert out.reps_at_or_above_quota == 1 and out.total_commission == 12_500


def test_commission_cap_and_tier_validation() -> None:
    out = calculate_commissions(CommissionInput(
        reps=[Rep(name="Top", quota=100, bookings=300)],
        tiers=[CommissionTier(from_attainment_pct=0, rate_pct=10)], cap_attainment_pct=200))
    assert out.reps[0].commission == 20  # paid on 200, not 300
    assert any("Capped" in i for i in out.insights)
    with pytest.raises(ValidationError):
        CommissionInput(reps=[Rep(name="x", quota=1, bookings=1)],
                        tiers=[CommissionTier(from_attainment_pct=10, rate_pct=5)])
    with pytest.raises(ValidationError):
        CommissionInput(reps=[Rep(name="x", quota=1, bookings=1)],
                        tiers=[CommissionTier(from_attainment_pct=0, rate_pct=5),
                               CommissionTier(from_attainment_pct=0, rate_pct=8)])


# ---------------------------------------------------------------------------------- NPS
def test_nps_score_interval_segments_and_themes() -> None:
    rs = ([NpsResponse(score=10, comment="Love how easy it is", segment="Ent")] * 6
          + [NpsResponse(score=8, segment="Ent")] * 2
          + [NpsResponse(score=3, comment="Too expensive and support is slow", segment="SMB")]
          * 2)
    out = analyze_nps(NpsInput(responses=rs))
    assert out.nps == 40 and out.promoters_pct == 60 and out.detractors_pct == 20
    assert out.ci_low < 40 < out.ci_high
    assert out.distribution[10] == 6 and sum(out.distribution) == 10
    assert [s.segment for s in out.segments] == ["Ent", "SMB"] and out.segments[1].nps == -100
    themes = {t.theme: t for t in out.themes}
    assert themes["Pricing & billing"].effect == "driver of detraction"
    assert themes["Ease of use"].effect == "driver of promotion"
    assert out.comment_sentiment["positive"] == 6 and out.comment_sentiment["negative"] == 2
    assert any("Fewer than 100" in i for i in out.insights)


def test_nps_keywords_match_whole_words_only() -> None:
    out = analyze_nps(NpsInput(responses=[NpsResponse(score=5, comment="The guidance was ok")]))
    assert out.themes == []  # "ui" inside "guidance" is not the Ease-of-use theme


# --------------------------------------------------------------- marketing budget allocator
def _channels() -> list[Channel]:
    return [Channel(name="Search", current_spend=10_000, current_conversions=200),
            Channel(name="Social", current_spend=10_000, current_conversions=100),
            Channel(name="LinkedIn", current_spend=5_000, current_conversions=20)]


def test_budget_moves_money_to_cheapest_marginal_channel_within_limit() -> None:
    out = allocate_budget(BudgetInput(channels=_channels(), total_budget=25_000,
                                      value_per_conversion=200))
    plan = {c.name: c for c in out.channels}
    assert plan["Search"].recommended_spend == pytest.approx(15_000, abs=15)
    assert plan["LinkedIn"].recommended_spend == pytest.approx(2_500, abs=15)
    assert sum(c.recommended_spend for c in out.channels) == pytest.approx(25_000, abs=1)
    assert out.projected_conversions > out.conversions_at_current_mix == pytest.approx(320)
    assert out.uplift_vs_current_mix_pct > 0 and out.projected_roi_pct is not None


def test_budget_without_limit_equalises_marginal_cpa() -> None:
    out = allocate_budget(BudgetInput(channels=_channels(), total_budget=25_000,
                                      max_change_pct=None))
    mcpa = [c.marginal_cpa for c in out.channels]
    assert max(mcpa) - min(mcpa) < 0.05 * min(mcpa)


def test_budget_validation() -> None:
    with pytest.raises(ValidationError):
        BudgetInput(channels=[Channel(name="A", current_spend=1, current_conversions=1)] * 2,
                    total_budget=10)
    with pytest.raises(ValidationError):
        BudgetInput(channels=[Channel(name="A", current_spend=1, current_conversions=1,
                                      min_spend=50),
                              Channel(name="B", current_spend=1, current_conversions=1)],
                    total_budget=10)
