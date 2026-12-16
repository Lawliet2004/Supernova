"""Back-office tools: business-day calendars and invoices."""

from __future__ import annotations

import re
import secrets
from datetime import date, timedelta

from pydantic import Field, field_validator, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput, TransientToolError

_DATE = r"^\d{4}-\d{2}-\d{2}$"


def _parse(d: str, field: str) -> date:
    try:
        return date.fromisoformat(d)
    except ValueError as exc:
        raise ToolError(f"{field} is not a valid date (YYYY-MM-DD).",
                        code="invalid_arguments") from exc


# ---------------------------------------------------------------------- business days
class BusinessDaysInput(ToolInput):
    start_date: str = Field(pattern=_DATE, description="Start date YYYY-MM-DD.")
    end_date: str | None = Field(default=None, pattern=_DATE,
                                 description="Count business days up to this date (inclusive).")
    add_business_days: int | None = Field(default=None, ge=-1000, le=1000,
                                          description="Or: add this many business days to start.")
    country_code: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$",
                                     description="Skip this country's public holidays (ISO-2).")
    weekend_days: list[int] = Field(default=[5, 6], max_length=6,
                                    description="Non-working weekdays, Monday=0 … Sunday=6. "
                                                "Default Saturday and Sunday; e.g. [4,5] for "
                                                "a Friday-Saturday weekend.")

    @field_validator("weekend_days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("weekend days must be 0-6")
        return sorted(set(v))

    @model_validator(mode="after")
    def _one_mode(self) -> BusinessDaysInput:
        if (self.end_date is None) == (self.add_business_days is None):
            raise ValueError("give exactly one of end_date or add_business_days")
        return self


class BusinessDaysOutput(ToolOutput):
    start_date: str
    end_date: str
    business_days: int
    calendar_days: int
    holidays_skipped: list[str]
    note: str | None


class BusinessDaysTool(Tool[BusinessDaysInput, BusinessDaysOutput]):
    name = "business_days"
    description = ("Count working days between two dates, or find the date N working days "
                   "from a start date, skipping weekends and optionally a country's public "
                   "holidays (for deadlines, payment terms and SLAs).")
    input_model = BusinessDaysInput
    output_model = BusinessDaysOutput
    timeout_s = 15.0
    max_retries = 1
    category = "business"

    async def run(self, args: BusinessDaysInput, ctx: ToolContext) -> BusinessDaysOutput:
        start = _parse(args.start_date, "start_date")
        end = _parse(args.end_date, "end_date") if args.end_date else None
        if end is not None:
            if abs((end - start).days) > 3 * 366:
                raise ToolError("Keep the range within three years.", code="invalid_arguments")
            years = range(min(start, end).year, max(start, end).year + 1)
        else:
            assert args.add_business_days is not None
            span = abs(args.add_business_days) * 2 + 30
            years = range((start - timedelta(days=span)).year,
                          (start + timedelta(days=span)).year + 1)
        if len(args.weekend_days) >= 7:
            raise ToolError("At least one weekday must be a working day.",
                            code="invalid_arguments")
        holidays, note = await _holidays(ctx, args.country_code, years)
        return count_business_days(start, end, args.add_business_days, set(args.weekend_days),
                                   holidays, note)


async def _holidays(ctx: ToolContext, cc: str | None,
                    years: range) -> tuple[dict[date, str], str | None]:
    if not cc:
        return {}, None
    out: dict[date, str] = {}
    for y in years:
        try:
            resp = await ctx.http.get(
                f"https://date.nager.at/api/v3/PublicHolidays/{y}/{cc.upper()}",
                headers={"User-Agent": ctx.user_agent})
        except Exception as exc:
            raise TransientToolError("Holiday service unreachable.") from exc
        if resp.status_code in (204, 404):
            return {}, (f"No public-holiday data for {cc.upper()}; only weekends were skipped.")
        if resp.status_code >= 400:
            raise TransientToolError("Holiday service unavailable.")
        for h in resp.json():
            if h.get("global", True):
                out[date.fromisoformat(h["date"])] = h.get("name", "holiday")
    return out, None


def count_business_days(start: date, end: date | None, add: int | None, weekend: set[int],
                        holidays: dict[date, str], note: str | None) -> BusinessDaysOutput:
    def working(d: date) -> bool:
        return d.weekday() not in weekend and d not in holidays

    skipped: list[str] = []
    if end is not None:
        step = 1 if end >= start else -1
        count, d = 0, start
        while d != end:
            d += timedelta(days=step)
            if working(d):
                count += step
            elif d in holidays and d.weekday() not in weekend:
                skipped.append(f"{d.isoformat()} {holidays[d]}")
        result = end
    else:
        assert add is not None
        step = 1 if add >= 0 else -1
        remaining, d = abs(add), start
        while remaining:
            d += timedelta(days=step)
            if working(d):
                remaining -= 1
            elif d in holidays and d.weekday() not in weekend:
                skipped.append(f"{d.isoformat()} {holidays[d]}")
        result, count = d, add
    return BusinessDaysOutput(start_date=start.isoformat(), end_date=result.isoformat(),
                              business_days=count, calendar_days=(result - start).days,
                              holidays_skipped=skipped[:30], note=note)


# --------------------------------------------------------------------------- invoices
class LineItem(ToolInput):
    description: str = Field(min_length=1, max_length=200, description="What was sold.")
    quantity: float = Field(gt=0, le=1e9, description="Quantity.")
    unit_price: float = Field(ge=0, le=1e10, description="Price per unit, before tax.")


class InvoiceInput(ToolInput):
    seller_name: str = Field(min_length=1, max_length=120, description="Your business name.")
    client_name: str = Field(min_length=1, max_length=120, description="Customer name.")
    currency: str = Field(pattern=r"^[A-Za-z]{3}$", description="ISO 4217 code, e.g. USD, INR.")
    line_items: list[LineItem] = Field(min_length=1, max_length=50, description="Invoice lines.")
    tax_rate_pct: float = Field(default=0, ge=0, le=50,
                                description="Sales tax / VAT / GST rate applied after discount, %.")
    tax_label: str = Field(default="Tax", max_length=20, description="e.g. VAT, GST, Sales tax.")
    discount_pct: float = Field(default=0, ge=0, le=100, description="Discount on subtotal, %.")
    issue_date: str | None = Field(default=None, pattern=_DATE,
                                   description="Issue date YYYY-MM-DD; defaults to today.")
    payment_terms_days: int = Field(default=30, ge=0, le=365,
                                    description="Days until payment is due (e.g. 30 = Net 30).")
    invoice_number: str | None = Field(default=None, max_length=40,
                                       description="Optional; generated if omitted.")
    notes: str = Field(default="", max_length=1000, description="Optional payment notes.")

    @field_validator("invoice_number")
    @classmethod
    def _num(cls, v: str | None) -> str | None:
        if v is not None and not re.match(r"^[A-Za-z0-9._/-]+$", v):
            raise ValueError("use letters, digits, '.', '_', '/' or '-'")
        return v


class InvoiceLine(ToolOutput):
    description: str
    quantity: float
    unit_price: float
    amount: float


class InvoiceOutput(ToolOutput):
    invoice_number: str
    seller_name: str
    client_name: str
    currency: str
    issue_date: str
    due_date: str
    lines: list[InvoiceLine]
    subtotal: float
    discount: float
    taxable_amount: float
    tax_label: str
    tax_rate_pct: float
    tax: float
    total: float
    notes: str


class InvoiceBuilderTool(Tool[InvoiceInput, InvoiceOutput]):
    name = "invoice_builder"
    description = ("Build an invoice: line totals, discount, tax, grand total, invoice number "
                   "and due date from payment terms. The Growth tab can print it as a PDF.")
    input_model = InvoiceInput
    output_model = InvoiceOutput
    category = "business"

    async def run(self, args: InvoiceInput, ctx: ToolContext) -> InvoiceOutput:
        return build_invoice(args)


def _money(x: float) -> float:
    return round(x + 1e-9, 2)  # half-up for positive amounts


def build_invoice(a: InvoiceInput, today: date | None = None) -> InvoiceOutput:
    issue = _parse(a.issue_date, "issue_date") if a.issue_date else (today or date.today())
    lines = [InvoiceLine(description=i.description, quantity=i.quantity,
                         unit_price=i.unit_price, amount=_money(i.quantity * i.unit_price))
             for i in a.line_items]
    subtotal = _money(sum(line.amount for line in lines))
    discount = _money(subtotal * a.discount_pct / 100)
    taxable = _money(subtotal - discount)
    tax = _money(taxable * a.tax_rate_pct / 100)
    number = a.invoice_number or f"INV-{issue:%Y%m%d}-{secrets.token_hex(2).upper()}"
    return InvoiceOutput(invoice_number=number, seller_name=a.seller_name,
                         client_name=a.client_name, currency=a.currency.upper(),
                         issue_date=issue.isoformat(),
                         due_date=(issue + timedelta(days=a.payment_terms_days)).isoformat(),
                         lines=lines, subtotal=subtotal, discount=discount,
                         taxable_amount=taxable, tax_label=a.tax_label,
                         tax_rate_pct=a.tax_rate_pct, tax=tax,
                         total=_money(taxable + tax), notes=a.notes)
