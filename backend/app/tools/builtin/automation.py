"""Automation tools: schedules, data-quality checks, document extraction and rule routing.

| tool                | what it automates                                                     |
|---------------------|-----------------------------------------------------------------------|
| cron_schedule       | explain a cron expression and list its next runs in any time zone      |
| data_profiler       | profile a CSV before import: types, gaps, duplicates, outliers, score  |
| document_extractor  | pull emails, amounts, dates, IDs from text; optionally redact PII      |
| rules_engine        | evaluate if-this-then-that rules over records (approvals, routing)     |

None of these tools contacts the network or executes user-supplied code: rules are structured
data compared with a fixed set of operators, never ``eval``.
"""

from __future__ import annotations

import csv
import io
import re
import statistics
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


# =========================================================================== cron schedule
_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
_DAYS = {d: i for i, d in enumerate(["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"])}
_MACROS = {"@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *",
           "@weekly": "0 0 * * 0", "@daily": "0 0 * * *", "@midnight": "0 0 * * *",
           "@hourly": "0 * * * *"}
_FIELDS: tuple[tuple[str, int, int, dict[str, int]], ...] = (
    ("minute", 0, 59, {}), ("hour", 0, 23, {}), ("day of month", 1, 31, {}),
    ("month", 1, 12, _MONTHS), ("day of week", 0, 7, _DAYS))
_DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
_MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August",
                "September", "October", "November", "December"]


class CronInput(ToolInput):
    expression: str = Field(min_length=5, max_length=120,
                            description="Cron expression: 'minute hour day-of-month month "
                                        "day-of-week' (e.g. '0 9 * * MON-FRI') or a macro such "
                                        "as @daily.")
    timezone: str = Field(default="UTC", max_length=64,
                          description="IANA time zone the schedule runs in, e.g. "
                                      "Asia/Kolkata.")
    count: int = Field(default=5, ge=1, le=25, description="How many upcoming runs to list.")
    start: str | None = Field(default=None, max_length=32,
                              description="Optional ISO date-time to list runs after; "
                                          "defaults to now.")


class CronOutput(ToolOutput):
    expression: str
    description: str
    timezone: str
    next_runs: list[str]
    runs_per_day_estimate: float
    notes: list[str]


class CronScheduleTool(Tool[CronInput, CronOutput]):
    name = "cron_schedule"
    description = ("Explain a cron schedule in plain language and list its next run times in "
                   "a time zone (daylight saving aware). Use it to set up or check automated "
                   "reports, backups and reminders.")
    input_model = CronInput
    output_model = CronOutput
    category = "automation"

    async def run(self, args: CronInput, ctx: ToolContext) -> CronOutput:
        return cron_schedule(args)


def _parse_field(raw: str, lo: int, hi: int, names: dict[str, int], label: str) -> set[int]:
    out: set[int] = set()
    for part in raw.upper().split(","):
        step = 1
        if "/" in part:
            part, _, s = part.partition("/")
            if not s.isdigit() or int(s) == 0:
                raise ToolError(f"Invalid step in {label}: '{raw}'.", code="invalid_arguments")
            step = int(s)
        if part in ("*", ""):
            a, b = lo, hi
        else:
            ends = part.split("-")
            if len(ends) > 2:
                raise ToolError(f"Invalid range in {label}: '{raw}'.", code="invalid_arguments")
            vals = []
            for e in ends:
                if e in names:
                    vals.append(names[e])
                elif e.isdigit():
                    vals.append(int(e))
                else:
                    raise ToolError(f"'{e}' is not valid in {label}.", code="invalid_arguments")
            a, b = vals[0], vals[-1]
            if "/" in raw and len(ends) == 1:
                b = hi  # '5/15' means from 5 to the end, every 15
        if not (lo <= a <= hi and lo <= b <= hi) or a > b:
            raise ToolError(f"{label} must be between {lo} and {hi}.", code="invalid_arguments")
        out.update(range(a, b + 1, step))
    return out


