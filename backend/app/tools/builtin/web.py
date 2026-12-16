"""Network tools backed by free, keyless public APIs (Open-Meteo, Wikipedia)."""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote

import httpx
from pydantic import Field

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput, TransientToolError


async def get_json(ctx: ToolContext, url: str, params: dict[str, Any] | None = None) -> Any:
    """GET JSON, mapping failures onto retryable vs. permanent tool errors."""
    try:
        resp = await ctx.http.get(url, params=params, headers={"User-Agent": ctx.user_agent})
    except (httpx.TimeoutException, httpx.NetworkError) as exc:
        raise TransientToolError("Could not connect to the upstream service.") from exc
    if resp.status_code == 429 or resp.status_code >= 500:
        raise TransientToolError(f"Upstream service unavailable (HTTP {resp.status_code}).")
    if resp.status_code == 404:
        raise ToolError("Nothing found.", code="not_found")
    if resp.status_code >= 400:
        raise ToolError(f"Upstream rejected the request (HTTP {resp.status_code}).",
                        code="upstream_error")
    try:
        return resp.json()
    except ValueError as exc:
        raise TransientToolError("Upstream returned malformed data.") from exc


# ---------------------------------------------------------------------------- weather
WMO_CODES = {
    0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog",
    48: "rime fog", 51: "light drizzle", 53: "drizzle", 55: "dense drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "rain showers",
    81: "rain showers", 82: "violent rain showers", 85: "snow showers", 86: "snow showers",
    95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail",
}


class WeatherInput(ToolInput):
    location: str = Field(min_length=2, max_length=100,
                          description="City or place name, e.g. 'Kolkata' or 'Paris, France'.")
    units: Literal["metric", "imperial"] = Field(default="metric",
                                                 description="metric (°C, km/h) or imperial.")
    days: int = Field(default=3, ge=1, le=7, description="Number of forecast days.")


class DailyForecast(ToolOutput):
    date: str
    condition: str
    temp_max: float | None
    temp_min: float | None
    precipitation_probability: float | None


class WeatherOutput(ToolOutput):
    location: str
    country: str | None
    temperature: float | None
    feels_like: float | None
    humidity_pct: float | None
    wind_speed: float | None
    condition: str
    units: str
    daily: list[DailyForecast]
    source: str = "open-meteo.com"


class WeatherTool(Tool[WeatherInput, WeatherOutput]):
    name = "get_weather"
    description = "Get current weather and a short daily forecast for a named location."
    input_model = WeatherInput
    output_model = WeatherOutput
    timeout_s = 15.0
    max_retries = 2
    category = "information"

    async def run(self, args: WeatherInput, ctx: ToolContext) -> WeatherOutput:
        geo = await get_json(ctx, "https://geocoding-api.open-meteo.com/v1/search",
                             {"name": args.location.split(",")[0].strip(), "count": 1,
                              "format": "json"})
        results = (geo or {}).get("results") or []
        if not results:
            raise ToolError(f"Could not find a place called '{args.location}'.",
                            code="not_found")
        place = results[0]
        imperial = args.units == "imperial"
        fc = await get_json(ctx, "https://api.open-meteo.com/v1/forecast", {
            "latitude": place["latitude"], "longitude": place["longitude"],
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
                       "wind_speed_10m,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                     "precipitation_probability_max",
            "timezone": "auto", "forecast_days": args.days,
            "temperature_unit": "fahrenheit" if imperial else "celsius",
            "wind_speed_unit": "mph" if imperial else "kmh",
        })
        cur = fc.get("current") or {}
        d = fc.get("daily") or {}
        daily = [
            DailyForecast(
                date=day,
                condition=WMO_CODES.get(_idx(d, "weather_code", i), "unknown"),
                temp_max=_idx(d, "temperature_2m_max", i),
                temp_min=_idx(d, "temperature_2m_min", i),
                precipitation_probability=_idx(d, "precipitation_probability_max", i),
            )
            for i, day in enumerate(d.get("time") or [])
        ]
        return WeatherOutput(
            location=place.get("name", args.location), country=place.get("country"),
            temperature=cur.get("temperature_2m"), feels_like=cur.get("apparent_temperature"),
            humidity_pct=cur.get("relative_humidity_2m"), wind_speed=cur.get("wind_speed_10m"),
            condition=WMO_CODES.get(cur.get("weather_code", -1), "unknown"),
            units="°F, mph" if imperial else "°C, km/h", daily=daily,
        )


def _idx(d: dict[str, Any], key: str, i: int) -> Any:
    seq = d.get(key) or []
    return seq[i] if i < len(seq) else None


# -------------------------------------------------------------------------- wikipedia
class WikipediaInput(ToolInput):
    query: str = Field(min_length=1, max_length=200,
                       description="Topic or article title to look up.")
    language: str = Field(
        default="en", pattern=r"^[a-z]{2,3}(-[a-z]{2,8})?$",
        description="Wikipedia language code matching the user's language, e.g. en, hi, bn, "
                    "es, ja.",
    )


class WikipediaOutput(ToolOutput):
    title: str
    summary: str
    url: str
    language: str


class WikipediaTool(Tool[WikipediaInput, WikipediaOutput]):
    name = "wikipedia_summary"
    description = ("Look up a factual topic on Wikipedia and return a short summary with a "
                   "source URL. Use for encyclopedic facts, not news.")
    input_model = WikipediaInput
    output_model = WikipediaOutput
    timeout_s = 12.0
    max_retries = 2
    category = "information"

    async def run(self, args: WikipediaInput, ctx: ToolContext) -> WikipediaOutput:
        # language is regex-validated above, so it cannot inject a different host.
        base = f"https://{args.language}.wikipedia.org"
        search = await get_json(ctx, f"{base}/w/rest.php/v1/search/title",
                                {"q": args.query, "limit": 1})
        pages = (search or {}).get("pages") or []
        if not pages:
            raise ToolError(f"No Wikipedia article found for '{args.query}'.", code="not_found")
        key = pages[0]["key"]
        page = await get_json(ctx, f"{base}/api/rest_v1/page/summary/{quote(key, safe='')}")
        extract = (page.get("extract") or "").strip()
        if not extract:
            raise ToolError("The article has no summary.", code="not_found")
        url = ((page.get("content_urls") or {}).get("desktop") or {}).get("page") \
            or f"{base}/wiki/{quote(key)}"
        return WikipediaOutput(title=page.get("title", key), summary=extract[:1500], url=url,
                               language=args.language)
