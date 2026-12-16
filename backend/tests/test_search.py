from __future__ import annotations

import json

import httpx
import httpx2
import openai
import pytest
import respx

from app.tools.base import ToolContext, ToolError
from app.tools.search import (
    BraveSearch,
    OpenAIWebSearch,
    TavilySearch,
    WebSearchInput,
    WebSearchTool,
    build_search_provider,
)


@pytest.fixture
def http() -> httpx.AsyncClient:
    return httpx.AsyncClient()


@respx.mock
async def test_tavily(http: httpx.AsyncClient) -> None:
    route = respx.post("https://api.tavily.com/search").respond(json={
        "answer": "Rates held at 4%.",
        "results": [{"title": "ECB decision", "url": "https://ecb.europa.eu/x",
                     "content": "The Governing Council decided ... " * 50}]})
    out = await TavilySearch("tvly-key", http).search("ECB rates", "news", 3)
    assert out.provider == "tavily" and out.answer == "Rates held at 4%."
    assert out.results[0].url == "https://ecb.europa.eu/x" and len(out.results[0].snippet) <= 500
    sent = json.loads(route.calls[0].request.content)
    assert sent["topic"] == "news" and sent["max_results"] == 3
    assert route.calls[0].request.headers["authorization"] == "Bearer tvly-key"
    assert "Untrusted" in out.note


@respx.mock
async def test_brave_web_and_news(http: httpx.AsyncClient) -> None:
    respx.get("https://api.search.brave.com/res/v1/web/search").respond(json={
        "web": {"results": [{"title": "A", "url": "https://a.example", "description": "d"}]}})
    respx.get("https://api.search.brave.com/res/v1/news/search").respond(json={
        "results": [{"title": "N", "url": "https://n.example", "description": "n"}]})
    brave = BraveSearch("bsk", http)
    assert (await brave.search("q", "general", 5)).results[0].title == "A"
    assert (await brave.search("q", "news", 5)).results[0].title == "N"


@respx.mock
async def test_bad_key_is_reported(http: httpx.AsyncClient) -> None:
    respx.post("https://api.tavily.com/search").respond(401)
    with pytest.raises(ToolError) as e:
        await TavilySearch("bad", http).search("q", "general", 3)
    assert e.value.code == "provider_auth"


async def test_openai_web_search_parses_citations() -> None:
    body = {
        "id": "resp_1", "object": "response", "created_at": 1, "status": "completed",
        "model": "gpt-4.1-mini", "parallel_tool_calls": True, "tool_choice": "auto",
        "tools": [], "output": [
            {"type": "web_search_call", "id": "ws_1", "status": "completed",
             "action": {"type": "search", "query": "x"}},
            {"type": "message", "id": "msg_1", "status": "completed", "role": "assistant",
             "content": [{"type": "output_text", "text": "Answer with sources.",
                          "annotations": [
                              {"type": "url_citation", "url": "https://src.example/a",
                               "title": "Source A", "start_index": 0, "end_index": 6},
                              {"type": "url_citation", "url": "https://src.example/a",
                               "title": "dup", "start_index": 7, "end_index": 9}]}]}]}
    seen: list[dict[str, object]] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(req.content))
        return httpx2.Response(200, json=body)

    client = openai.AsyncOpenAI(api_key="sk-test", base_url="https://openai.test.invalid/v1",
                                http_client=httpx2.AsyncClient(
                                    transport=httpx2.MockTransport(handler)))
    out = await OpenAIWebSearch(client, "gpt-4.1-mini").search("who won", "general", 5)
    assert out.answer == "Answer with sources."
    assert [h.url for h in out.results] == ["https://src.example/a"]  # de-duplicated
    assert seen[0]["tools"] == [{"type": "web_search"}]


def test_provider_selection(make_settings, http: httpx.AsyncClient) -> None:
    client = openai.AsyncOpenAI(api_key="sk-x")
    s = make_settings()
    assert build_search_provider(s, http, None) is None
    assert isinstance(build_search_provider(s, http, client), OpenAIWebSearch)
    s = make_settings(TAVILY_API_KEY="t", BRAVE_API_KEY="b")
    assert isinstance(build_search_provider(s, http, client), TavilySearch)
    s = make_settings(BRAVE_API_KEY="b")
    assert isinstance(build_search_provider(s, http, client), BraveSearch)
    s = make_settings(TAVILY_API_KEY="t", search_provider="none")
    assert build_search_provider(s, http, client) is None


async def test_tool_without_provider_is_unavailable(http: httpx.AsyncClient) -> None:
    with pytest.raises(ToolError) as e:
        await WebSearchTool().run(WebSearchInput(query="hello"),
                                  ToolContext(http=http, user_agent="t"))
    assert e.value.code == "unavailable"


async def test_dead_search_tool_not_offered(make_client) -> None:
    c, svc = await make_client()  # no keys -> no provider
    assert "web_search" not in (await c.get("/api/config")).json()["tools"]
    assert "web_search" not in {s["function"]["name"] for s in svc.registry.openai_specs()}