def _parse_cron(expr: str) -> tuple[list[set[int]], list[str]]:
    expr = _MACROS.get(expr.strip().lower(), expr.strip())
    parts = expr.split()
    if len(parts) != 5:
        raise ToolError("A cron expression needs exactly 5 fields: minute hour day-of-month "
                        "month day-of-week.", code="invalid_arguments")
    sets = [_parse_field(p, lo, hi, names, label)
            for p, (label, lo, hi, names) in zip(parts, _FIELDS, strict=True)]
    if 7 in sets[4]:
        sets[4] = (sets[4] - {7}) | {0}
    return sets, parts


def _list(vals: list[int], names: list[str] | None = None, offset: int = 0) -> str:
    words = [names[v - offset] if names else str(v) for v in vals]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _describe(sets: list[set[int]], raw: list[str]) -> str:
    mins, hours, dom, months, dow = (sorted(s) for s in sets)
    if raw[0] == "*" and raw[1] == "*":
        when = "Every minute"
    elif raw[0].startswith("*/") and raw[1] == "*":
        when = f"Every {raw[0][2:]} minutes"
    elif raw[1] == "*" and len(mins) == 1:
        when = f"At minute {mins[0]} past every hour"
    elif raw[1].startswith("*/") and len(mins) == 1:
        when = f"At minute {mins[0]} past every {raw[1][2:]} hours"
    elif len(mins) * len(hours) <= 6:
        when = "At " + ", ".join(f"{h:02d}:{m:02d}" for h in hours for m in mins)
    else:
        when = f"At minutes {_list(mins)} past hours {_list(hours)}"
    parts = [when]
    if raw[2] != "*":
        parts.append(f"on day {_list(dom)} of the month")
    if raw[4] != "*":
        if dow == [1, 2, 3, 4, 5]:
            parts.append("Monday to Friday" if raw[2] == "*" else "or Monday to Friday")
        else:
            parts.append(("or on " if raw[2] != "*" else "on ") + _list(dow, _DAY_NAMES))
    if raw[3] != "*":
        parts.append("in " + _list(months, _MONTH_NAMES, 1))
    return ", ".join(parts)


def _matches_day(d: date, sets: list[set[int]], raw: list[str]) -> bool:
    if d.month not in sets[3]:
        return False
    dom_ok = d.day in sets[2]
    dow_ok = (d.isoweekday() % 7) in sets[4]
    if raw[2] != "*" and raw[4] != "*":
        return dom_ok or dow_ok  # classic cron: either restriction matches
    return dom_ok and dow_ok


