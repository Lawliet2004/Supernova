"""Finance operations and accounting tools.

Deterministic, dependency-free Python: the numbers are computed, never generated.

| tool                  | technique                                                          |
|-----------------------|--------------------------------------------------------------------|
| financial_statements  | P&L and balance sheet from account balances, ratio health checks   |
| cash_flow_13_week     | dated recurring receipts/payments, probability-weighted, low point |
| ar_collections        | ageing buckets, provision-matrix credit loss, dunning stage        |
| budget_variance       | budget vs actual with sign-aware favourability and run-rate landing|
| transaction_analyzer  | bank-line categorisation, recurring charges, duplicates, outliers  |
| price_volume_mix      | revenue bridge: volume, mix, price, new and lost products          |
"""

from __future__ import annotations

import calendar
import datetime as dt
import itertools
import re
import statistics
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


def _today() -> date:
    return datetime.now(UTC).date()


def _div(a: float, b: float) -> float | None:
    return a / b if b else None


Status = Literal["good", "watch", "risk"]


# ==================================================================== financial statements
AccountType = Literal[
    "revenue", "cogs", "opex", "depreciation", "interest", "other_income", "other_expense",
    "tax", "cash", "receivables", "inventory", "other_current_asset", "fixed_asset",
    "payables", "other_current_liability", "long_term_debt", "equity"]

_PL_TYPES = {"revenue", "cogs", "opex", "depreciation", "interest", "other_income",
             "other_expense", "tax"}


class Account(ToolInput):
    name: str = Field(min_length=1, max_length=120, description="Account name, e.g. Salaries.")
    type: AccountType = Field(description="Where the account belongs. Income statement: "
                                          "revenue, cogs, opex, depreciation, interest, "
                                          "other_income, other_expense, tax. Balance sheet: "
                                          "cash, receivables, inventory, other_current_asset, "
                                          "fixed_asset (net), payables, "
                                          "other_current_liability, long_term_debt, equity.")
    amount: float = Field(ge=-1e13, le=1e13, description="Balance for the period. Enter "
                                                         "expenses and liabilities as positive "
                                                         "numbers.")


class StatementsInput(ToolInput):
    accounts: list[Account] = Field(min_length=1, max_length=500,
                                    description="Account balances (a trial balance or a "
                                                "categorised ledger summary).")
    period_months: int = Field(default=12, ge=1, le=12,
                               description="Months the income-statement figures cover; ratios "
                                           "are annualised from it.")


class StatementLine(ToolOutput):
    section: str
    label: str
    amount: float
    pct_of_revenue: float | None


class Ratio(ToolOutput):
    name: str
    value: float
    unit: Literal["x", "%", "days"]
    status: Status
    benchmark: str


class StatementsOutput(ToolOutput):
    income_statement: list[StatementLine]
    balance_sheet: list[StatementLine]
    revenue: float
    gross_profit: float
    ebitda: float
    net_income: float
    gross_margin_pct: float | None
    net_margin_pct: float | None
    balance_check: float | None
    balances: bool | None
    ratios: list[Ratio]
    insights: list[str]


class FinancialStatementsTool(Tool[StatementsInput, StatementsOutput]):
    name = "financial_statements"
    description = ("Build an income statement and balance sheet from account balances (a trial "
                   "balance or categorised ledger totals): gross profit, EBITDA, net income, a "
                   "balance check, and health-rated ratios (margins, current and quick ratio, "
                   "debt to equity, ROE, interest cover, DSO, DIO, DPO).")
    input_model = StatementsInput
    output_model = StatementsOutput
    category = "accounting"

    async def run(self, args: StatementsInput, ctx: ToolContext) -> StatementsOutput:
        return build_statements(args)


def _rate(value: float, good: float, risk: float) -> Status:
    """good/risk thresholds; works for higher-better (good > risk) and lower-better."""
    if good >= risk:
        return "good" if value >= good else "risk" if value < risk else "watch"
    return "good" if value <= good else "risk" if value > risk else "watch"


