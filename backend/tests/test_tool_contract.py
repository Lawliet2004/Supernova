"""Regression guard for the historical "tools ran with empty arguments" bug.

For every registered tool we prove that (a) the schema the model sees declares the same
required fields the validator enforces, and (b) the tool's ``run`` is never invoked when
required arguments are missing, whatever form the empty arguments take.
"""

from __future__ import annotations

import asyncio
from typing import Any, ClassVar

import httpx
import pytest
from pydantic import ConfigDict, Field

from app.config import Settings
from app.services import build_registry
from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput, TransientToolError
from app.tools.registry import ToolRegistry

# Tools allowed to run with no arguments at all. Adding a tool here is a deliberate decision.
NO_REQUIRED_ARGS_ALLOWED = {"get_current_time", "task_list"}

REGISTRY = build_registry(Settings(_env_file=None, env="test"))
ALL_TOOLS = REGISTRY.names()
EMPTY_FORMS: list[Any] = [None, "", "   ", "{}", {}]


@pytest.fixture
def ctx() -> ToolContext:
    return ToolContext(http=httpx.AsyncClient(), user_agent="test")


def test_expected_builtin_tools_registered() -> None:
    assert set(ALL_TOOLS) == {
        "cash_runway", "customer_economics", "revenue_forecast", "break_even_analysis",
        "loan_amortization", "currency_convert", "meeting_planner", "public_holidays",
        "web_search", "get_weather", "wikipedia_summary", "calculator", "get_current_time",
        "email_security_check", "website_security_check", "port_exposure_check", "jwt_inspect",
        "password_breach_range", "npv_irr", "hiring_impact", "saas_metrics", "pricing_optimizer",
        "pipeline_forecast", "funding_round", "business_days", "invoice_builder", "task_create",
        "task_list", "task_complete", "time_series_forecast", "anomaly_detection",
        "ab_test_analyzer", "monte_carlo_scenarios", "inventory_optimizer", "rfm_segmentation",
        "cron_schedule", "data_profiler", "document_extractor", "rules_engine",
        "phishing_analyzer", "lookalike_domains", "security_posture_assessment",
        "cyber_risk_quantifier", "lead_scoring", "churn_risk", "cohort_retention",
        "commission_calculator", "nps_analyzer", "marketing_budget_allocator",
        "decision_matrix", "market_sizing", "project_estimator", "okr_scorer",
        "staffing_planner", "working_capital", "saas_spend_audit", "contract_risk_scanner",
        "carbon_footprint", "scholarly_search", "company_financials", "legal_entity_lookup",
        "open_source_traction", "attention_trends", "country_indicators", "app_store_research",
        "price_sensitivity_meter", "interview_synthesizer", "competitor_landscape",
        "financial_statements", "cash_flow_13_week", "ar_collections", "budget_variance",
        "transaction_analyzer", "price_volume_mix", "pay_equity", "attrition_analyzer",
        "recruiting_funnel", "shift_scheduler", "supplier_scorecard", "abc_xyz_analysis",
        "route_optimizer", "feature_prioritizer", "ticket_triage", "deal_desk_quote",
        "privacy_data_map", "risk_register", "process_mining", "business_health_score"}


# Tools whose inputs are secrets or that need a human's explicit confirmation.
UI_ONLY = {"port_exposure_check", "jwt_inspect", "password_breach_range"}


def test_ui_only_tools_hidden_from_model() -> None:
    offered = {s["function"]["name"] for s in REGISTRY.openai_specs()}
    assert not offered & UI_ONLY
    assert {n for n in ALL_TOOLS if REGISTRY.get(n).exposure == "ui"} == UI_ONLY  # type: ignore[union-attr]
    assert UI_ONLY.isdisjoint(REGISTRY.names("agent"))