def cron_schedule(a: CronInput, now: datetime | None = None) -> CronOutput:
    try:
        tz = ZoneInfo(a.timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ToolError(f"Unknown time zone '{a.timezone}'.", code="invalid_arguments") from exc
    sets, raw = _parse_cron(a.expression)
    if a.start:
        try:
            base = datetime.fromisoformat(a.start)
        except ValueError as exc:
            raise ToolError("start must be an ISO date-time.", code="invalid_arguments") from exc
        base = base.replace(tzinfo=tz) if base.tzinfo is None else base.astimezone(tz)
    else:
        base = (now or datetime.now(UTC)).astimezone(tz)
    base = base.replace(second=0, microsecond=0)
    runs: list[str] = []
    notes: list[str] = []
    skipped_gap = False
    times = sorted((h, m) for h in sets[1] for m in sets[0])
    day = base.date()
    matched_days = 0
    for _ in range(366 * 6):
        if _matches_day(day, sets, raw):
            matched_days += 1
            for h, m in times:
                local = datetime(day.year, day.month, day.day, h, m, tzinfo=tz)
                # A wall-clock time inside a DST gap does not exist: skip it.
                if local.astimezone(UTC).astimezone(tz).replace(tzinfo=None) != \
                        local.replace(tzinfo=None):
                    skipped_gap = True
                    continue
                if local > base:
                    runs.append(local.isoformat())
                    if len(runs) >= a.count:
                        break
        if len(runs) >= a.count:
            break
        day += timedelta(days=1)
    if not runs:
        notes.append("This schedule never fires (for example 30 February).")
    if skipped_gap:
        notes.append("Some times fall in a daylight-saving gap and are skipped that day.")
    if raw[2] != "*" and raw[4] != "*":
        notes.append("Both day-of-month and day-of-week are set, so cron runs when EITHER "
                     "matches.")
    day_share = sum(1 for k in range(365) if _matches_day(date(2025, 1, 1) + timedelta(days=k),
                                                          sets, raw)) / 365
    return CronOutput(expression=" ".join(raw), description=_describe(sets, raw),
                      timezone=a.timezone, next_runs=runs,
                      runs_per_day_estimate=_r(len(times) * day_share, 2), notes=notes)


# ============================================================================ data profiler
class ProfilerInput(ToolInput):
    csv_text: str = Field(min_length=1, max_length=500_000,
                          description="CSV data as text, first row as headers.")
    delimiter: str | None = Field(default=None, min_length=1, max_length=1,
                                  description="Column separator; detected automatically when "
                                              "omitted.")


class ColumnProfile(ToolOutput):
    name: str
    inferred_type: Literal["integer", "number", "date", "boolean", "text", "empty"]
    missing: int
    missing_pct: float
    unique: int
    top_values: list[str]
    min: float | None = None
    max: float | None = None
    mean: float | None = None
    median: float | None = None
    std: float | None = None
    outliers: int = 0
    issues: list[str]


class ProfilerOutput(ToolOutput):
    rows: int
    columns: int
    duplicate_rows: int
    quality_score: int
    column_profiles: list[ColumnProfile]
    suggestions: list[str]


class DataProfilerTool(Tool[ProfilerInput, ProfilerOutput]):
    name = "data_profiler"
    description = ("Profile a CSV export before importing or analysing it: column types, "
                   "missing values, duplicates, outliers, inconsistent formats and an overall "
                   "data-quality score with clean-up suggestions.")
    input_model = ProfilerInput
    output_model = ProfilerOutput
    timeout_s = 20.0
    category = "automation"

    async def run(self, args: ProfilerInput, ctx: ToolContext) -> ProfilerOutput:
        return profile_csv(args)


_BOOL = {"true", "false", "yes", "no", "y", "n"}
_DATE_PATTERNS = (re.compile(r"^\d{4}-\d{1,2}-\d{1,2}([ T].*)?$"),
                  re.compile(r"^\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}$"))
_NULLS = {"", "na", "n/a", "null", "none", "nan", "-"}


def _num(v: str) -> float | None:
    s = v.replace(",", "").replace("$", "").replace("€", "").replace("£", "").replace("₹", "")
    s = s.strip()
    if s.endswith("%"):
        s = s[:-1]
    try:
        x = float(s)
    except ValueError:
        return None
    return x if x == x and abs(x) != float("inf") else None


def profile_csv(a: ProfilerInput) -> ProfilerOutput:
    text = a.csv_text.lstrip("﻿")
    delim = a.delimiter
    if delim is None:
        try:
            delim = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|").delimiter
        except csv.Error:
            delim = ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ToolError("Need a header row and at least one data row.", code="invalid_arguments")
    header, data = rows[0], rows[1:]
    if len(data) > 50_000:
        raise ToolError("Keep it under 50,000 rows.", code="invalid_arguments")
    width = len(header)
    ragged = sum(1 for r in data if len(r) != width)
    seen = Counter(tuple(r) for r in data)
    dups = sum(c - 1 for c in seen.values() if c > 1)
    profiles: list[ColumnProfile] = []
    penalties = 0.0
    names = Counter(h.strip().lower() for h in header)
    for ci, raw_name in enumerate(header):
        name = raw_name.strip() or f"column_{ci + 1}"
        col = [r[ci] if ci < len(r) else "" for r in data]
        present = [v for v in col if v.strip().lower() not in _NULLS]
        missing = len(col) - len(present)
        issues: list[str] = []
        if names[raw_name.strip().lower()] > 1:
            issues.append("Duplicate column name.")
        if any(v != v.strip() for v in present):
            issues.append("Leading/trailing spaces.")
        stripped = [v.strip() for v in present]
        nums = [_num(v) for v in stripped]
        kind: Literal["integer", "number", "date", "boolean", "text", "empty"]
        prof: dict[str, Any] = {}
        if not stripped:
            kind = "empty"
            issues.append("Column is empty.")
        elif {v.lower() for v in stripped} <= _BOOL:
            kind = "boolean"
        elif sum(n is not None for n in nums) >= 0.8 * len(stripped):
            vals = [n for n in nums if n is not None]
            kind = "integer" if all(float(v).is_integer() for v in vals) else "number"
            if len(vals) < len(stripped):
                issues.append(f"{len(stripped) - len(vals)} non-numeric value(s) in a numeric "
                              "column.")
            q = statistics.quantiles(vals, n=4) if len(vals) >= 4 else [min(vals), 0, max(vals)]
            iqr = q[2] - q[0]
            outliers = sum(1 for v in vals if v < q[0] - 1.5 * iqr or v > q[2] + 1.5 * iqr) \
                if iqr > 0 else 0
            prof = {"min": _r(min(vals), 4), "max": _r(max(vals), 4),
                    "mean": _r(statistics.fmean(vals), 4), "median": _r(statistics.median(vals), 4),
                    "std": _r(statistics.pstdev(vals), 4) if len(vals) > 1 else 0.0,
                    "outliers": outliers}
            if outliers:
                issues.append(f"{outliers} outlier(s) beyond 1.5 x IQR.")
        elif sum(any(p.match(v) for p in _DATE_PATTERNS) for v in stripped) >= 0.9 * len(stripped):
            kind = "date"
            styles = {"iso" if _DATE_PATTERNS[0].match(v) else "local" for v in stripped}
            if len(styles) > 1:
                issues.append("Mixed date formats (ISO and dd/mm or mm/dd).")
            elif styles == {"local"}:
                issues.append("Ambiguous dd/mm vs mm/dd dates; convert to YYYY-MM-DD.")
        else:
            kind = "text"
            cases = Counter(v.lower() for v in stripped)
            variants = sum(1 for k in cases if len({v for v in stripped if v.lower() == k}) > 1)
            if variants:
                issues.append(f"{variants} value(s) differ only by capitalisation.")
        unique = len(set(stripped))
        if stripped and unique == 1 and len(stripped) > 1:
            issues.append("Constant column (one value).")
        if stripped and unique == len(stripped) == len(col) and kind in ("integer", "text"):
            issues.append("Looks like a unique ID.")
        miss_pct = missing / len(col) * 100
        if miss_pct >= 20:
            issues.append(f"{miss_pct:.0f}% missing.")
        penalties += min(miss_pct / 100, 0.5) + 0.05 * sum(
            1 for i in issues if "ID" not in i and "outlier" not in i)
        top = [f"{v} ({c})" for v, c in Counter(stripped).most_common(3)]
        profiles.append(ColumnProfile(name=name, inferred_type=kind, missing=missing,
                                      missing_pct=_r(miss_pct, 1), unique=unique,
                                      top_values=top, issues=issues, **prof))
    score = 100 - penalties / max(width, 1) * 100 - min(dups / len(data) * 100, 20) - \
        min(ragged / len(data) * 100, 20)
    suggestions: list[str] = []
    if dups:
        suggestions.append(f"Remove {dups} duplicate row(s).")
    if ragged:
        suggestions.append(f"{ragged} row(s) have a different number of fields than the header; "
                           "check for unquoted delimiters.")
    if any("spaces" in i for p in profiles for i in p.issues):
        suggestions.append("Trim whitespace in text fields.")
    if any(p.inferred_type == "date" and p.issues for p in profiles):
        suggestions.append("Standardise dates to ISO 8601 (YYYY-MM-DD).")
    if any(p.missing_pct >= 20 for p in profiles):
        suggestions.append("Decide how to handle sparse columns: fill, flag or drop them.")
    if not suggestions:
        suggestions.append("Data looks clean and ready to import.")
    return ProfilerOutput(rows=len(data), columns=width, duplicate_rows=dups,
                          quality_score=max(0, min(100, round(score))),
                          column_profiles=profiles[:100], suggestions=suggestions)


# ======================================================================= document extractor
class ExtractorInput(ToolInput):
    text: str = Field(min_length=1, max_length=100_000,
                      description="Text of an email, invoice, contract or note.")
    redact: bool = Field(default=False,
                         description="Also return a copy with emails, phone numbers, card "
                                     "numbers and IBANs masked.")


class Amount(ToolOutput):
    raw: str
    currency: str | None
    value: float


class ExtractorOutput(ToolOutput):
    emails: list[str]
    phones: list[str]
    urls: list[str]
    amounts: list[Amount]
    dates: list[str]
    percentages: list[str]
    reference_numbers: list[str]
    ibans: list[str]
    card_numbers_masked: list[str]
    pii_count: int
    redacted_text: str | None


class DocumentExtractorTool(Tool[ExtractorInput, ExtractorOutput]):
    name = "document_extractor"
    description = ("Extract structured data from pasted text (emails, phones, URLs, money "
                   "amounts, dates, invoice/PO numbers, IBANs) and optionally redact personal "
                   "data before sharing. Card numbers are only ever returned masked.")
    input_model = ExtractorInput
    output_model = ExtractorOutput
    category = "automation"

    async def run(self, args: ExtractorInput, ctx: ToolContext) -> ExtractorOutput:
        return extract_entities(args)


_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_URL = re.compile(r"\bhttps?://[^\s<>\"')\]]+", re.I)
_PHONE = re.compile(r"(?<![\w/.-])\+?\(?\d{1,4}\)?[\s.-]?\(?\d{2,4}\)?[\s.-]?\d{3,4}[\s.-]?\d{3,4}"
                    r"(?![\w/-])")
_CUR_SYM = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY"}
_AMOUNT = re.compile(r"(?P<pre>[$€£₹¥]|\b(?:USD|EUR|GBP|INR|JPY|AUD|CAD|CHF|SGD|AED)\s?)"
                     r"\s?(?P<num>\d{1,3}(?:[,\s]\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)"
                     r"(?P<suf>\s?(?:k|m|bn|million|billion)\b)?", re.I)
_AMOUNT_POST = re.compile(r"\b(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s?"
                          r"(?P<cur>USD|EUR|GBP|INR|JPY|AUD|CAD|CHF|SGD|AED)\b")
_MONTH_RE = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
             r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
_DATES = re.compile(rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}[/.]\d{{1,2}}[/.]\d{{2,4}}|"
                    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH_RE}\.?,?\s+\d{{4}}|"
                    rf"{_MONTH_RE}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})\b", re.I)