def build_statements(a: StatementsInput) -> StatementsOutput:
    tot: dict[str, float] = defaultdict(float)
    for acc in a.accounts:
        tot[acc.type] += acc.amount
    rev = tot["revenue"]
    gp = rev - tot["cogs"]
    ebitda = gp - tot["opex"]
    ebit = ebitda - tot["depreciation"]
    pbt = ebit - tot["interest"] + tot["other_income"] - tot["other_expense"]
    ni = pbt - tot["tax"]

    def line(section: str, label: str, amount: float) -> StatementLine:
        return StatementLine(section=section, label=label, amount=_r(amount),
                             pct_of_revenue=_r(amount / rev * 100, 1) if rev else None)

    pl = [line("income", "Revenue", rev), line("income", "Cost of goods sold", -tot["cogs"]),
          line("income", "Gross profit", gp), line("income", "Operating expenses", -tot["opex"]),
          line("income", "EBITDA", ebitda),
          line("income", "Depreciation & amortisation", -tot["depreciation"]),
          line("income", "Operating profit (EBIT)", ebit),
          line("income", "Interest", -tot["interest"]),
          line("income", "Other income less expenses", tot["other_income"] - tot["other_expense"]),
          line("income", "Profit before tax", pbt), line("income", "Tax", -tot["tax"]),
          line("income", "Net income", ni)]

    bs_types = {acc.type for acc in a.accounts} - _PL_TYPES
    bs: list[StatementLine] = []
    ratios: list[Ratio] = []
    insights: list[str] = []
    check: float | None = None
    ann = 12 / a.period_months
    gm = gp / rev * 100 if rev else None
    nm = ni / rev * 100 if rev else None
    if gm is not None:
        ratios.append(Ratio(name="Gross margin", value=_r(gm, 1), unit="%",
                            status=_rate(gm, 50, 25), benchmark="software 70%+, "
                            "e-commerce 30-50%, services 25-50%"))
        ratios.append(Ratio(name="EBITDA margin", value=_r(ebitda / rev * 100, 1), unit="%",
                            status=_rate(ebitda / rev * 100, 15, 0), benchmark="15%+ healthy "
                            "for a mature business"))
        assert nm is not None
        ratios.append(Ratio(name="Net margin", value=_r(nm, 1), unit="%",
                            status=_rate(nm, 10, 0), benchmark="10%+ strong"))
    if bs_types:
        ca = tot["cash"] + tot["receivables"] + tot["inventory"] + tot["other_current_asset"]
        assets = ca + tot["fixed_asset"]
        cl = tot["payables"] + tot["other_current_liability"]
        liab = cl + tot["long_term_debt"]
        eq = tot["equity"]
        bs = [line("assets", "Cash", tot["cash"]),
              line("assets", "Receivables", tot["receivables"]),
              line("assets", "Inventory", tot["inventory"]),
              line("assets", "Other current assets", tot["other_current_asset"]),
              line("assets", "Total current assets", ca),
              line("assets", "Fixed assets (net)", tot["fixed_asset"]),
              line("assets", "Total assets", assets),
              line("liabilities", "Payables", tot["payables"]),
              line("liabilities", "Other current liabilities", tot["other_current_liability"]),
              line("liabilities", "Total current liabilities", cl),
              line("liabilities", "Long-term debt", tot["long_term_debt"]),
              line("liabilities", "Total liabilities", liab),
              line("equity", "Equity", eq)]
        for row in bs:
            row.pct_of_revenue = None
        check = _r(assets - liab - eq)
        if abs(check) > 0.5 and abs(check - ni) <= max(0.5, abs(ni) * 0.001):
            insights.append("Assets exceed liabilities plus equity by exactly this period's "
                            "net income: equity looks like it excludes current-year profit. "
                            "Treating it as retained earnings, the balance sheet balances.")
            eq += ni
            check = 0.0
            bs.append(line("equity", "Current-period profit (retained)", ni))
            bs[-1].pct_of_revenue = None
        elif abs(check) > 0.5:
            insights.append(f"The balance sheet is out by {check:,.2f} (assets minus "
                            "liabilities and equity). Check for missing accounts or "
                            "mis-typed balances before relying on the ratios.")
        if cl:
            cr = ca / cl
            ratios.append(Ratio(name="Current ratio", value=_r(cr), unit="x",
                                status=_rate(cr, 1.5, 1.0), benchmark="1.5-3x comfortable; "
                                "below 1x means short-term debts exceed liquid assets"))
            qr = (tot["cash"] + tot["receivables"]) / cl
            ratios.append(Ratio(name="Quick ratio", value=_r(qr), unit="x",
                                status=_rate(qr, 1.0, 0.7), benchmark="1x+ without "
                                "relying on inventory"))
        if eq > 0:
            de = tot["long_term_debt"] / eq
            ratios.append(Ratio(name="Debt to equity", value=_r(de), unit="x",
                                status=_rate(de, 1.0, 2.0), benchmark="below 1x for most "
                                "small businesses"))
            roe = ni * ann / eq * 100
            ratios.append(Ratio(name="Return on equity", value=_r(roe, 1), unit="%",
                                status=_rate(roe, 15, 5), benchmark="15%+ strong (annualised)"))
        elif tot["equity"] or "equity" in bs_types:
            insights.append("Equity is zero or negative: liabilities exceed assets. Lenders and "
                            "investors will treat this as a solvency warning.")
        if assets:
            roa = ni * ann / assets * 100
            ratios.append(Ratio(name="Return on assets", value=_r(roa, 1), unit="%",
                                status=_rate(roa, 8, 2), benchmark="5-10%+ typical"))
        days = 365 / ann
        if rev and tot["receivables"]:
            dso = tot["receivables"] / rev * days
            ratios.append(Ratio(name="Days sales outstanding", value=_r(dso, 1), unit="days",
                                status=_rate(dso, 45, 75), benchmark="30-45 days on net-30 "
                                "terms"))
        if tot["cogs"] and tot["inventory"]:
            dio = tot["inventory"] / tot["cogs"] * days
            ratios.append(Ratio(name="Days inventory outstanding", value=_r(dio, 1),
                                unit="days", status=_rate(dio, 60, 120),
                                benchmark="depends on sector; lower frees cash"))
        if tot["cogs"] and tot["payables"]:
            dpo = tot["payables"] / tot["cogs"] * days
            ratios.append(Ratio(name="Days payables outstanding", value=_r(dpo, 1),
                                unit="days", status=_rate(dpo, 30, 15),
                                benchmark="30-60 days; much lower leaves cash on the table"))
    if tot["interest"] > 0:
        cover = ebit / tot["interest"]
        ratios.append(Ratio(name="Interest cover", value=_r(cover), unit="x",
                            status=_rate(cover, 3, 1.5), benchmark="3x+ comfortable; "
                            "banks often covenant at 1.5-2x"))
    if not rev:
        insights.append("No revenue accounts: margins cannot be computed.")
    elif gm is not None and nm is not None:
        insights.append(f"Gross margin {gm:.1f}%, net margin {nm:.1f}%: of every 100 of "
                        f"revenue, {tot['cogs'] / rev * 100:.0f} goes to direct costs and "
                        f"{tot['opex'] / rev * 100:.0f} to operating expenses.")
        if ni < 0 and gp > 0:
            insights.append(f"Loss-making at the bottom line, but gross profit is positive: "
                            f"revenue {abs(ni) / (gm / 100):,.0f} higher at today's gross "
                            "margin would break even, other costs unchanged.")
    risks = [r.name for r in ratios if r.status == "risk"]
    if risks:
        insights.append("Ratios at risk: " + ", ".join(risks) + ".")
    return StatementsOutput(income_statement=pl, balance_sheet=bs, revenue=_r(rev),
                            gross_profit=_r(gp), ebitda=_r(ebitda), net_income=_r(ni),
                            gross_margin_pct=_r(gm, 1) if gm is not None else None,
                            net_margin_pct=_r(nm, 1) if nm is not None else None,
                            balance_check=check,
                            balances=None if check is None else abs(check) <= 0.5,
                            ratios=ratios, insights=insights)


# ===================================================================== 13-week cash flow
Frequency = Literal["once", "weekly", "biweekly", "monthly", "quarterly"]


