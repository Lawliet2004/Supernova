"""Research tools: network tools against mocked APIs, and the offline analysers."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
import respx
from pydantic import ValidationError

from app.config import Settings
from app.services import build_registry
from app.tools.base import ToolContext, ToolError
from app.tools.builtin import research as R
from app.tools.builtin.market_research import (
    Interview,
    InterviewInput,
    LandscapeInput,
    Product,
    PsmInput,
    PsmResponse,
    landscape,
    psm,
    synthesize,
)


@pytest.fixture
async def ctx() -> ToolContext:
    return ToolContext(http=httpx.AsyncClient(), user_agent="jarvis-test")


@pytest.fixture(autouse=True)
def _clear_ticker_cache() -> None:
    R._TICKER_CACHE.clear()


# ======================================================================= scholarly search
def _work(i: int, cites: int, oa: bool) -> dict[str, Any]:
    return {"id": f"https://openalex.org/W{i}", "display_name": f"Paper {i}",
            "publication_year": 2024, "cited_by_count": cites, "doi": f"https://doi.org/10/{i}",
            "open_access": {"is_oa": oa, "oa_url": f"https://pdf/{i}" if oa else None},
            "authorships": [{"author": {"display_name": f"Author {k}"}} for k in range(6)],
            "primary_location": {"source": {"display_name": "Venue"},
                                 "landing_page_url": f"https://land/{i}"},
            "topics": [{"display_name": "Topic Modeling"}],
            "abstract_inverted_index": {"We": [0], "study": [1], "retrieval": [2]}}


@respx.mock
async def test_scholarly_search(ctx: ToolContext) -> None:
    year = datetime.now(UTC).year
    groups = [{"key": str(y), "count": c} for y, c in
              [(year, 50), (year - 1, 400), (year - 2, 200), (year - 3, 150), (year - 4, 120),
               (year - 5, 100), (year - 6, 100)]]

    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.params
        assert p["search"] == "rag" and "is_oa:true" in p["filter"]
        assert p.get("api_key") == "k123"
        if p.get("group_by") == "publication_year":
            return httpx.Response(200, json={"group_by": groups})
        if p.get("group_by") == "topics.id":
            return httpx.Response(200, json={"group_by": [
                {"key": "T1", "key_display_name": "Topic Modeling", "count": 90}]})
        assert p["sort"] == "cited_by_count:desc"
        return httpx.Response(200, json={"meta": {"count": 1234},
                                         "results": [_work(1, 50, True), _work(2, 900, False)]})

    respx.get(R.OPENALEX).mock(side_effect=handler)
    ctx.extras["openalex_api_key"] = "k123"
    out = await R.ScholarlySearchTool().run(
        R.ScholarlyInput(query="rag", sort="most_cited", open_access_only=True), ctx)
    assert out.total_results == 1234 and len(out.papers) == 2
    p = out.papers[0]
    assert p.authors == ["Author 0", "Author 1", "Author 2", "Author 3"] and p.more_authors == 2
    assert p.url == "https://pdf/1" and p.abstract_snippet and p.abstract_snippet.startswith("We")
    assert out.trend[-1].partial and out.trend[-1].year == year
    assert out.five_year_cagr_pct == 32.0  # 100 -> 400 over 5 years: 4 ** 0.2 - 1
    assert out.momentum == "accelerating"  # +100% last year vs ~31% CAGR
    assert out.top_topics[0].topic == "Topic Modeling"
    assert out.open_access_share_pct == 50.0
    assert any("Paper 2" in i for i in out.insights)


def test_scholarly_years_validated() -> None:
    with pytest.raises(ValidationError):
        R.ScholarlyInput(query="x y", year_from=2025, year_to=2020)


@respx.mock
async def test_openalex_budget_exhausted_is_clear(ctx: ToolContext) -> None:
    respx.get(R.OPENALEX).respond(429)
    with pytest.raises(ToolError) as e:
        await R.ScholarlySearchTool().run(R.ScholarlyInput(query="rag"), ctx)
    assert e.value.code == "rate_limited" and "OPENALEX_API_KEY" in str(e.value)


# ===================================================================== company financials
TICKERS = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
           "1": {"cik_str": 789019, "ticker": "MSFT", "title": "MICROSOFT CORP"},
           "2": {"cik_str": 1067983, "ticker": "BRK-B", "title": "BERKSHIRE HATHAWAY INC"}}


def _fy(end: str, val: float, filed: str = "2026-01-01", form: str = "10-K",
        days: int = 364) -> dict[str, Any]:
    e = date.fromisoformat(end)
    return {"start": date.fromordinal(e.toordinal() - days).isoformat(), "end": end,
            "val": val, "form": form, "filed": filed}


FACTS = {"entityName": "Apple Inc.", "facts": {"us-gaap": {
    # Old concept for one year, newer concept for later ones: they must be merged.
    "Revenues": {"units": {"USD": [_fy("2022-09-24", 100.0),
                                   _fy("2022-09-24", 25.0, days=90)]}},  # quarter: ignored
    "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
        _fy("2023-09-30", 110.0), _fy("2024-09-28", 121.0, filed="2024-11-01"),
        _fy("2024-09-28", 120.0, filed="2025-11-01"),  # restated later: wins
        _fy("2025-09-27", 150.0), _fy("2025-06-28", 1.0, form="10-Q")]}},
    "OperatingIncomeLoss": {"units": {"USD": [_fy("2025-09-27", 45.0),
                                              _fy("2024-09-28", 30.0)]}},
    "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [_fy("2025-09-27", 40.0)]}},
    "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": [_fy("2025-09-27", 10.0)]}},
    "CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": [
        {"end": "2025-09-27", "val": 33.0, "form": "10-K", "filed": "2025-11-01"}]}},
}}}


def test_build_financials_merges_concepts_and_restatements() -> None:
    rows, cur = R.build_financials(FACTS, 3)
    assert cur == "USD"
    assert [r.fiscal_year for r in rows] == [2023, 2024, 2025]
    assert [r.revenue for r in rows] == [110.0, 120.0, 150.0]
    assert rows[0].revenue_growth_pct == 10.0  # seeded from the extra 2022 year
    last = rows[-1]
    assert last.revenue_growth_pct == 25.0 and last.operating_margin_pct == 30.0
    assert last.free_cash_flow == 30.0 and last.fcf_margin_pct == 20.0 and last.cash == 33.0


def test_match_company() -> None:
    rows = list(TICKERS.values())
    assert R.match_company(rows, "aapl")[0]["cik_str"] == 320193
    assert R.match_company(rows, "BRK.B")[0]["ticker"] == "BRK-B"
    assert R.match_company(rows, "Microsoft")[0]["ticker"] == "MSFT"
    with pytest.raises(ToolError) as e:
        R.match_company(rows, "Zzyzx Unlisted GmbH")
    assert e.value.code == "not_found"


@respx.mock
async def test_company_financials_tool(ctx: ToolContext) -> None:
    tick = respx.get(R.SEC_TICKERS).respond(json=TICKERS)
    respx.get("https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json").respond(
        json=FACTS)
    out = await R.CompanyFinancialsTool().run(R.FinancialsInput(company="Apple", years=3), ctx)
    assert out.cik == "0000320193" and out.ticker == "AAPL"
    assert out.revenue_cagr_pct is not None and out.revenue_cagr_pct > 15
    assert out.rule_of_40 == 45.0  # 25% growth + 20% FCF margin
    await R.CompanyFinancialsTool().run(R.FinancialsInput(company="AAPL"), ctx)
    assert tick.call_count == 1  # ticker list is cached


def test_financials_without_data() -> None:
    with pytest.raises(ToolError):
        R.build_financials({"facts": {}}, 5)


# ===================================================================== legal entity lookup
def _lei(lei: str, name: str, *, status: str = "ACTIVE", reg: str = "ISSUED",
         created: str = "2005-01-01T00:00:00Z", legal: str = "US", hq: str = "US",
         ultimate: dict[str, str] | None = None) -> dict[str, Any]:
    return {"type": "lei-records", "id": lei, "attributes": {"lei": lei, "entity": {
        "legalName": {"name": name}, "otherNames": [], "status": status,
        "legalAddress": {"addressLines": ["1 Main St"], "city": "Austin", "country": legal},
        "headquartersAddress": {"addressLines": ["2 Side St"], "city": "X", "country": hq},
        "jurisdiction": "US-TX", "legalForm": {"id": "XX", "other": "Corporation"},
        "category": "GENERAL", "creationDate": created, "registeredAs": "123"},
        "registration": {"status": reg, "lastUpdateDate": "2026-01-01T00:00:00Z",
                         "nextRenewalDate": "2027-01-01T00:00:00Z"}},
        "relationships": {"ultimate-parent": {"links": ultimate or {
            "reporting-exception": "x"}}, "direct-parent": {"links": {}}}}


@respx.mock
async def test_legal_entity_lookup_ranks_locally(ctx: ToolContext) -> None:
    respx.get(R.GLEIF).respond(json={"data": [
        _lei("549300FUVK7778EPII31", "TESLA PROP & CAS INC"),
        _lei("54930043XZGB27CTOV49", "TESLA, INC.")]})
    respx.get(f"{R.GLEIF}/54930043XZGB27CTOV49/ultimate-parent-reporting-exception").respond(
        json={"data": {"attributes": {"reason": "NO_KNOWN_PERSON"}}})
    out = await R.LegalEntityLookupTool().run(R.EntityInput(query="Tesla Inc"), ctx)
    assert out.matches[0].legal_name == "TESLA, INC." and out.matches[0].match_score == 1.0
    assert out.parents[0].exception_reason == "NO_KNOWN_PERSON"
    assert out.risk_level == "low"


@respx.mock
async def test_legal_entity_lookup_by_lei_with_parent(ctx: ToolContext) -> None:
    lei = "549300LUNDEBM31POD20"
    respx.get(f"{R.GLEIF}/{lei}").respond(json={"data": _lei(
        lei, "Tesla Motors Netherlands B.V.", legal="NL", hq="NL",
        ultimate={"lei-record": "x"})})
    respx.get(f"{R.GLEIF}/{lei}/ultimate-parent").respond(
        json={"data": _lei("54930043XZGB27CTOV49", "TESLA, INC.")})
    out = await R.LegalEntityLookupTool().run(R.EntityInput(query=lei.lower()), ctx)
    assert out.parents[0].legal_name == "TESLA, INC." and out.parents[0].relation == "ultimate"
    assert any(c.check == "Ownership" and c.status == "pass" for c in out.checks)


def test_entity_red_flags() -> None:
    e = R._entity(_lei("X" * 18 + "00", "Shell Co", status="INACTIVE", reg="LAPSED",
                       created="2026-10-01T00:00:00Z", legal="KY", hq="GB"), 1.0)
    checks, risk = R.entity_checks(e, [], today=date(2026, 12, 1))
    by = {c.check: c.status for c in checks}
    assert risk == "high" and by["Entity status"] == "fail"
    assert by["LEI registration"] == "warn" and by["Entity age"] == "warn"
    assert by["Registered vs operating country"] == "info"


# ==================================================================== open-source traction
def test_traction_input_normalises() -> None:
    a = R.TractionInput(projects=["https://github.com/langchain-ai/langgraph.git",
                                  "PyPI:Some_Package", "@TanStack/query-core", "npm:react",
                                  "langchain-ai/langgraph"])
    assert a.of("github") == ["langchain-ai/langgraph"]  # de-duplicated
    assert a.of("pypi") == ["some-package"]
    assert a.of("npm") == ["@tanstack/query-core", "react"]
    # Extra URL path segments (tree/main, issues, ...) are dropped, never sent upstream.
    assert R.TractionInput(projects=["github.com/a/b/tree/main/../../x"]).of("github") == ["a/b"]
    for bad in ("../../etc", "owner", "own er/repo", "npm:bad name", "pypi:-x"):
        with pytest.raises(ValidationError):
            R.TractionInput(projects=[bad])
    with pytest.raises(ValidationError):
        R.TractionInput(projects=[])


@respx.mock
async def test_open_source_traction(ctx: ToolContext) -> None:
    now = datetime.now(UTC)
    respx.get("https://api.github.com/repos/acme/fast").respond(json={
        "full_name": "acme/fast", "stargazers_count": 10000, "forks_count": 500,
        "open_issues_count": 20, "subscribers_count": 90, "language": "Python",
        "license": {"spdx_id": "MIT"}, "archived": False, "description": "Fast",
        "created_at": "2022-01-01T00:00:00Z", "pushed_at": now.isoformat()})
    respx.get("https://api.github.com/repos/acme/fast/stats/participation").respond(
        json={"all": [1] * 28 + [2] * 12 + [4] * 12})
    respx.get("https://api.github.com/repos/acme/slow").respond(
        403, headers={"x-ratelimit-remaining": "0"})
    respx.get("https://api.github.com/repos/acme/slow/stats/participation").respond(202)
    respx.get("https://api.npmjs.org/downloads/range/last-year/@acme/ui").respond(json={
        "downloads": [{"downloads": 100} for _ in range(335)] + [{"downloads": 200}
                                                                 for _ in range(30)]})
    respx.get("https://pypistats.org/api/packages/fast/overall").respond(json={"data": [
        {"category": "without_mirrors", "date": f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}",
         "downloads": 10} for i in range(90)] + [
        {"category": "with_mirrors", "date": "2026-01-01", "downloads": 99999}]})
    out = await R.OpenSourceTractionTool().run(R.TractionInput(
        projects=["acme/fast", "acme/slow", "@acme/ui", "pypi:fast"]), ctx)
    repo = out.repos[0]
    assert repo.commits_last_12w == 48 and repo.commits_prev_12w == 24
    assert repo.commit_momentum_pct == 100.0 and repo.active_weeks_of_52 == 52
    assert repo.days_since_push == 0 and repo.health_score >= 90
    assert any("acme/slow" in e and "GITHUB_TOKEN" in e for e in out.errors)
    npm = next(p for p in out.packages if p.registry == "npm")
    assert npm.last_30d == 6000 and npm.prev_30d == 3000 and npm.growth_30d_pct == 100.0
    assert npm.yoy_pct == 100.0
    py = next(p for p in out.packages if p.registry == "pypi")
    assert py.last_30d == 300  # mirrors excluded


def test_repo_health_archived() -> None:
    assert R.repo_health(50000, 1, 52, 50, True, archived=True) == 5
    assert R.repo_health(0, 2000, 0, None, False, archived=False) == 0


# ======================================================================== attention trends
def test_month_window() -> None:
    assert R.month_window(3, date(2026, 2, 15)) == ["2025-11", "2025-12", "2026-01"]


def test_analyse_series_trend_and_seasonality() -> None:
    months = R.month_window(36, date(2027, 1, 10))  # 2024-01 .. 2026-12
    views = [int(1000 * 1.05 ** i * (2 if m.endswith("-12") else 1))
             for i, m in enumerate(months)]
    a = R.analyse_series(views, months)
    assert a["momentum"] == "rising" and 3 < a["trend"] < 8
    assert a["seasonal_peak"] == "December" and a["strength"] > 1.5
    assert a["yoy"] is not None and a["yoy"] > 50


@respx.mock
async def test_attention_trends(ctx: ToolContext) -> None:
    def search(request: httpx.Request) -> httpx.Response:
        q = request.url.params["q"]
        if q == "Nothing here":
            return httpx.Response(200, json={"pages": []})
        return httpx.Response(200, json={"pages": [{"key": q.replace(" ", "_")}]})

    respx.get("https://en.wikipedia.org/w/rest.php/v1/search/title").mock(side_effect=search)

    def views(request: httpx.Request) -> httpx.Response:
        big = "Big_Co" in request.url.path
        months = R.month_window(12, datetime.now(UTC).date())
        return httpx.Response(200, json={"items": [
            {"timestamp": m.replace("-", "") + "0100", "views": (900 if big else 100) + i}
            for i, m in enumerate(months)]})

    route = respx.get(url__regex=r"https://wikimedia\.org/api/rest_v1/metrics/pageviews/"
                                 r"per-article/en\.wikipedia/all-access/user/.+").mock(
        side_effect=views)
    out = await R.AttentionTrendsTool().run(R.AttentionInput(
        topics=["Small Co", "Big Co", "Nothing here"], months=12), ctx)
    assert out.leader == "Big Co" and out.not_found == ["Nothing here"]
    assert out.topics[0].share_of_attention_pct == pytest.approx(90, abs=1)
    assert len(out.topics[0].series) == 12
    url = str(route.calls[0].request.url)
    assert url.endswith("0100/" + url.rsplit("/", 1)[1]) and "/monthly/" in url


# ===================================================================== country indicators
@respx.mock
async def test_country_indicators(ctx: ToolContext) -> None:
    vals = {"SP.POP.TOTL": (1.4e9, 2.1e8), "NY.GDP.MKTP.CD": (3.9e12, 2.2e12),
            "NY.GDP.PCAP.CD": (2700, 10700), "NY.GDP.MKTP.KD.ZG": (6.5, -0.5),
            "FP.CPI.TOTL.ZG": (4.0, 14.0), "IT.NET.USER.ZS": (50.0, 85.0),
            "SP.URB.TOTL.IN.ZS": (36.0, 87.0)}

    def handler(request: httpx.Request) -> httpx.Response:
        ind = request.url.path.rsplit("/", 1)[1]
        assert "/country/IN;BRA;XX/" in request.url.path
        i, b = vals[ind]
        return httpx.Response(200, json=[{"page": 1}, [
            {"country": {"id": "IN", "value": "India"}, "countryiso3code": "IND",
             "date": "2025", "value": i},
            {"country": {"id": "BR", "value": "Brazil"}, "countryiso3code": "BRA",
             "date": "2024", "value": b}]])

    respx.get(url__regex=r"https://api\.worldbank\.org/v2/country/.+").mock(side_effect=handler)
    out = await R.CountryIndicatorsTool().run(
        R.CountryInput(countries=["in", "BRA", "xx"], focus="digital"), ctx)
    assert [c.code for c in out.countries] == ["IN", "BRA"] or \
        [c.code for c in out.countries] == ["BRA", "IN"]
    india = next(c for c in out.countries if c.code == "IN")
    assert india.digital_population == 7e8 and india.data_year == "2025"
    assert out.unknown_codes == ["XX"]
    assert {c.rank for c in out.countries} == {1, 2}
    assert any("inflation 14.0%" in i for i in out.insights)
    assert any("shrank" in i for i in out.insights)


def test_country_codes_validated() -> None:
    with pytest.raises(ValidationError):
        R.CountryInput(countries=["IN/../x"])


# ===================================================================== app store research
@respx.mock
async def test_app_store_research(ctx: ToolContext) -> None:
    def app(name: str, rating: float, count: int, updated: str, price: float = 0.0
            ) -> dict[str, Any]:
        return {"trackName": name, "sellerName": f"{name} Ltd", "averageUserRating": rating,
                "userRatingCount": count, "price": price, "formattedPrice": "Free",
                "primaryGenreName": "Health & Fitness", "releaseDate": "2018-01-01T00:00:00Z",
                "currentVersionReleaseDate": updated, "fileSizeBytes": "50000000",
                "trackViewUrl": f"https://apps.apple.com/{name}", "description": "x" * 500}

    recent = datetime.now(UTC).isoformat()
    route = respx.get("https://itunes.apple.com/search").respond(json={"results": [
        app("Leader", 3.6, 80000, "2023-01-01T00:00:00Z"), app("Second", 4.8, 15000, recent),
        app("Third", 4.5, 4000, recent, 2.99), app("Fresh", 4.9, 900, recent)]})
    out = await R.AppStoreResearchTool().run(R.AppStoreInput(query="habit tracker",
                                                             country="IN"), ctx)
    assert route.calls[0].request.url.params["country"] == "in"
    assert out.leader == "Leader" and out.apps[0].vulnerability == "high"
    assert out.stale_apps == 1 and out.free_share_pct == 75.0
    assert out.concentration_top3_pct == pytest.approx(99.0, abs=0.1)
    assert any("Vulnerable incumbents" in i for i in out.insights)
    assert any("challenger: Fresh" in i for i in out.insights)
    assert out.apps[0].description_snippet and len(out.apps[0].description_snippet) <= 220


@respx.mock
async def test_app_store_no_results(ctx: ToolContext) -> None:
    respx.get("https://itunes.apple.com/search").respond(json={"results": []})
    with pytest.raises(ToolError) as e:
        await R.AppStoreResearchTool().run(R.AppStoreInput(query="zzqq"), ctx)
    assert e.value.code == "not_found"


@respx.mock
async def test_network_failure_is_transient_and_retried(ctx: ToolContext) -> None:
    reg = build_registry(Settings(_env_file=None, env="test"))
    route = respx.get("https://itunes.apple.com/search").mock(side_effect=[
        httpx.ConnectError("down"), httpx.Response(200, json={"results": [
            {"trackName": "A", "userRatingCount": 1}]})])
    res = await reg.execute("app_store_research", {"query": "notes"}, ctx)
    assert res.ok and res.attempts == 2 and route.call_count == 2


# ================================================================ price sensitivity meter
def _psm_responses() -> list[PsmResponse]:
    out = []
    for i in range(100):
        base = 10 + (i % 10)  # 10..19
        out.append(PsmResponse(too_cheap=base * 0.4, cheap=base * 0.7, expensive=base * 1.3,
                               too_expensive=base * 1.8, buy_likelihood_cheap=80,
                               buy_likelihood_expensive=30))
    return out


def test_psm_points_are_ordered_and_plausible() -> None:
    out = psm(PsmInput(responses=_psm_responses(), current_price=30, unit_cost=5))
    pmc, opp = out.point_of_marginal_cheapness, out.optimal_price_point
    ipp, pme = out.indifference_price_point, out.point_of_marginal_expensiveness
    assert None not in (pmc, opp, ipp, pme)
    assert pmc < pme and 4 < opp < 30 and 7 < ipp < 25  # type: ignore[operator]
    assert out.acceptable_range == [pmc, pme]
    assert out.current_price_position == "above the acceptable range"
    assert out.current_price_too_expensive_pct is not None
    assert out.current_price_too_expensive_pct > 50
    assert out.nms is not None and out.nms.respondents == 100
    assert out.nms.profit_max_price is not None
    assert out.nms.profit_max_price >= out.nms.revenue_max_price - 1
    assert len(out.curves) <= 70 and out.curves[0].too_cheap_pct == 100


def test_psm_excludes_inconsistent() -> None:
    bad = PsmResponse(too_cheap=50, cheap=10, expensive=5, too_expensive=1)
    rs = [*_psm_responses()[:10], bad]
    out = psm(PsmInput(responses=rs))
    assert out.excluded_inconsistent == 1 and out.respondents == 10 and out.nms is not None
    with pytest.raises(ValueError):
        psm(PsmInput(responses=[PsmResponse(too_cheap=5, cheap=1, expensive=1,
                                            too_expensive=1)] * 6))


# ================================================================== interview synthesizer
NOTES = [
    ("P1", "SMB", "Reconciling invoices is so frustrating. We do it manually in a spreadsheet "
                  "every week. I wish the bank feed matched invoices automatically. Email me "
                  "at ana@example.com. We use QuickBooks but it is clunky."),
    ("P2", "SMB", "Invoice reconciliation takes forever and we always miss payments. Our "
                  "spreadsheet is a mess. I would pay $50 a month to fix it."),
    ("P3", "Enterprise", "Approvals are slow. Reconciling invoices across three entities is a "
                         "nightmare. QuickBooks can't handle multi-entity."),
    ("P4", "Enterprise", "We need audit trails for approvals. Bank feed errors are a headache."),
]


def test_interview_synthesizer() -> None:
    out = synthesize(InterviewInput(
        interviews=[Interview(participant=p, segment=s, text=t) for p, s, t in NOTES],
        competitors=["QuickBooks", "Xero"]))
    assert out.participants == 4 and out.themes
    names = [t.theme for t in out.themes]
    assert any("invoice" in n or "reconcil" in n for n in names[:3])
    assert all(t.participants >= 2 for t in out.themes)
    assert out.top_pains and out.workarounds and out.wtp_signals
    assert "$50" in out.wtp_signals[0].text  # money quotes rank first
    assert "bank feed" in names and "feed" not in names  # phrase beats its fragment
    assert len(set(names)) == len(names)
    qb = out.competitors[0]
    assert qb.name == "QuickBooks" and qb.participants == 2 and qb.negative_mentions >= 1
    assert len(out.competitors) == 1  # Xero never mentioned
    assert {s.segment for s in out.segments} == {"SMB", "Enterprise"}
    assert len(out.saturation.new_themes_per_interview) == 4 and not out.saturation.saturated
    every_quote = [q.text for t in out.themes for q in t.quotes] + \
        [q.text for q in out.top_pains + out.top_desires + out.workarounds]
    assert not any("ana@example.com" in q for q in every_quote)


def test_stemming_merges_word_forms() -> None:
    from app.tools.builtin.market_research import _stem

    assert _stem("invoices") == _stem("invoice")
    assert _stem("reconciling") == _stem("reconcile") == _stem("reconciliation")
    assert _stem("approvals") == _stem("approval") and _stem("feed") == "feed"


def test_interview_size_cap() -> None:
    with pytest.raises(ValidationError):
        InterviewInput(interviews=[Interview(participant=f"P{i}", text="x" * 20000)
                                   for i in range(11)])


# =================================================================== competitor landscape
def test_competitor_landscape() -> None:
    common = ["Invoicing", "Bank feeds", "Reports"]
    out = landscape(LandscapeInput(products=[
        Product(name="Us", price=30, features=[*common, "AI categorisation"], is_you=True),
        Product(name="BigCo", price=60, features=[*common, "Payroll", "Inventory"], rating=4.2),
        Product(name="Cheapo", price=10, features=["invoicing ", "Bank Feeds"], rating=3.9),
        Product(name="Clone", price=35, features=[*common, "AI categorisation"], rating=4.5),
    ], candidate_features=["Multi-entity", "Payroll", "Reports"]))
    feats = {f.feature.lower(): f for f in out.features}
    assert feats["invoicing"].category == "table_stakes"  # normalised across case/spaces
    assert feats["payroll"].category == "unique"
    us = next(p for p in out.products if p.is_you)
    assert us.on_value_frontier and us.nearest_competitor == "Clone"
    assert us.similarity_pct == 100.0
    clone = next(p for p in out.products if p.name == "Clone")
    assert not clone.on_value_frontier  # Us offers the same for less
    verdicts = {c.feature: c.verdict for c in out.candidates}
    assert verdicts == {"Multi-entity": "white_space", "Payroll": "differentiator",
                        "Reports": "table_stakes"}
    assert out.you is not None and any("Clone" in m for m in out.you.moves)
    assert any("Multi-entity" in m for m in out.you.moves)


def test_landscape_validation() -> None:
    p = Product(name="A", price=1, features=["x"], is_you=True)
    with pytest.raises(ValidationError):
        LandscapeInput(products=[p, p.model_copy(update={"name": "B"})])
    with pytest.raises(ValidationError):
        LandscapeInput(products=[p, p.model_copy(update={"is_you": False})])


def test_psm_crossing_ignores_touching_curves() -> None:
    from app.tools.builtin.market_research import _cross

    xs = [0.0, 1, 2, 3, 4, 5, 6]
    # Both curves sit at 0% from 2 to 3, then part the other way: cross mid-run.
    assert _cross(xs, [1, 1, 0, 0, 0, 0, 0], [0, 0, 0, 0, 1, 1, 1]) == 2.5
    assert _cross(xs, [3, 2, 1, 0.5, -1, -2, -3], [0] * 7) == pytest.approx(3.333, abs=1e-3)
    # Touching and returning to the same side is not a crossing.
    assert _cross(xs, [2, 1, 0, 1, 2, 3, 4], [0] * 7) is None