_PCT = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?\s?%")
# An ID must contain a digit, so words such as "invoice" or "post" are not matched.
_REF = re.compile(r"\b(?:INV|PO|SO|ORD|REF|QUO|CN|BILL)(?:[-#:]\s?|\s)?(?=[A-Z0-9/-]*\d)"
                  r"[A-Z0-9][A-Z0-9/-]{2,24}\b", re.I)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,3})?\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_MULT = {"k": 1e3, "m": 1e6, "million": 1e6, "bn": 1e9, "billion": 1e9}


def _iban_ok(raw: str) -> bool:
    s = raw.replace(" ", "").upper()
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    digits = "".join(str(int(c, 36)) for c in moved)
    return int(digits) % 97 == 1


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _uniq(items: list[str], limit: int = 50) -> list[str]:
    out: list[str] = []
    for i in items:
        if i not in out:
            out.append(i)
    return out[:limit]


def extract_entities(a: ExtractorInput) -> ExtractorOutput:
    t = a.text
    emails = _uniq(_EMAIL.findall(t))
    urls = _uniq([u.rstrip(".,;:") for u in _URL.findall(t)])
    ibans = _uniq([m.group(0) for m in _IBAN.finditer(t) if _iban_ok(m.group(0))])
    cards_raw = [m.group(0) for m in _CARD.finditer(t)
                 if 13 <= len(re.sub(r"\D", "", m.group(0))) <= 19
                 and _luhn(re.sub(r"\D", "", m.group(0)))]
    cards = _uniq(["**** **** **** " + re.sub(r"\D", "", c)[-4:] for c in cards_raw])
    card_digits = {re.sub(r"\D", "", c) for c in cards_raw}
    iban_compact = {i.replace(" ", "") for i in ibans}
    phones = _uniq([p.strip() for p in _PHONE.findall(t)
                    if 8 <= len(re.sub(r"\D", "", p)) <= 15
                    and re.sub(r"\D", "", p) not in card_digits
                    and not _DATES.fullmatch(p.strip())
                    and not any(re.sub(r"\D", "", p) in i for i in iban_compact)])
    amounts: list[Amount] = []
    for m in _AMOUNT.finditer(t):
        pre = m.group("pre").strip()
        val = float(re.sub(r"[,\s]", "", m.group("num")))
        if m.group("suf"):
            val *= _MULT[m.group("suf").strip().lower()]
        amounts.append(Amount(raw=m.group(0).strip(), currency=_CUR_SYM.get(pre, pre.upper()),
                              value=val))
    for m in _AMOUNT_POST.finditer(t):
        amounts.append(Amount(raw=m.group(0).strip(), currency=m.group("cur").upper(),
                              value=float(m.group("num").replace(",", ""))))
    dedup: dict[str, Amount] = {}
    for am in amounts:
        dedup.setdefault(am.raw, am)
    redacted = None
    if a.redact:
        redacted = _EMAIL.sub("[EMAIL]", t)
        for c in cards_raw:
            redacted = redacted.replace(c, "[CARD]")
        for i in ibans:
            redacted = redacted.replace(i, "[IBAN]")
        for p in phones:
            redacted = redacted.replace(p, "[PHONE]")
    return ExtractorOutput(
        emails=emails, phones=phones, urls=urls, amounts=list(dedup.values())[:50],
        dates=_uniq([d.strip() for d in _DATES.findall(t)]),
        percentages=_uniq([p.replace(" ", "") for p in _PCT.findall(t)]),
        reference_numbers=_uniq([r.strip() for r in _REF.findall(t)]),
        ibans=ibans, card_numbers_masked=cards,
        pii_count=len(emails) + len(phones) + len(ibans) + len(cards), redacted_text=redacted)