class CashItem(ToolInput):
    name: str = Field(min_length=1, max_length=120, description="What it is, e.g. Payroll.")
    kind: Literal["inflow", "outflow"] = Field(description="Money in or money out.")
    amount: float = Field(gt=0, le=1e12, description="Amount each time it occurs (positive).")
    date: dt.date = Field(description="First (or only) date it occurs, YYYY-MM-DD.")
    frequency: Frequency = Field(default="once", description="How often it repeats.")
    end_date: dt.date | None = Field(default=None, description="Last date it can recur, "
                                                            "optional.")
    probability_pct: float = Field(default=100, ge=0, le=100,
                                   description="Chance it happens on time, %. Use below 100 "
                                               "for uncertain receipts such as overdue "
                                               "invoices.")


class CashFlowInput(ToolInput):
    opening_cash: float = Field(ge=-1e12, le=1e12, description="Cash in the bank at the start.")
    start_date: date = Field(description="First day of week 1, YYYY-MM-DD.")
    items: list[CashItem] = Field(min_length=1, max_length=300,
                                  description="Expected receipts and payments.")
    weeks: int = Field(default=13, ge=4, le=26, description="Weeks to project.")
    min_cash_buffer: float = Field(default=0, ge=0, le=1e12,
                                   description="Lowest balance you are comfortable holding.")


class CashWeek(ToolOutput):
    week: int
    week_start: str
    inflows: float
    outflows: float
    net: float
    closing_cash: float
    closing_cash_certain_only: float
    below_buffer: bool
    top_items: list[str]


class CashFlowOutput(ToolOutput):
    weeks: list[CashWeek]
    ending_cash: float
    lowest_cash: float
    lowest_week: int
    first_shortfall_week: int | None
    funding_needed: float
    total_inflows: float
    total_outflows: float
    at_risk_inflows: float
    insights: list[str]


class CashFlow13WeekTool(Tool[CashFlowInput, CashFlowOutput]):
    name = "cash_flow_13_week"
    description = ("Project a 13-week (rolling weekly) cash flow from opening cash and dated "
                   "receipts and payments that can repeat weekly, fortnightly, monthly or "
                   "quarterly. Uncertain receipts are probability-weighted. Returns weekly "
                   "closing cash, the lowest point, the first week below your buffer and the "
                   "funding needed, plus a worst case that ignores uncertain receipts.")
    input_model = CashFlowInput
    output_model = CashFlowOutput
    category = "accounting"

    async def run(self, args: CashFlowInput, ctx: ToolContext) -> CashFlowOutput:
        return project_cash(args)