@pytest.mark.parametrize("name", sorted(UI_ONLY))
async def test_agent_cannot_call_ui_only_tools(name: str, ctx: ToolContext,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    tool = REGISTRY.get(name)
    assert tool is not None

    async def spy(*a: Any, **k: Any) -> Any:
        raise AssertionError("ui-only tool ran for the agent")

    monkeypatch.setattr(tool, "run", spy)
    ctx.caller = "agent"
    result = await REGISTRY.execute(name, {"domain": "example.com", "confirm_authorized": True,
                                           "token": "a.b.c", "sha1_prefix": "ABCDE"}, ctx)
    assert result.error and result.error.code == "unknown_tool"


@pytest.mark.parametrize("name", ALL_TOOLS)
def test_schema_matches_validator(name: str) -> None:
    tool = REGISTRY.get(name)
    assert tool is not None
    spec = tool.openai_spec()["function"]
    params = spec["parameters"]
    assert spec["description"] and len(spec["description"]) >= 20
    assert params["type"] == "object"
    assert params["additionalProperties"] is False
    pyd_required = {n for n, f in tool.input_model.model_fields.items() if f.is_required()}
    assert set(params["required"]) == pyd_required
    assert set(params["properties"]) == set(tool.input_model.model_fields)
    for prop, schema in params["properties"].items():
        assert schema.get("description"), f"{name}.{prop} has no description"


@pytest.mark.parametrize("name", ALL_TOOLS)
def test_required_args_policy(name: str) -> None:
    tool = REGISTRY.get(name)
    assert tool is not None
    has_required = any(f.is_required() for f in tool.input_model.model_fields.values())
    assert has_required or name in NO_REQUIRED_ARGS_ALLOWED, (
        f"{name} has no required args; add it to NO_REQUIRED_ARGS_ALLOWED if intended")


@pytest.mark.parametrize("empty", EMPTY_FORMS, ids=repr)
@pytest.mark.parametrize("name", sorted(set(ALL_TOOLS) - NO_REQUIRED_ARGS_ALLOWED))
async def test_tool_never_runs_with_missing_args(name: str, empty: Any, ctx: ToolContext,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    tool = REGISTRY.get(name)
    assert tool is not None
    called = False

    async def spy(*a: Any, **k: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("run() must not be called")

    monkeypatch.setattr(tool, "run", spy)
    result = await REGISTRY.execute(name, empty, ctx)
    assert not called
    assert not result.ok and result.error is not None
    assert result.error.code == "invalid_arguments"
    assert "Missing required argument" in result.error.message
    required = {n for n, f in tool.input_model.model_fields.items() if f.is_required()}
    reported = {d["field"] for d in (result.error.details or [])}
    assert required <= reported


@pytest.mark.parametrize("name", ALL_TOOLS)
async def test_unknown_argument_rejected(name: str, ctx: ToolContext) -> None:
    result = await REGISTRY.execute(name, {"definitely_not_a_field": 1}, ctx)
    assert not result.ok and result.error and result.error.code == "invalid_arguments"


@pytest.mark.parametrize("raw,code", [("{not json", "invalid_json"), ("[1,2]", "invalid_arguments"),
                                      ('"text"', "invalid_arguments")])
async def test_malformed_arguments(raw: str, code: str, ctx: ToolContext) -> None:
    result = await REGISTRY.execute("calculator", raw, ctx)
    assert not result.ok and result.error and result.error.code == code


async def test_unknown_tool(ctx: ToolContext) -> None:
    result = await REGISTRY.execute("rm_rf", "{}", ctx)
    assert result.error and result.error.code == "unknown_tool"


async def test_no_arg_tool_runs_on_empty(ctx: ToolContext) -> None:
    result = await REGISTRY.execute("get_current_time", "", ctx)
    assert result.ok and result.data and result.data["timezone"] == "UTC"


# --------------------------------------------------------------- execution behaviour
class EchoIn(ToolInput):
    x: int = Field(description="a number")


class EchoOut(ToolOutput):
    x: int


def make_tool(behaviour: Any, *, timeout: float = 1.0, retries: int = 0,
              out: type[ToolOutput] = EchoOut) -> Tool[Any, Any]:
    class T(Tool[EchoIn, EchoOut]):
        name = "echo"
        description = "Echo a number back for testing purposes."
        input_model = EchoIn
        output_model = out
        timeout_s = timeout
        max_retries = retries
        attempts: ClassVar[int] = 0

        async def run(self, args: EchoIn, ctx: ToolContext) -> Any:
            type(self).attempts += 1
            return await behaviour(args, type(self).attempts)

    return T()


def reg_with(tool: Tool[Any, Any]) -> ToolRegistry:
    r = ToolRegistry()
    r.register(tool)
    return r


async def test_timeout(ctx: ToolContext) -> None:
    async def slow(a: EchoIn, n: int) -> EchoOut:
        await asyncio.sleep(1)
        return EchoOut(x=a.x)

    r = reg_with(make_tool(slow, timeout=0.05))
    res = await r.execute("echo", {"x": 1}, ctx)
    assert res.error and res.error.code == "timeout"


async def test_transient_errors_are_retried(ctx: ToolContext) -> None:
    async def flaky(a: EchoIn, n: int) -> EchoOut:
        if n < 3:
            raise TransientToolError("blip")
        return EchoOut(x=a.x)

    res = await reg_with(make_tool(flaky, retries=2)).execute("echo", {"x": 7}, ctx)
    assert res.ok and res.data == {"x": 7} and res.attempts == 3


async def test_retries_exhausted(ctx: ToolContext) -> None:
    async def down(a: EchoIn, n: int) -> EchoOut:
        raise TransientToolError("still down")

    res = await reg_with(make_tool(down, retries=1)).execute("echo", {"x": 7}, ctx)
    assert res.error and res.error.code == "upstream_unavailable" and res.attempts == 2


async def test_permanent_error_not_retried(ctx: ToolContext) -> None:
    async def bad(a: EchoIn, n: int) -> EchoOut:
        raise ToolError("nope", code="not_found")

    res = await reg_with(make_tool(bad, retries=3)).execute("echo", {"x": 1}, ctx)
    assert res.error and res.error.code == "not_found" and res.attempts == 1


async def test_crash_is_contained_and_not_leaked(ctx: ToolContext) -> None:
    async def boom(a: EchoIn, n: int) -> EchoOut:
        raise RuntimeError("secret internal detail")

    res = await reg_with(make_tool(boom)).execute("echo", {"x": 1}, ctx)
    assert res.error and res.error.code == "internal_error"
    assert "secret" not in res.error.message


async def test_output_schema_enforced(ctx: ToolContext) -> None:
    async def wrong(a: EchoIn, n: int) -> dict[str, Any]:
        return {"x": "not-an-int"}

    res = await reg_with(make_tool(wrong)).execute("echo", {"x": 1}, ctx)
    assert res.error and res.error.code == "internal_error"


async def test_string_number_coercion_is_validated(ctx: ToolContext) -> None:
    async def ok(a: EchoIn, n: int) -> EchoOut:
        return EchoOut(x=a.x)

    r = reg_with(make_tool(ok))
    assert (await r.execute("echo", '{"x": "5"}', ctx)).data == {"x": 5}
    assert not (await r.execute("echo", '{"x": "five"}', ctx)).ok


# ------------------------------------------------------------------- registry contract
def test_register_rejects_permissive_input_model() -> None:
    class Loose(ToolInput):
        model_config = ConfigDict(extra="allow")
        x: int = Field(description="x")

    class T(Tool[Any, Any]):
        name = "loose"
        description = "Loose schema tool for testing."
        input_model = Loose
        output_model = EchoOut

        async def run(self, args: Any, ctx: ToolContext) -> Any:
            return None

    with pytest.raises(TypeError, match="forbid"):
        ToolRegistry().register(T())


def test_register_rejects_undocumented_field() -> None:
    class NoDoc(ToolInput):
        x: int

    class T(Tool[Any, Any]):
        name = "nodoc"
        description = "Tool with undocumented field."
        input_model = NoDoc
        output_model = EchoOut

        async def run(self, args: Any, ctx: ToolContext) -> Any:
            return None

    with pytest.raises(TypeError, match="description"):
        ToolRegistry().register(T())


def test_duplicate_names_rejected() -> None:
    async def ok(a: EchoIn, n: int) -> EchoOut:
        return EchoOut(x=1)

    r = reg_with(make_tool(ok))
    with pytest.raises(ValueError, match="duplicate"):
        r.register(make_tool(ok))


def test_enable_disable_filter() -> None:
    r = build_registry(Settings(_env_file=None, env="test", tools_disabled=["get_weather"]))
    assert "get_weather" not in r.names()
    r = build_registry(Settings(_env_file=None, env="test", tools_enabled=["calculator"]))
    assert r.names() == ["calculator"]
