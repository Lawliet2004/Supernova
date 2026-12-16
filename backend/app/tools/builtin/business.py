"""Business operations tools: FX, break-even, loans, cross-timezone meetings, holidays."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput, TransientToolError
from app.tools.builtin.web import get_json

_CCY = r"^[A-Za-z]{3}$"


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


# ---------------------------------------------------------------------------- currency
class CurrencyInput(ToolInput):
    amount: float = Field(gt=0, le=1e13, description="Amount to convert.")
    from_currency: str = Field(pattern=_CCY, description="ISO 4217 code, e.g. USD.")
    to_currencies: list[str] = Field(min_length=1, max_length=10,
                                     description="One or more ISO 4217 codes, e.g. ['EUR','INR'].")

    @field_validator("from_currency")
    @classmethod
    def _up(cls, v: str) -> str:
        return v.upper()

    @field_validator("to_currencies")
    @classmethod
    def _codes(cls, v: list[str]) -> list[str]:
        out = []
        for c in v:
            if not re.match(_CCY, c.strip()):
                raise ValueError(f"'{c}' is not a 3-letter currency code")
            out.append(c.strip().upper())
        return out


class CurrencyOutput(ToolOutput):
    amount: float
    from_currency: str
    rate_date: str
    converted: dict[str, float]
    rates: dict[str, float]
    source: str = "European Central Bank via frankfurter.dev"


class CurrencyConvertTool(Tool[CurrencyInput, CurrencyOutput]):
    name = "currency_convert"
    description = ("Convert money between currencies using the latest European Central Bank "
                   "reference rates (updated each working day).")
    input_model = CurrencyInput
    output_model = CurrencyOutput
    timeout_s = 12.0
    max_retries = 2
    category = "business"

    async def run(self, args: CurrencyInput, ctx: ToolContext) -> CurrencyOutput:
        targets = [c for c in args.to_currencies if c != args.from_currency]
        if not targets:
            return CurrencyOutput(amount=args.amount, from_currency=args.from_currency,
                                  rate_date=date.today().isoformat(),
                                  converted={args.from_currency: args.amount},
                                  rates={args.from_currency: 1.0})
        try:
            data = await get_json(ctx, "https://api.frankfurter.dev/v1/latest",
                                  {"base": args.from_currency, "symbols": ",".join(targets)})
        except ToolError as exc:
            if exc.code in ("not_found", "upstream_error"):
                raise ToolError("Unsupported currency code. The ECB publishes rates for about "
                                "30 major currencies.", code="invalid_arguments") from exc
            raise
        rates: dict[str, float] = data.get("rates") or {}
        missing = [c for c in targets if c not in rates]
        if missing:
            raise ToolError(f"No ECB rate for {', '.join(missing)}.", code="invalid_arguments")
        return CurrencyOutput(amount=args.amount, from_currency=args.from_currency,
                              rate_date=str(data.get("date", "")),
                              converted={c: _r(args.amount * rates[c]) for c in targets},
                              rates={c: rates[c] for c in targets})


# --------------------------------------------------------------------------- break-even
class BreakEvenInput(ToolInput):
    fixed_costs: float = Field(ge=0, le=1e12, description="Fixed costs per period (e.g. month).")
    price_per_unit: float = Field(gt=0, le=1e9, description="Selling price per unit.")
    variable_cost_per_unit: float = Field(ge=0, le=1e9,
                                          description="Variable cost per unit sold.")
    expected_units: float | None = Field(default=None, ge=0, le=1e12,
                                         description="Optional expected units per period.")


class BreakEvenOutput(ToolOutput):
    contribution_margin_per_unit: float
    contribution_margin_ratio_pct: float
    break_even_units: float | None
    break_even_revenue: float | None
    expected_profit: float | None
    margin_of_safety_pct: float | None
    notes: list[str]


class BreakEvenTool(Tool[BreakEvenInput, BreakEvenOutput]):
    name = "break_even_analysis"
    description = ("Compute contribution margin, break-even units and revenue, and profit and "
                   "margin of safety at an expected sales volume.")
    input_model = BreakEvenInput
    output_model = BreakEvenOutput
    category = "finance"

    async def run(self, args: BreakEvenInput, ctx: ToolContext) -> BreakEvenOutput:
        return compute_break_even(args)


def compute_break_even(a: BreakEvenInput) -> BreakEvenOutput:
    cm = a.price_per_unit - a.variable_cost_per_unit
    notes: list[str] = []
    if cm <= 0:
        notes.append("Each sale loses money: price must exceed variable cost per unit.")
        be_units = be_rev = None
    else:
        be_units = a.fixed_costs / cm
        be_rev = be_units * a.price_per_unit
    profit = mos = None
    if a.expected_units is not None:
        profit = a.expected_units * cm - a.fixed_costs
        if be_units is not None and a.expected_units > 0:
            mos = (a.expected_units - be_units) / a.expected_units * 100
            if mos < 10:
                notes.append("Margin of safety under 10%: small volume drops cause losses.")
    return BreakEvenOutput(
        contribution_margin_per_unit=_r(cm),
        contribution_margin_ratio_pct=_r(cm / a.price_per_unit * 100),
        break_even_units=None if be_units is None else _r(be_units),
        break_even_revenue=None if be_rev is None else _r(be_rev),
        expected_profit=None if profit is None else _r(profit),
        margin_of_safety_pct=None if mos is None else _r(mos, 1),
        notes=notes,
    )


# ---------------------------------------------------------------------------- loans
class LoanInput(ToolInput):
    principal: float = Field(gt=0, le=1e12, description="Amount borrowed.")
    annual_rate_pct: float = Field(ge=0, le=100, description="Nominal annual interest rate, %.")
    term_months: int = Field(ge=1, le=480, description="Repayment term in months.")
    extra_monthly_payment: float = Field(default=0, ge=0, le=1e10,
                                         description="Optional extra principal paid monthly.")


class LoanYear(ToolOutput):
    year: int
    principal_paid: float
    interest_paid: float
    ending_balance: float


class LoanOutput(ToolOutput):
    monthly_payment: float
    total_interest: float
    total_paid: float
    months_to_payoff: int
    interest_saved_by_extra: float
    yearly: list[LoanYear]


class LoanAmortizationTool(Tool[LoanInput, LoanOutput]):
    name = "loan_amortization"
    description = ("Calculate the monthly payment, total interest and a yearly amortization "
                   "summary for a fixed-rate loan, optionally with extra monthly payments.")
    input_model = LoanInput
    output_model = LoanOutput
    category = "finance"

    async def run(self, args: LoanInput, ctx: ToolContext) -> LoanOutput:
        return compute_loan(args)


def _payment(p: float, r: float, n: int) -> float:
    return p / n if r == 0 else p * r / (1 - (1 + r) ** -n)


def _simulate(p: float, r: float, pay: float, n: int) -> tuple[float, int, list[LoanYear]]:
    bal, total_int, months = p, 0.0, 0
    years: list[LoanYear] = []
    yp = yi = 0.0
    while bal > 0.005 and months < n:
        months += 1
        interest = bal * r
        principal = min(pay - interest, bal)
        bal -= principal
        total_int += interest
        yp += principal
        yi += interest
        if months % 12 == 0 or bal <= 0.005 or months == n:
            years.append(LoanYear(year=(months - 1) // 12 + 1, principal_paid=_r(yp),
                                  interest_paid=_r(yi), ending_balance=_r(max(bal, 0))))
            yp = yi = 0.0
    return total_int, months, years


def compute_loan(a: LoanInput) -> LoanOutput:
    r = a.annual_rate_pct / 100 / 12
    base = _payment(a.principal, r, a.term_months)
    base_interest, _, _ = _simulate(a.principal, r, base, a.term_months)
    interest, months, years = _simulate(a.principal, r, base + a.extra_monthly_payment,
                                        a.term_months)
    return LoanOutput(monthly_payment=_r(base + a.extra_monthly_payment),
                      total_interest=_r(interest), total_paid=_r(a.principal + interest),
                      months_to_payoff=months,
                      interest_saved_by_extra=_r(max(base_interest - interest, 0)),
                      yearly=years)


# --------------------------------------------------------------------- meeting planner
_HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class Participant(ToolInput):
    name: str = Field(default="", max_length=60, description="Optional label, e.g. 'Priya'.")
    timezone: str = Field(max_length=64, description="IANA time zone, e.g. 'Asia/Kolkata'.")
    work_start: str = Field(default="09:00", pattern=_HHMM, description="Local start, HH:MM.")
    work_end: str = Field(default="18:00", pattern=_HHMM, description="Local end, HH:MM.")


class MeetingInput(ToolInput):
    participants: list[Participant] = Field(min_length=2, max_length=12,
                                            description="People and their working hours.")
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$",
                      description="Meeting date YYYY-MM-DD (in UTC terms).")
    duration_minutes: int = Field(default=30, ge=15, le=480, description="Meeting length.")

    @model_validator(mode="after")
    def _hours(self) -> MeetingInput:
        for p in self.participants:
            if p.work_start >= p.work_end:
                raise ValueError(f"work_start must be before work_end for {p.timezone}")
        return self


class LocalTime(ToolOutput):
    name: str
    timezone: str
    start: str
    end: str


class MeetingSlot(ToolOutput):
    start_utc: str
    end_utc: str
    local: list[LocalTime]


class MeetingOutput(ToolOutput):
    slots: list[MeetingSlot]
    overlap_minutes: int
    note: str | None


class MeetingPlannerTool(Tool[MeetingInput, MeetingOutput]):
    name = "meeting_planner"
    description = ("Find meeting times that fall inside every participant's working hours "
                   "across time zones on a given date (handles daylight saving).")
    input_model = MeetingInput
    output_model = MeetingOutput
    category = "business"

    async def run(self, args: MeetingInput, ctx: ToolContext) -> MeetingOutput:
        return plan_meeting(args)


def plan_meeting(a: MeetingInput) -> MeetingOutput:
    try:
        day = date.fromisoformat(a.date)
    except ValueError as exc:
        raise ToolError("Invalid date.", code="invalid_arguments") from exc
    zones: list[ZoneInfo] = []
    for p in a.participants:
        try:
            zones.append(ZoneInfo(p.timezone))
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ToolError(f"Unknown time zone '{p.timezone}'.",
                            code="invalid_arguments") from exc
    # Working windows in UTC for local dates day-1..day+1 (covers zones far from UTC).
    day_start = datetime.combine(day, time(0), UTC)
    day_end = day_start + timedelta(days=1)
    windows: list[list[tuple[datetime, datetime]]] = []
    for p, tz in zip(a.participants, zones, strict=True):
        ws = []
        for offset in (-1, 0, 1):
            d = day + timedelta(days=offset)
            s = datetime.combine(d, time.fromisoformat(p.work_start), tz).astimezone(UTC)
            e = datetime.combine(d, time.fromisoformat(p.work_end), tz).astimezone(UTC)
            s, e = max(s, day_start), min(e, day_end)
            if s < e:
                ws.append((s, e))
        windows.append(ws)
    common = windows[0]
    for ws in windows[1:]:
        common = [(max(s1, s2), min(e1, e2)) for s1, e1 in common for s2, e2 in ws
                  if max(s1, s2) < min(e1, e2)]
    dur = timedelta(minutes=a.duration_minutes)
    slots: list[MeetingSlot] = []
    total = 0
    for s, e in sorted(common):
        total += int((e - s).total_seconds() // 60)
        t = s
        while t + dur <= e and len(slots) < 8:
            slots.append(MeetingSlot(
                start_utc=t.strftime("%H:%M"), end_utc=(t + dur).strftime("%H:%M"),
                local=[LocalTime(name=p.name or p.timezone, timezone=p.timezone,
                                 start=t.astimezone(tz).strftime("%a %H:%M"),
                                 end=(t + dur).astimezone(tz).strftime("%a %H:%M"))
                       for p, tz in zip(a.participants, zones, strict=True)]))
            t += timedelta(minutes=30)
    note = None if slots else ("No common working time. Consider asynchronous updates or "
                               "asking someone to shift their hours.")
    return MeetingOutput(slots=slots, overlap_minutes=total, note=note)


# --------------------------------------------------------------------- public holidays
class HolidaysInput(ToolInput):
    country_code: str = Field(pattern=r"^[A-Za-z]{2}$",
                              description="ISO 3166-1 alpha-2 country code, e.g. DE, US, JP.")
    year: int | None = Field(default=None, ge=1990, le=2100,
                             description="Year; defaults to the current year.")
    upcoming_only: bool = Field(default=True, description="Only holidays from today onward.")


class Holiday(ToolOutput):
    date: str
    name: str
    local_name: str
    nationwide: bool


class HolidaysOutput(ToolOutput):
    country_code: str
    year: int
    holidays: list[Holiday]
    source: str = "date.nager.at"


class PublicHolidaysTool(Tool[HolidaysInput, HolidaysOutput]):
    name = "public_holidays"
    description = ("List public holidays for a country and year, useful for scheduling, "
                   "deadlines and staffing across countries.")
    input_model = HolidaysInput
    output_model = HolidaysOutput
    timeout_s = 12.0
    max_retries = 2
    category = "business"

    async def run(self, args: HolidaysInput, ctx: ToolContext) -> HolidaysOutput:
        cc = args.country_code.upper()
        year = args.year or date.today().year
        resp = await ctx.http.get(f"https://date.nager.at/api/v3/PublicHolidays/{year}/{cc}",
                                  headers={"User-Agent": ctx.user_agent})
        if resp.status_code in (204, 404):
            raise ToolError(f"No public-holiday data is available for '{cc}'. The data source "
                            "covers about 120 countries; India and some others are not included.",
                            code="not_found")
        if resp.status_code >= 500 or resp.status_code == 429:
            raise TransientToolError("Holiday service unavailable.")
        if resp.status_code >= 400:
            raise ToolError("Holiday service rejected the request.", code="upstream_error")
        today = date.today().isoformat()
        items = [Holiday(date=h["date"], name=h.get("name", ""),
                         local_name=h.get("localName", ""), nationwide=bool(h.get("global")))
                 for h in resp.json() if not args.upcoming_only or h["date"] >= today]
        return HolidaysOutput(country_code=cc, year=year, holidays=items[:40])