def _add_months(d: date, months: int, day: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _occurrences(item: CashItem, end: date) -> list[date]:
    last = min(end, item.end_date) if item.end_date else end
    out: list[date] = []
    d, n = item.date, 0
    while d <= last and len(out) < 400:
        out.append(d)
        n += 1
        if item.frequency == "once":
            break
        if item.frequency == "weekly":
            d = item.date + timedelta(weeks=n)
        elif item.frequency == "biweekly":
            d = item.date + timedelta(weeks=2 * n)
        else:
            step = 1 if item.frequency == "monthly" else 3
            d = _add_months(item.date, step * n, item.date.day)
    return out


def project_cash(a: CashFlowInput) -> CashFlowOutput:
    end = a.start_date + timedelta(days=7 * a.weeks - 1)
    inflow = [0.0] * a.weeks
    outflow = [0.0] * a.weeks
    certain_in = [0.0] * a.weeks
    items: list[dict[str, float]] = [defaultdict(float) for _ in range(a.weeks)]
    before = 0
    for it in a.items:
        for d in _occurrences(it, end):
            if d < a.start_date:
                before += 1
                continue
            w = (d - a.start_date).days // 7
            if it.kind == "inflow":
                inflow[w] += it.amount * it.probability_pct / 100
                if it.probability_pct >= 100:
                    certain_in[w] += it.amount
                items[w][it.name] += it.amount * it.probability_pct / 100
            else:
                outflow[w] += it.amount
                items[w][it.name] -= it.amount
    cash = certain = a.opening_cash
    weeks: list[CashWeek] = []
    for w in range(a.weeks):
        cash += inflow[w] - outflow[w]
        certain += certain_in[w] - outflow[w]
        top = sorted(items[w].items(), key=lambda kv: -abs(kv[1]))[:3]
        weeks.append(CashWeek(week=w + 1,
                              week_start=(a.start_date + timedelta(days=7 * w)).isoformat(),
                              inflows=_r(inflow[w]), outflows=_r(outflow[w]),
                              net=_r(inflow[w] - outflow[w]), closing_cash=_r(cash),
                              closing_cash_certain_only=_r(certain),
                              below_buffer=cash < a.min_cash_buffer,
                              top_items=[f"{k} {v:+,.0f}" for k, v in top]))
    low = min(weeks, key=lambda w: (w.closing_cash, w.week))
    short = next((w.week for w in weeks if w.below_buffer), None)
    need = max(0.0, a.min_cash_buffer - low.closing_cash)
    tin, tout = sum(inflow), sum(outflow)
    at_risk = sum(it.amount * (1 - it.probability_pct / 100) * len(
        [d for d in _occurrences(it, end) if d >= a.start_date])
        for it in a.items if it.kind == "inflow")
    ins = [f"Cash goes from {a.opening_cash:,.0f} to {weeks[-1].closing_cash:,.0f} over "
           f"{a.weeks} weeks; the low point is {low.closing_cash:,.0f} in week {low.week} "
           f"({low.week_start})."]
    if short is not None:
        ins.append(f"Cash first drops below the {a.min_cash_buffer:,.0f} buffer in week "
                   f"{short}. Line up {need:,.0f} before then: chase receivables, defer "
                   "discretionary spend, or draw on a credit line.")
    else:
        ins.append("Cash stays above the buffer in every week.")
    worst = min(w.closing_cash_certain_only for w in weeks)
    if at_risk > 0:
        ins.append(f"{at_risk:,.0f} of expected receipts is uncertain. If none of it arrives, "
                   f"the low point falls to {worst:,.0f}.")
    if before:
        ins.append(f"{before} occurrence(s) dated before week 1 were ignored.")
    burn_weeks = [w for w in weeks if w.net < 0]
    if burn_weeks and len(burn_weeks) >= a.weeks / 2:
        avg = -sum(w.net for w in weeks) / a.weeks
        if avg > 0 and weeks[-1].closing_cash > 0:
            ins.append(f"Average net burn {avg:,.0f} a week: about "
                       f"{weeks[-1].closing_cash / avg:.0f} more weeks of cash after this "
                       "window at the same pace.")
    return CashFlowOutput(weeks=weeks, ending_cash=weeks[-1].closing_cash,
                          lowest_cash=low.closing_cash, lowest_week=low.week,
                          first_shortfall_week=short, funding_needed=_r(need),
                          total_inflows=_r(tin), total_outflows=_r(tout),
                          at_risk_inflows=_r(at_risk), insights=ins)


# ======================================================================== AR collections
_BUCKETS: list[tuple[str, int, int, float]] = [
    ("Not yet due", -10**6, 0, 1.0), ("1-30 days", 1, 30, 3.0), ("31-60 days", 31, 60, 10.0),
    ("61-90 days", 61, 90, 25.0), ("91-180 days", 91, 180, 50.0),
    ("180+ days", 181, 10**6, 90.0)]


class Invoice(ToolInput):
    customer: str = Field(min_length=1, max_length=120, description="Customer name.")
    invoice_id: str = Field(min_length=1, max_length=60, description="Invoice number.")
    amount_due: float = Field(gt=0, le=1e12, description="Unpaid amount still outstanding.")
    due_date: date = Field(description="Payment due date, YYYY-MM-DD.")


class ArInput(ToolInput):
    invoices: list[Invoice] = Field(min_length=1, max_length=2000,
                                    description="Open (unpaid or part-paid) invoices.")
    as_of: date | None = Field(default=None, description="Ageing date, YYYY-MM-DD; default "
                                                         "today.")
    loss_rates_pct: list[float] | None = Field(default=None, min_length=6, max_length=6,
                                               description="Expected loss % for the six "
                                                           "buckets (not due, 1-30, 31-60, "
                                                           "61-90, 91-180, 180+). Default "
                                                           "1, 3, 10, 25, 50, 90.")
    annual_revenue: float | None = Field(default=None, gt=0, le=1e13,
                                         description="Annual credit sales, optional, for DSO.")

    @model_validator(mode="after")
    def _rates(self) -> ArInput:
        if self.loss_rates_pct and any(not 0 <= r <= 100 for r in self.loss_rates_pct):
            raise ValueError("loss rates must be between 0 and 100")
        return self


class ArBucket(ToolOutput):
    label: str
    amount: float
    invoices: int
    share_pct: float
    loss_rate_pct: float
    expected_loss: float


class ArCustomer(ToolOutput):
    customer: str
    outstanding: float
    overdue: float
    oldest_days_overdue: int
    invoices: int
    share_pct: float
    stage: str
    next_action: str
    priority: int


class ArOutput(ToolOutput):
    as_of: str
    total_outstanding: float
    overdue: float
    overdue_pct: float
    weighted_days_overdue: float
    expected_credit_loss: float
    dso_days: float | None
    buckets: list[ArBucket]
    customers: list[ArCustomer]
    insights: list[str]


class ArCollectionsTool(Tool[ArInput, ArOutput]):
    name = "ar_collections"
    description = ("Age accounts receivable: ageing buckets, overdue share, expected credit "
                   "loss (provision matrix), DSO, and a prioritised collections list per "
                   "customer with the dunning stage and next action.")
    input_model = ArInput
    output_model = ArOutput
    category = "accounting"

    async def run(self, args: ArInput, ctx: ToolContext) -> ArOutput:
        return age_receivables(args)


_STAGES: list[tuple[int, str, str]] = [
    (0, "Current", "No action; send a courtesy reminder 3 days before the due date."),
    (14, "Reminder", "Friendly reminder email with the invoice attached."),
    (30, "Follow-up", "Call the payer and confirm a payment date in writing."),
    (60, "Final notice", "Final notice; consider pausing service or new orders."),
    (90, "Escalate", "Escalate: agree a payment plan, or refer to collections."),
    (10**6, "Recovery", "Collections agency or legal review; assess a write-off."),
]


def _stage(days: int) -> tuple[str, str]:
    for limit, name, action in _STAGES:
        if days <= limit:
            return name, action
    return _STAGES[-1][1], _STAGES[-1][2]


def age_receivables(a: ArInput) -> ArOutput:
    as_of = a.as_of or _today()
    rates = a.loss_rates_pct or [b[3] for b in _BUCKETS]
    total = sum(i.amount_due for i in a.invoices)
    b_amt = [0.0] * 6
    b_n = [0] * 6
    per: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    wdays = 0.0
    for inv in a.invoices:
        days = (as_of - inv.due_date).days
        k = next(i for i, b in enumerate(_BUCKETS) if b[1] <= days <= b[2])
        b_amt[k] += inv.amount_due
        b_n[k] += 1
        c = per[inv.customer]
        c["out"] += inv.amount_due
        c["n"] += 1
        c["loss"] += inv.amount_due * rates[k] / 100
        if days > 0:
            c["over"] += inv.amount_due
            c["oldest"] = max(c["oldest"], days)
            wdays += days * inv.amount_due
    buckets = [ArBucket(label=_BUCKETS[i][0], amount=_r(b_amt[i]), invoices=b_n[i],
                        share_pct=_r(b_amt[i] / total * 100, 1), loss_rate_pct=rates[i],
                        expected_loss=_r(b_amt[i] * rates[i] / 100)) for i in range(6)]
    overdue = total - b_amt[0]
    ecl = sum(b.expected_loss for b in buckets)
    customers = []
    for name, c in per.items():
        stage, action = _stage(int(c["oldest"]))
        customers.append(ArCustomer(customer=name, outstanding=_r(c["out"]),
                                    overdue=_r(c["over"]), oldest_days_overdue=int(c["oldest"]),
                                    invoices=int(c["n"]),
                                    share_pct=_r(c["out"] / total * 100, 1), stage=stage,
                                    next_action=action, priority=0))
    # Priority: overdue money weighted by age, so a large, old balance comes first.
    customers.sort(key=lambda c: (-(c.overdue * (1 + c.oldest_days_overdue / 30)),
                                  -c.outstanding, c.customer))
    for i, row in enumerate(customers, 1):
        row.priority = i
    dso = total / a.annual_revenue * 365 if a.annual_revenue else None
    ins = [f"{overdue:,.0f} of {total:,.0f} ({overdue / total * 100:.0f}%) is overdue; "
           f"expected credit loss {ecl:,.0f} at the provision rates used."]
    old = sum(b_amt[3:])
    if old:
        ins.append(f"{old:,.0f} is more than 60 days overdue. Collection odds fall sharply "
                   "after 90 days, so work these accounts first.")
    top = max(customers, key=lambda c: c.outstanding)
    if len(customers) > 1 and top.share_pct >= 30:
        ins.append(f"{top.customer} holds {top.share_pct:.0f}% of receivables: a single "
                   "late payer could strain cash. Consider deposits or shorter terms.")
    if dso is not None and a.annual_revenue:
        ins.append(f"DSO is {dso:.0f} days. Every 10 days cut releases about "
                   f"{a.annual_revenue / 365 * 10:,.0f} of cash.")
    return ArOutput(as_of=as_of.isoformat(), total_outstanding=_r(total), overdue=_r(overdue),
                    overdue_pct=_r(overdue / total * 100, 1),
                    weighted_days_overdue=_r(wdays / overdue, 1) if overdue else 0.0,
                    expected_credit_loss=_r(ecl), dso_days=_r(dso, 1) if dso else None,
                    buckets=buckets, customers=customers[:100], insights=ins)


# ======================================================================= budget variance
class BudgetLine(ToolInput):
    name: str = Field(min_length=1, max_length=120, description="Line item, e.g. Marketing.")
    kind: Literal["revenue", "expense"] = Field(description="Revenue (more is better) or "
                                                           "expense (less is better).")
    budget: float = Field(ge=-1e13, le=1e13, description="Budget for the period to date.")
    actual: float = Field(ge=-1e13, le=1e13, description="Actual for the same period.")
    full_year_budget: float | None = Field(default=None, ge=-1e13, le=1e13,
                                           description="Full-year budget, optional, for a "
                                                       "landing forecast.")


class VarianceInput(ToolInput):
    lines: list[BudgetLine] = Field(min_length=1, max_length=300,
                                    description="Budget and actual by line item.")
    months_elapsed: int | None = Field(default=None, ge=1, le=12,
                                       description="Months of the year the actuals cover, "
                                                   "optional, for a full-year landing.")
    materiality_pct: float = Field(default=10, ge=0, le=100,
                                   description="Variance % that counts as material.")
    materiality_amount: float = Field(default=0, ge=0, le=1e12,
                                      description="Minimum variance amount that counts as "
                                                  "material.")


class VarianceRow(ToolOutput):
    name: str
    kind: str
    budget: float
    actual: float
    variance: float
    variance_pct: float | None
    favourable: bool
    material: bool
    profit_impact: float
    full_year_landing: float | None
    full_year_gap: float | None


class VarianceOutput(ToolOutput):
    rows: list[VarianceRow]
    revenue_budget: float
    revenue_actual: float
    expense_budget: float
    expense_actual: float
    profit_budget: float
    profit_actual: float
    profit_variance: float
    top_drivers: list[str]
    insights: list[str]


class BudgetVarianceTool(Tool[VarianceInput, VarianceOutput]):
    name = "budget_variance"
    description = ("Budget vs actual analysis: variance and % per line, favourable or "
                   "unfavourable (sign-aware for revenue vs expenses), materiality flags, the "
                   "profit bridge's biggest drivers, and a run-rate full-year landing against "
                   "the annual budget.")
    input_model = VarianceInput
    output_model = VarianceOutput
    category = "accounting"

    async def run(self, args: VarianceInput, ctx: ToolContext) -> VarianceOutput:
        return analyze_variance(args)


def analyze_variance(a: VarianceInput) -> VarianceOutput:
    rows: list[VarianceRow] = []
    for ln in a.lines:
        var = ln.actual - ln.budget
        pct = var / abs(ln.budget) * 100 if ln.budget else None
        impact = var if ln.kind == "revenue" else -var
        material = abs(var) >= a.materiality_amount and (pct is None or
                                                         abs(pct) >= a.materiality_pct)
        landing = gap = None
        if a.months_elapsed and ln.full_year_budget is not None:
            landing = ln.actual / a.months_elapsed * 12
            gap = landing - ln.full_year_budget
        rows.append(VarianceRow(name=ln.name, kind=ln.kind, budget=_r(ln.budget),
                                actual=_r(ln.actual), variance=_r(var),
                                variance_pct=_r(pct, 1) if pct is not None else None,
                                favourable=impact >= 0, material=material and var != 0,
                                profit_impact=_r(impact),
                                full_year_landing=_r(landing) if landing is not None else None,
                                full_year_gap=_r(gap) if gap is not None else None))
    rb = sum(r.budget for r in rows if r.kind == "revenue")
    ra = sum(r.actual for r in rows if r.kind == "revenue")
    eb = sum(r.budget for r in rows if r.kind == "expense")
    ea = sum(r.actual for r in rows if r.kind == "expense")
    pv = (ra - ea) - (rb - eb)
    drivers = sorted((r for r in rows if r.profit_impact), key=lambda r: -abs(r.profit_impact))
    top = [f"{r.name}: {r.profit_impact:+,.0f} to profit" for r in drivers[:5]]
    ins = [f"Profit is {pv:+,.0f} vs budget ({ra - ea:,.0f} actual against "
           f"{rb - eb:,.0f} planned)."]
    bad = [r for r in rows if r.material and not r.favourable]
    good = [r for r in rows if r.material and r.favourable]
    if bad:
        ins.append("Material unfavourable variances: " + ", ".join(
            f"{r.name} ({r.variance_pct:+.0f}%)" if r.variance_pct is not None else r.name
            for r in bad[:5]) + ". Ask each owner whether it is timing or a lasting change.")
    if good:
        ins.append("Material favourable variances: " + ", ".join(r.name for r in good[:5]) +
                   ". Check underspends are not simply delayed costs.")
    if a.months_elapsed:
        gaps = [r for r in rows if r.full_year_gap is not None]
        if gaps:
            fy_profit_gap = sum(r.full_year_gap if r.kind == "revenue" else -r.full_year_gap
                                for r in gaps if r.full_year_gap is not None)
            ins.append(f"At the current run-rate, full-year profit lands {fy_profit_gap:+,.0f} "
                       "vs the annual budget (straight-line; adjust for seasonality).")
    return VarianceOutput(rows=rows, revenue_budget=_r(rb), revenue_actual=_r(ra),
                          expense_budget=_r(eb), expense_actual=_r(ea),
                          profit_budget=_r(rb - eb), profit_actual=_r(ra - ea),
                          profit_variance=_r(pv), top_drivers=top, insights=ins)


# =================================================================== transaction analyzer
class Transaction(ToolInput):
    date: dt.date = Field(description="Transaction date, YYYY-MM-DD.")
    description: str = Field(min_length=1, max_length=300,
                             description="Bank or card description / payee.")
    amount: float = Field(ge=-1e12, le=1e12, description="Signed amount: negative for money "
                                                         "out, positive for money in.")
    category: str | None = Field(default=None, max_length=60,
                                 description="Category, if already known; overrides the "
                                             "automatic one.")


class CategoryRule(ToolInput):
    keyword: str = Field(min_length=2, max_length=60, description="Text to look for in the "
                                                                  "description (case "
                                                                  "ignored).")
    category: str = Field(min_length=1, max_length=60, description="Category to assign.")


class TransactionsInput(ToolInput):
    transactions: list[Transaction] = Field(min_length=1, max_length=5000,
                                            description="Bank or card statement lines.")
    rules: list[CategoryRule] = Field(default_factory=list, max_length=200,
                                      description="Your own keyword rules; checked before the "
                                                  "built-in ones.")


_BUILTIN_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Payroll", ("payroll", "salary", "salaries", "wages", "gusto", "deel", "rippling",
                 "remote.com", "pf contribution", "esic")),
    ("Rent & office", ("rent", "lease", "wework", "regus", "coworking")),
    ("Software & SaaS", ("aws", "amazon web services", "google cloud", "gcp", "azure",
                         "microsoft", "google workspace", "gsuite", "slack", "zoom", "notion",
                         "github", "atlassian", "jira", "figma", "openai", "anthropic",
                         "dropbox", "salesforce", "hubspot", "adobe", "canva", "vercel",
                         "heroku", "digitalocean", "cloudflare", "zoho", "freshworks",
                         "intercom", "mailchimp", "shopify subscription")),
    ("Advertising", ("google ads", "facebook ads", "facebk", "meta ads", "linkedin ads",
                     "twitter ads", "x ads", "tiktok ads", "bing ads", "adwords")),
    ("Travel", ("uber", "ola ", "lyft", "airline", "airways", "indigo", "air india",
                "makemytrip", "booking.com", "airbnb", "hotel", "expedia", "irctc", "rail")),
    ("Meals", ("swiggy", "zomato", "doordash", "ubereats", "uber eats", "restaurant", "cafe",
               "starbucks", "grubhub", "deliveroo")),
    ("Utilities & telecom", ("electric", "electricity", "water bill", "internet", "broadband",
                             "airtel", "jio", "vodafone", "verizon", "comcast", "at&t",
                             "t-mobile", "bescom", "tata power")),
    ("Taxes", ("gst", "vat", "tds", "income tax", "irs", "hmrc", "tax payment",
               "advance tax")),
    ("Bank fees & interest", ("bank charge", "service charge", "fee", "interest charged",
                              "overdraft", "wire charge", "forex markup")),
    ("Professional services", ("legal", "law firm", "attorney", "accountant", "accounting",
                               "audit", "consulting", "chartered", "ca firm", "advisory")),
    ("Supplies & equipment", ("amazon", "flipkart", "staples", "office depot", "ikea",
                              "apple store", "dell", "lenovo", "best buy")),
    ("Insurance", ("insurance", "policy premium", "lic ")),
    ("Loan repayment", ("loan", "emi", "repayment")),
]
_INFLOW_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Sales receipts", ("stripe", "razorpay", "paypal", "square", "shopify payout",
                        "payment received", "invoice", "neft cr", "imps cr", "upi cr",
                        "customer")),
    ("Refunds", ("refund", "reversal", "chargeback reversal")),
    ("Interest income", ("interest credit", "interest earned", "int.pd")),
    ("Financing", ("loan disbursement", "investment", "capital", "equity", "safe ")),
]


