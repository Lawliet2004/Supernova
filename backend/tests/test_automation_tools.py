from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.tools.base import ToolError
from app.tools.builtin.automation import (
    CronInput,
    ExtractorInput,
    ProfilerInput,
    RulesInput,
    cron_schedule,
    evaluate_rules,
    extract_entities,
    profile_csv,
)

NOW = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)  # a Saturday


# ---------------------------------------------------------------------------------- cron
def test_cron_weekdays_in_timezone() -> None:
    out = cron_schedule(CronInput(expression="0 9 * * MON-FRI", timezone="Asia/Kolkata",
                                  count=3), now=NOW)
    assert out.description == "At 09:00, Monday to Friday"
    assert out.next_runs == ["2026-11-30T09:00:00+05:30", "2026-12-01T09:00:00+05:30",
                             "2026-12-02T09:00:00+05:30"]
    assert out.runs_per_day_estimate == pytest.approx(5 / 7, abs=0.01)


@pytest.mark.parametrize("expr,desc,first", [
    ("*/15 * * * *", "Every 15 minutes", "2026-11-28T10:15:00+00:00"),
    ("@monthly", "At 00:00, on day 1 of the month", "2026-12-01T00:00:00+00:00"),
    ("5 */2 * * *", "At minute 5 past every 2 hours", "2026-11-28T10:05:00+00:00"),
    ("0 9,17 1,15 * *", "At 09:00, 17:00, on day 1 and 15 of the month",
     "2026-12-01T09:00:00+00:00"),
    ("0 0 * * 7", "At 00:00, on Sunday", "2026-11-29T00:00:00+00:00"),
])
def test_cron_descriptions(expr: str, desc: str, first: str) -> None:
    out = cron_schedule(CronInput(expression=expr, count=1), now=NOW)
    assert out.description == desc and out.next_runs == [first]


def test_cron_skips_dst_gap() -> None:
    # 02:30 does not exist in London on the last Sunday of March 2027 (clocks jump 01:00→02:00).
    out = cron_schedule(CronInput(expression="30 1 * 3 SUN", timezone="Europe/London",
                                  count=4), now=NOW)
    assert "2027-03-28" not in " ".join(out.next_runs) and len(out.next_runs) == 4
    assert any("daylight" in n for n in out.notes)


def test_cron_dom_or_dow_and_never() -> None:
    out = cron_schedule(CronInput(expression="0 8 1 * MON", count=3), now=NOW)
    assert out.next_runs[:2] == ["2026-11-30T08:00:00+00:00", "2026-12-01T08:00:00+00:00"]
    assert any("EITHER" in n for n in out.notes)
    never = cron_schedule(CronInput(expression="0 0 30 2 *"), now=NOW)
    assert never.next_runs == [] and never.notes


@pytest.mark.parametrize("bad", ["* * * *", "61 * * * *", "* * * * FUNDAY", "*/0 * * * *",
                                 "5-1 * * * *"])
def test_cron_rejects_invalid(bad: str) -> None:
    with pytest.raises(ToolError):
        cron_schedule(CronInput(expression=bad), now=NOW)


def test_cron_bad_timezone() -> None:
    with pytest.raises(ToolError):
        cron_schedule(CronInput(expression="@daily", timezone="Mars/Olympus"), now=NOW)


# ------------------------------------------------------------------------------ profiler
CSV = """id,name,amount,date,active,notes
1,Acme ,100,2026-01-01,yes,
2,acme,200,2026-01-02,no,
3,Beta,abc,01/02/2026,yes,
4,Gamma,5000,2026-01-04,,
4,Gamma,5000,2026-01-04,,
5,Delta,150,2026-01-05,yes,
"""


def test_profiler_finds_quality_issues() -> None:
    out = profile_csv(ProfilerInput(csv_text=CSV))
    assert out.rows == 6 and out.columns == 6 and out.duplicate_rows == 1
    cols = {c.name: c for c in out.column_profiles}
    assert cols["id"].inferred_type == "integer"
    assert cols["amount"].inferred_type == "integer"
    assert any("non-numeric" in i for i in cols["amount"].issues)
    assert cols["date"].inferred_type == "date" and any("Mixed" in i for i in cols["date"].issues)
    assert cols["active"].inferred_type == "boolean" and cols["active"].missing == 2
    assert cols["notes"].inferred_type == "empty"
    assert any("spaces" in i for i in cols["name"].issues)
    assert any("capitalisation" in i for i in cols["name"].issues)
    assert 0 < out.quality_score < 90
    assert any("duplicate" in s for s in out.suggestions)