# ============================================================================== rules engine
Scalar = float | str | bool
Op = Literal["eq", "ne", "gt", "gte", "lt", "lte", "contains", "not_contains", "in", "not_in",
             "exists", "missing"]


class Condition(ToolInput):
    field: str = Field(min_length=1, max_length=64, description="Record field to test.")
    op: Op = Field(description="eq, ne, gt, gte, lt, lte, contains, not_contains, in, not_in, "
                               "exists or missing.")
    value: Scalar | list[Scalar] | None = Field(default=None,
                                                description="Value to compare with (a list for "
                                                            "in / not_in; omit for exists / "
                                                            "missing).")


class Rule(ToolInput):
    name: str = Field(min_length=1, max_length=80, description="Rule name.")
    conditions: list[Condition] = Field(min_length=1, max_length=12,
                                        description="Conditions to test.")
    match: Literal["all", "any"] = Field(default="all",
                                         description="all = AND, any = OR across conditions.")
    action: str = Field(min_length=1, max_length=120,
                        description="What should happen, e.g. 'Route to CFO for approval'.")


class RulesInput(ToolInput):
    records: list[dict[str, Scalar | None]] = Field(
        min_length=1, max_length=2000,
        description="Records to evaluate, e.g. expenses, leads, tickets or orders.")
    rules: list[Rule] = Field(min_length=1, max_length=50,
                              description="Rules in priority order; the first match wins for "
                                          "routing.")
    id_field: str | None = Field(default=None, max_length=64,
                                 description="Field that identifies a record in the output.")
    default_action: str = Field(default="No action", max_length=120,
                                description="Action when no rule matches.")

    @field_validator("records")
    @classmethod
    def _flat(cls, v: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if any(len(r) > 100 for r in v):
            raise ValueError("records can have at most 100 fields")
        return v

    @field_validator("rules")
    @classmethod
    def _unique(cls, v: list[Rule]) -> list[Rule]:
        if len({r.name for r in v}) != len(v):
            raise ValueError("rule names must be unique")
        return v


class RuleHit(ToolOutput):
    rule: str
    action: str
    matched: int
    record_ids: list[str]


class Routed(ToolOutput):
    record: str
    rule: str | None
    action: str


class RulesOutput(ToolOutput):
    rule_hits: list[RuleHit]
    routing: list[Routed]
    unmatched: int
    action_counts: dict[str, int]


class RulesEngineTool(Tool[RulesInput, RulesOutput]):
    name = "rules_engine"
    description = ("Run if-this-then-that automation rules over records (expenses, leads, "
                   "tickets, orders): which rules match, and where each record is routed by "
                   "the first matching rule. Rules are structured conditions, never code.")
    input_model = RulesInput
    output_model = RulesOutput
    category = "automation"

    async def run(self, args: RulesInput, ctx: ToolContext) -> RulesOutput:
        return evaluate_rules(args)


def _coerce(v: Any) -> Any:
    if isinstance(v, str):
        n = _num(v) if re.fullmatch(r"\s*-?[\d,]*\.?\d+\s*", v) else None
        return n if n is not None else v.strip().lower()
    return v


def _test(rec: dict[str, Any], c: Condition) -> bool:
    present = c.field in rec and rec[c.field] not in (None, "")
    if c.op == "exists":
        return present
    if c.op == "missing":
        return not present
    if not present:
        return c.op in ("ne", "not_contains", "not_in")
    left = _coerce(rec[c.field])
    if c.op in ("in", "not_in"):
        opts = c.value if isinstance(c.value, list) else [c.value]
        hit = left in [_coerce(o) for o in opts]
        return hit if c.op == "in" else not hit
    right = _coerce(c.value)
    if c.op in ("contains", "not_contains"):
        hit = str(right).lower() in str(left).lower()
        return hit if c.op == "contains" else not hit
    if c.op == "eq":
        return bool(left == right)
    if c.op == "ne":
        return bool(left != right)
    if isinstance(left, bool) or isinstance(right, bool) or \
            not isinstance(left, int | float) or not isinstance(right, int | float):
        raise ToolError(f"'{c.op}' needs numbers, but {c.field} is {rec[c.field]!r} and the "
                        f"rule value is {c.value!r}.", code="invalid_arguments")
    return {"gt": left > right, "gte": left >= right, "lt": left < right,
            "lte": left <= right}[c.op]


def evaluate_rules(a: RulesInput) -> RulesOutput:
    hits = {r.name: RuleHit(rule=r.name, action=r.action, matched=0, record_ids=[])
            for r in a.rules}
    routing: list[Routed] = []
    counts: Counter[str] = Counter()
    for i, rec in enumerate(a.records):
        rid = str(rec.get(a.id_field, i + 1)) if a.id_field else str(i + 1)
        first: Rule | None = None
        for rule in a.rules:
            results = (_test(rec, c) for c in rule.conditions)
            ok = all(results) if rule.match == "all" else any(results)
            if ok:
                h = hits[rule.name]
                h.matched += 1
                if len(h.record_ids) < 50:
                    h.record_ids.append(rid)
                first = first or rule
        action = first.action if first else a.default_action
        counts[action] += 1
        routing.append(Routed(record=rid, rule=first.name if first else None, action=action))
    return RulesOutput(rule_hits=list(hits.values()), routing=routing[:500],
                       unmatched=sum(1 for r in routing if r.rule is None),
                       action_counts=dict(counts))