class CategoryRow(ToolOutput):
    category: str
    money_in: float
    money_out: float
    count: int
    share_of_spend_pct: float


class RecurringCharge(ToolOutput):
    merchant: str
    cadence: Literal["weekly", "monthly", "quarterly", "annual"]
    typical_amount: float
    occurrences: int
    annualised_cost: float
    last_date: str
    next_expected: str
    category: str


class FlaggedTransaction(ToolOutput):
    date: str
    description: str
    amount: float
    reason: str


class MonthRow(ToolOutput):
    month: str
    money_in: float
    money_out: float
    net: float


class TransactionsOutput(ToolOutput):
    transactions: int
    total_in: float
    total_out: float
    net: float
    uncategorised: int
    categories: list[CategoryRow]
    recurring: list[RecurringCharge]
    possible_duplicates: list[FlaggedTransaction]
    unusual: list[FlaggedTransaction]
    months: list[MonthRow]
    top_merchants: list[CategoryRow]
    insights: list[str]


class TransactionAnalyzerTool(Tool[TransactionsInput, TransactionsOutput]):
    name = "transaction_analyzer"
    description = ("Analyse bank or card transactions offline: categorise each line (your "
                   "keyword rules first, then built-in ones), find recurring subscriptions "
                   "with their annual cost and next charge date, flag possible duplicate "
                   "payments and unusual amounts, and summarise spend by category, merchant "
                   "and month.")
    input_model = TransactionsInput
    output_model = TransactionsOutput
    category = "accounting"

    async def run(self, args: TransactionsInput, ctx: ToolContext) -> TransactionsOutput:
        return analyze_transactions(args)