def test_profiler_clean_data_and_semicolons() -> None:
    out = profile_csv(ProfilerInput(csv_text="a;b\n1;x\n2;y\n3;z\n4;w\n"))
    assert out.columns == 2 and out.quality_score >= 95
    assert out.column_profiles[0].mean == 2.5
    with pytest.raises(ToolError):
        profile_csv(ProfilerInput(csv_text="only,a,header\n"))


# ----------------------------------------------------------------------------- extractor
TEXT = ("Hi, invoice INV-2026-0042 for $12,500.00 (EUR 3,000 deposit) is due 15 March 2026 "
        "or 2026-03-20. Pay IBAN GB82 WEST 1234 5698 7654 32. Card 4111 1111 1111 1111. "
        "Call +44 20 7946 0958 or mail jane.doe@acme.com. Discount 10%. "
        "See https://acme.com/pay. Please post it.")


def test_extractor_entities() -> None:
    out = extract_entities(ExtractorInput(text=TEXT))
    assert out.emails == ["jane.doe@acme.com"] and out.urls == ["https://acme.com/pay"]
    assert out.phones == ["+44 20 7946 0958"]
    assert [(a.currency, a.value) for a in out.amounts] == [("USD", 12500), ("EUR", 3000)]
    assert out.dates == ["15 March 2026", "2026-03-20"] and out.percentages == ["10%"]
    assert out.reference_numbers == ["INV-2026-0042"]
    assert out.ibans == ["GB82 WEST 1234 5698 7654 32"]
    assert out.card_numbers_masked == ["**** **** **** 1111"]
    assert out.redacted_text is None and out.pii_count == 4


def test_extractor_redacts_and_never_returns_full_card() -> None:
    out = extract_entities(ExtractorInput(text=TEXT, redact=True))
    assert out.redacted_text is not None
    for secret in ("4111 1111 1111 1111", "jane.doe@acme.com", "GB82 WEST", "7946 0958"):
        assert secret not in out.redacted_text
    assert "4111111111111111" not in out.model_dump_json().replace(" ", "")
    assert "[CARD]" in out.redacted_text and "INV-2026-0042" in out.redacted_text


def test_extractor_ignores_invalid_iban_and_non_luhn_numbers() -> None:
    out = extract_entities(ExtractorInput(text="GB00 WEST 1234 5698 7654 32 and 1234 5678 "
                                               "9012 3456"))
    assert out.ibans == [] and out.card_numbers_masked == []


# ---------------------------------------------------------------------------------- rules
RULES = [
    {"name": "CFO", "conditions": [{"field": "amount", "op": "gt", "value": 10_000}],
     "action": "CFO approval"},
    {"name": "Manager", "conditions": [{"field": "amount", "op": "gte", "value": 5_000}],
     "action": "Manager approval"},
    {"name": "Foreign", "match": "any",
     "conditions": [{"field": "country", "op": "in", "value": ["de", "FR"]},
                    {"field": "vendor", "op": "contains", "value": "GmbH"}],
     "action": "Tax review"},
]


def test_rules_route_first_match() -> None:
    out = evaluate_rules(RulesInput(id_field="id", rules=RULES, records=[
        {"id": "E1", "amount": "12,000", "dept": "Sales"},
        {"id": "E2", "amount": 300},
        {"id": "E3", "amount": 6000, "country": "DE"},
        {"id": "E4", "amount": 100, "vendor": "Muster GmbH"}]))
    assert [(r.record, r.action) for r in out.routing] == [
        ("E1", "CFO approval"), ("E2", "No action"), ("E3", "Manager approval"),
        ("E4", "Tax review")]
    hits = {h.rule: h for h in out.rule_hits}
    assert hits["Manager"].matched == 2 and hits["Foreign"].record_ids == ["E3", "E4"]
    assert out.unmatched == 1 and out.action_counts["CFO approval"] == 1


def test_rules_missing_fields_and_type_errors() -> None:
    out = evaluate_rules(RulesInput(rules=[
        {"name": "No PO", "conditions": [{"field": "po", "op": "missing"}], "action": "Ask"},
        {"name": "Not US", "conditions": [{"field": "country", "op": "ne", "value": "US"}],
         "action": "Flag"}], records=[{"po": ""}, {"po": "PO1", "country": "us"}]))
    assert [r.action for r in out.routing] == ["Ask", "No action"]
    with pytest.raises(ToolError):
        evaluate_rules(RulesInput(rules=RULES[:1], records=[{"amount": "lots"}]))
    with pytest.raises(ValidationError):
        RulesInput(rules=[RULES[0], RULES[0]], records=[{"a": 1}])