_NOISE = re.compile(r"[^a-z& ]+")
_STOP = {"pos", "purchase", "card", "debit", "credit", "payment", "to", "from", "ach", "upi",
         "neft", "imps", "rtgs", "txn", "ref", "inr", "usd", "eur", "gbp", "www", "com", "the",
         "online", "recurring", "dr", "cr", "visa", "mastercard", "ltd", "inc", "llc", "pvt"}


def merchant_key(description: str) -> str:
    words = [w for w in _NOISE.sub(" ", description.lower()).split() if w not in _STOP
             and len(w) > 1]
    return " ".join(words[:3]) or description.lower()[:30]


def categorise(desc: str, amount: float, rules: list[CategoryRule]) -> str:
    low = f" {desc.lower()} "
    for r in rules:
        if r.keyword.lower() in low:
            return r.category
    for cat, words in (_INFLOW_RULES if amount > 0 else _BUILTIN_RULES):
        if any(w in low for w in words):
            return cat
    return "Uncategorised"


_CADENCES: list[tuple[Literal["weekly", "monthly", "quarterly", "annual"], float, float, int]] = [
    ("weekly", 7, 1.5, 52), ("monthly", 30.4, 4, 12), ("quarterly", 91.3, 10, 4),
    ("annual", 365, 20, 1)]


def analyze_transactions(a: TransactionsInput) -> TransactionsOutput:
    txs = sorted(a.transactions, key=lambda t: t.date)
    cats = [t.category or categorise(t.description, t.amount, a.rules) for t in txs]
    keys = [merchant_key(t.description) for t in txs]
    total_in = sum(t.amount for t in txs if t.amount > 0)
    total_out = -sum(t.amount for t in txs if t.amount < 0)

    by_cat: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    by_merch: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    months: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for t, c, k in zip(txs, cats, keys, strict=True):
        for bucket in (by_cat[c], by_merch[k]):
            bucket[0 if t.amount > 0 else 1] += abs(t.amount)
            bucket[2] += 1
        months[t.date.strftime("%Y-%m")][0 if t.amount > 0 else 1] += abs(t.amount)

    def rows(d: dict[str, list[float]]) -> list[CategoryRow]:
        return sorted((CategoryRow(category=k, money_in=_r(v[0]), money_out=_r(v[1]),
                                   count=int(v[2]),
                                   share_of_spend_pct=_r(v[1] / total_out * 100, 1)
                                   if total_out else 0.0) for k, v in d.items()),
                      key=lambda r: (-r.money_out, -r.money_in, r.category))

    # Recurring: same merchant, outflows, regular gaps, stable amount.
    groups: dict[str, list[int]] = defaultdict(list)
    for i, t in enumerate(txs):
        if t.amount < 0:
            groups[keys[i]].append(i)
    recurring: list[RecurringCharge] = []
    for k, idx in groups.items():
        if len(idx) < 2:
            continue
        dates = [txs[i].date for i in idx]
        amts = [-txs[i].amount for i in idx]
        gaps = [(b - a_).days for a_, b in itertools.pairwise(dates)]
        if not gaps or min(gaps) == 0:
            continue
        med_gap = statistics.median(gaps)
        med_amt = statistics.median(amts)
        stable = all(abs(x - med_amt) <= max(1.0, 0.2 * med_amt) for x in amts)
        for name, period, tol, per_year in _CADENCES:
            if abs(med_gap - period) <= tol and all(abs(g - period) <= tol * 2 for g in gaps):
                if not stable or (len(idx) < 3 and name in ("weekly", "monthly")):
                    break
                recurring.append(RecurringCharge(
                    merchant=k, cadence=name, typical_amount=_r(med_amt),
                    occurrences=len(idx), annualised_cost=_r(med_amt * per_year),
                    last_date=dates[-1].isoformat(),
                    next_expected=(dates[-1] + timedelta(days=round(period))).isoformat(),
                    category=cats[idx[-1]]))
                break
    recurring.sort(key=lambda r: -r.annualised_cost)

    dups: list[FlaggedTransaction] = []
    seen: dict[tuple[str, float], date] = {}
    for t, k in zip(txs, keys, strict=True):
        if t.amount >= 0:
            continue
        sig = (k, round(t.amount, 2))
        prev = seen.get(sig)
        if prev is not None and (t.date - prev).days <= 3:
            dups.append(FlaggedTransaction(date=t.date.isoformat(), description=t.description,
                                           amount=t.amount, reason=f"Same payee and amount "
                                           f"as a payment on {prev.isoformat()}."))
        seen[sig] = t.date

    unusual: list[FlaggedTransaction] = []
    by_cat_amts: dict[str, list[float]] = defaultdict(list)
    for t, c in zip(txs, cats, strict=True):
        if t.amount < 0:
            by_cat_amts[c].append(-t.amount)
    for t, c in zip(txs, cats, strict=True):
        vals = by_cat_amts.get(c, [])
        if t.amount >= 0 or len(vals) < 5:
            continue
        med = statistics.median(vals)
        mad = statistics.median(abs(v - med) for v in vals) or med * 0.1 or 1.0
        z = 0.6745 * (-t.amount - med) / mad
        if z > 3.5 and -t.amount > 2 * med:
            unusual.append(FlaggedTransaction(date=t.date.isoformat(),
                                              description=t.description, amount=t.amount,
                                              reason=f"{-t.amount / med:.1f}x the typical "
                                              f"{c} payment ({med:,.0f})."))
    unusual.sort(key=lambda f: f.amount)

    month_rows = [MonthRow(month=m, money_in=_r(v[0]), money_out=_r(v[1]),
                           net=_r(v[0] - v[1])) for m, v in sorted(months.items())]
    unc = sum(1 for c in cats if c == "Uncategorised")
    cat_rows = rows(by_cat)
    ins: list[str] = []
    spend = [r for r in cat_rows if r.money_out > 0]
    if spend:
        ins.append("Biggest spend: " + ", ".join(
            f"{r.category} {r.share_of_spend_pct:.0f}%" for r in spend[:3]) + ".")
    if recurring:
        yearly = sum(r.annualised_cost for r in recurring)
        ins.append(f"{len(recurring)} recurring charge(s) cost about {yearly:,.0f} a year. "
                   "Review each for unused seats or a cheaper annual plan.")
    if dups:
        ins.append(f"{len(dups)} possible duplicate payment(s): confirm with the payee and "
                   "request refunds where they are real.")
    if unc:
        ins.append(f"{unc} line(s) are uncategorised; add keyword rules to classify them.")
    if len(month_rows) >= 2:
        burn = [-m.net for m in month_rows if m.net < 0]
        if burn:
            ins.append(f"Average monthly net burn in loss months: "
                       f"{sum(burn) / len(burn):,.0f}.")
    return TransactionsOutput(transactions=len(txs), total_in=_r(total_in),
                              total_out=_r(total_out), net=_r(total_in - total_out),
                              uncategorised=unc, categories=cat_rows, recurring=recurring[:50],
                              possible_duplicates=dups[:50], unusual=unusual[:50],
                              months=month_rows, top_merchants=rows(by_merch)[:10],
                              insights=ins)


# ====================================================================== price-volume-mix
class PvmProduct(ToolInput):
    name: str = Field(min_length=1, max_length=120, description="Product, SKU or plan.")
    prior_units: float = Field(ge=0, le=1e12, description="Units sold in the prior period.")
    prior_price: float = Field(ge=0, le=1e12, description="Average price per unit in the prior "
                                                          "period (0 if not sold).")
    current_units: float = Field(ge=0, le=1e12, description="Units sold in the current "
                                                            "period.")
    current_price: float = Field(ge=0, le=1e12, description="Average price per unit in the "
                                                            "current period (0 if not sold).")


class PvmInput(ToolInput):
    products: list[PvmProduct] = Field(min_length=1, max_length=500,
                                       description="Units and prices for both periods.")


class PvmRow(ToolOutput):
    name: str
    prior_revenue: float
    current_revenue: float
    change: float
    volume: float
    mix: float
    price: float
    new_or_lost: float
    status: Literal["continuing", "new", "discontinued"]


class PvmStep(ToolOutput):
    label: str
    value: float


class PvmOutput(ToolOutput):
    prior_revenue: float
    current_revenue: float
    change: float
    change_pct: float | None
    volume_effect: float
    mix_effect: float
    price_effect: float
    new_products_effect: float
    discontinued_effect: float
    bridge: list[PvmStep]
    products: list[PvmRow]
    insights: list[str]


class PriceVolumeMixTool(Tool[PvmInput, PvmOutput]):
    name = "price_volume_mix"
    description = ("Explain a revenue change between two periods with a price-volume-mix "
                   "bridge: how much came from selling more or fewer units, from shifting "
                   "towards dearer or cheaper products, from price changes, and from new or "
                   "discontinued products. Totals reconcile exactly.")
    input_model = PvmInput
    output_model = PvmOutput
    category = "accounting"

    async def run(self, args: PvmInput, ctx: ToolContext) -> PvmOutput:
        return price_volume_mix(args)


def price_volume_mix(a: PvmInput) -> PvmOutput:
    cont = [p for p in a.products if p.prior_units > 0 and p.current_units > 0]
    pu = sum(p.prior_units for p in cont)
    cu = sum(p.current_units for p in cont)
    prior_rev = sum(p.prior_units * p.prior_price for p in a.products)
    cur_rev = sum(p.current_units * p.current_price for p in a.products)
    if prior_rev == 0 and cur_rev == 0:
        raise ToolError("Both periods have zero revenue.", code="invalid_arguments")
    rows: list[PvmRow] = []
    vol_t = mix_t = price_t = new_t = lost_t = 0.0
    for p in a.products:
        pr, cr = p.prior_units * p.prior_price, p.current_units * p.current_price
        vol = mix = price = nl = 0.0
        if p in cont:
            share = p.prior_units / pu
            vol = (cu - pu) * share * p.prior_price
            mix = cu * (p.current_units / cu - share) * p.prior_price
            price = (p.current_price - p.prior_price) * p.current_units
            status: Literal["continuing", "new", "discontinued"] = "continuing"
        elif p.current_units > 0:
            nl, status = cr, "new"
            new_t += cr
        else:
            nl, status = -pr, "discontinued"
            lost_t -= pr
        vol_t, mix_t, price_t = vol_t + vol, mix_t + mix, price_t + price
        rows.append(PvmRow(name=p.name, prior_revenue=_r(pr), current_revenue=_r(cr),
                           change=_r(cr - pr), volume=_r(vol), mix=_r(mix), price=_r(price),
                           new_or_lost=_r(nl), status=status))
    rows.sort(key=lambda r: -abs(r.change))
    change = cur_rev - prior_rev
    bridge = [PvmStep(label="Prior revenue", value=_r(prior_rev)),
              PvmStep(label="Volume", value=_r(vol_t)), PvmStep(label="Mix", value=_r(mix_t)),
              PvmStep(label="Price", value=_r(price_t)),
              PvmStep(label="New products", value=_r(new_t)),
              PvmStep(label="Discontinued", value=_r(lost_t)),
              PvmStep(label="Current revenue", value=_r(cur_rev))]
    effects = {"volume": vol_t, "mix": mix_t, "price": price_t, "new products": new_t,
               "discontinued products": lost_t}
    main = max(effects.items(), key=lambda kv: abs(kv[1]))
    ins = [f"Revenue moved {change:+,.0f}"
           + (f" ({change / prior_rev * 100:+.1f}%)" if prior_rev else "")
           + f"; the largest driver was {main[0]} ({main[1]:+,.0f})."]
    if vol_t > 0 > price_t:
        ins.append("You sold more units but at lower prices: check discounting is buying "
                   "growth rather than giving margin away.")
    if price_t > 0 > vol_t:
        ins.append("Prices rose while volume fell: test whether the price increase is "
                   "costing customers.")
    if abs(mix_t) >= 0.25 * abs(change) and change:
        ins.append(f"Mix is significant ({mix_t:+,.0f}): customers are shifting towards "
                   + ("higher" if mix_t > 0 else "lower") + "-priced products.")
    return PvmOutput(prior_revenue=_r(prior_rev), current_revenue=_r(cur_rev),
                     change=_r(change),
                     change_pct=_r(change / prior_rev * 100, 1) if prior_rev else None,
                     volume_effect=_r(vol_t), mix_effect=_r(mix_t), price_effect=_r(price_t),
                     new_products_effect=_r(new_t), discontinued_effect=_r(lost_t),
                     bridge=bridge, products=rows, insights=ins)

