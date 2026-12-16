import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Card, DataTable, Stat, axisProps, compact, fmt, money, tooltipProps, useToolForm } from "./toolkit";

// ------------------------------------------------------------------ runway
interface RunwayResult {
  net_burn_now: number;
  runway_months: number | null;
  breakeven_month: number | null;
  ending_cash: number;
  status: "profitable" | "default_alive" | "default_dead";
  projection: { month: number; revenue: number; expenses: number; cash: number }[];
}

function RunwayCard() {
  const { form, result } = useToolForm<RunwayResult>("cash_runway", [
    { name: "cash_balance", label: "Cash in bank", initial: 420000 },
    { name: "monthly_revenue", label: "Monthly revenue", initial: 38000 },
    { name: "monthly_expenses", label: "Monthly expenses", initial: 71000 },
    { name: "revenue_growth_pct", label: "Revenue growth", initial: 6, suffix: "%/mo" },
    { name: "expense_growth_pct", label: "Expense growth", initial: 1, suffix: "%/mo" },
    { name: "horizon_months", label: "Horizon", initial: 24, suffix: "months" },
  ]);
  const tone = result?.status === "default_dead" ? "bad" : result ? "good" : undefined;
  return (
    <Card title="Cash runway" subtitle="How long the money lasts at today's burn and growth.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat
              label="Runway"
              value={
                result.runway_months == null
                  ? `> ${result.projection.length} months`
                  : `${fmt(result.runway_months, 1)} months`
              }
              tone={tone}
            />
            <Stat label="Net burn now" value={money.format(result.net_burn_now)} />
            <Stat
              label="Breakeven"
              value={result.breakeven_month == null ? "Not in horizon" : `Month ${result.breakeven_month}`}
            />
          </div>
          <figure className="chart" aria-label="Projected cash balance by month">
            <figcaption className="small muted">Projected cash balance</figcaption>
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={result.projection} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="month" {...axisProps} />
                <YAxis tickFormatter={(v) => compact.format(v)} width={52} {...axisProps} axisLine={false} />
                <Tooltip {...tooltipProps} labelFormatter={(m) => `Month ${m}`} />
                <ReferenceLine y={0} stroke="var(--text-muted)" strokeDasharray="4 4" />
                <Line type="monotone" dataKey="cash" name="Cash" stroke="var(--series-1)" strokeWidth={2} dot={false} activeDot={{ r: 5 }} />
              </LineChart>
            </ResponsiveContainer>
          </figure>
          <DataTable
            columns={["Month", "Revenue", "Expenses", "Cash"]}
            rows={result.projection.map((p) => [p.month, p.revenue, p.expenses, p.cash])}
          />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ unit economics
interface EconResult {
  customer_lifetime_months: number;
  ltv: number;
  ltv_to_cac: number | null;
  cac_payback_months: number | null;
  assessment: "healthy" | "marginal" | "unprofitable" | "no_cac";
  notes: string[];
}

function EconomicsCard() {
  const { form, result } = useToolForm<EconResult>("customer_economics", [
    { name: "arpa_monthly", label: "Revenue per customer", initial: 120, suffix: "/mo" },
    { name: "gross_margin_pct", label: "Gross margin", initial: 78, suffix: "%" },
    { name: "monthly_churn_pct", label: "Monthly churn", initial: 2.5, suffix: "%" },
    { name: "cac", label: "Acquisition cost (CAC)", initial: 900 },
  ]);
  const tone =
    result?.assessment === "healthy" ? "good" : result?.assessment === "marginal" ? "warn" : result?.assessment === "unprofitable" ? "bad" : undefined;
  return (
    <Card title="Customer economics" subtitle="Lifetime value, LTV:CAC and payback.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="LTV : CAC" value={result.ltv_to_cac == null ? "—" : `${fmt(result.ltv_to_cac, 2)}×`} tone={tone} />
            <Stat label="Lifetime value" value={money.format(result.ltv)} />
            <Stat label="CAC payback" value={result.cac_payback_months == null ? "—" : `${fmt(result.cac_payback_months, 1)} mo`} />
            <Stat label="Customer lifetime" value={`${fmt(result.customer_lifetime_months, 1)} mo`} />
          </div>
          {result.notes.length > 0 && (
            <ul className="notes">
              {result.notes.map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ forecast
interface ForecastResult {
  series: { month: number; downside: number; base: number; upside: number }[];
  downside: { ending_mrr: number; ending_arr: number; total_revenue: number };
  base: { ending_mrr: number; ending_arr: number; total_revenue: number };
  upside: { ending_mrr: number; ending_arr: number; total_revenue: number };
}

function ForecastCard() {
  const { form, result } = useToolForm<ForecastResult>("revenue_forecast", [
    { name: "current_mrr", label: "Current MRR", initial: 38000 },
    { name: "monthly_growth_pct", label: "Growth", initial: 7, suffix: "%/mo" },
    { name: "monthly_churn_pct", label: "Churn", initial: 2, suffix: "%/mo" },
    { name: "scenario_spread_pct", label: "Scenario spread", initial: 2, suffix: "pts" },
    { name: "months", label: "Months", initial: 18 },
  ]);
  const last = result?.series[result.series.length - 1];
  return (
    <Card title="Revenue forecast" subtitle="Compound MRR with downside and upside scenarios.">
      {form}
      {result && last && (
        <div className="result">
          <div className="stats">
            <Stat label="Ending MRR (base)" value={money.format(result.base.ending_mrr)} />
            <Stat label="Ending ARR (base)" value={money.format(result.base.ending_arr)} />
            <Stat label="Total revenue (base)" value={money.format(result.base.total_revenue)} />
          </div>
          <figure className="chart" aria-label="MRR forecast by scenario">
            <figcaption className="small muted">Monthly recurring revenue by scenario</figcaption>
            <ResponsiveContainer width="100%" height={240}>
              <LineChart data={result.series} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="month" {...axisProps} />
                <YAxis tickFormatter={(v) => compact.format(v)} width={52} {...axisProps} axisLine={false} />
                <Tooltip {...tooltipProps} labelFormatter={(m) => `Month ${m}`} />
                <Legend verticalAlign="top" align="right" iconType="plainline" wrapperStyle={{ fontSize: 12, color: "var(--text-muted)" }} />
                <Line type="monotone" dataKey="upside" name="Upside" stroke="var(--series-3)" strokeWidth={2} dot={false} activeDot={{ r: 5 }} />
                <Line type="monotone" dataKey="base" name="Base" stroke="var(--series-1)" strokeWidth={2} dot={false} activeDot={{ r: 5 }} />
                <Line type="monotone" dataKey="downside" name="Downside" stroke="var(--series-2)" strokeWidth={2} dot={false} activeDot={{ r: 5 }} />
              </LineChart>
            </ResponsiveContainer>
          </figure>
          <DataTable
            columns={["Month", "Downside", "Base", "Upside"]}
            rows={result.series.map((p) => [p.month, p.downside, p.base, p.upside])}
          />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ break-even
interface BreakEvenResult {
  contribution_margin_per_unit: number;
  contribution_margin_ratio_pct: number;
  break_even_units: number | null;
  break_even_revenue: number | null;
  expected_profit: number | null;
  margin_of_safety_pct: number | null;
  notes: string[];
}

function BreakEvenCard() {
  const { form, result } = useToolForm<BreakEvenResult>("break_even_analysis", [
    { name: "fixed_costs", label: "Fixed costs / month", initial: 24000 },
    { name: "price_per_unit", label: "Price per unit", initial: 89 },
    { name: "variable_cost_per_unit", label: "Variable cost per unit", initial: 31 },
    { name: "expected_units", label: "Expected units / month", initial: 520 },
  ]);
  const tone = result?.expected_profit == null ? undefined : result.expected_profit >= 0 ? "good" : "bad";
  return (
    <Card title="Break-even" subtitle="How many sales cover your fixed costs.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Break-even units" value={result.break_even_units == null ? "Never" : fmt(Math.ceil(result.break_even_units))} />
            <Stat label="Break-even revenue" value={result.break_even_revenue == null ? "—" : money.format(result.break_even_revenue)} />
            <Stat label="Contribution margin" value={`${fmt(result.contribution_margin_ratio_pct, 1)}%`} />
            <Stat label="Profit at expected volume" value={result.expected_profit == null ? "—" : money.format(result.expected_profit)} tone={tone} />
          </div>
          {result.margin_of_safety_pct != null && (
            <p className="small muted">Margin of safety: {fmt(result.margin_of_safety_pct, 1)}% of expected sales.</p>
          )}
          {result.notes.length > 0 && (
            <ul className="notes">
              {result.notes.map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ loan
interface LoanResult {
  monthly_payment: number;
  total_interest: number;
  total_paid: number;
  months_to_payoff: number;
  interest_saved_by_extra: number;
  yearly: { year: number; principal_paid: number; interest_paid: number; ending_balance: number }[];
}

function LoanCard() {
  const { form, result } = useToolForm<LoanResult>("loan_amortization", [
    { name: "principal", label: "Loan amount", initial: 250000 },
    { name: "annual_rate_pct", label: "Interest rate", initial: 9.5, suffix: "%/yr" },
    { name: "term_months", label: "Term", initial: 84, suffix: "months" },
    { name: "extra_monthly_payment", label: "Extra payment", initial: 0, suffix: "/mo" },
  ]);
  return (
    <Card title="Loan amortization" subtitle="Payment, total interest and payoff schedule.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Monthly payment" value={money.format(result.monthly_payment)} />
            <Stat label="Total interest" value={money.format(result.total_interest)} />
            <Stat label="Paid off in" value={`${result.months_to_payoff} months`} />
            {result.interest_saved_by_extra > 0 && (
              <Stat label="Interest saved" value={money.format(result.interest_saved_by_extra)} tone="good" />
            )}
          </div>
          <figure className="chart" aria-label="Remaining balance by year">
            <figcaption className="small muted">Remaining balance at year end</figcaption>
            <ResponsiveContainer width="100%" height={200}>
              <LineChart data={result.yearly} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="year" {...axisProps} />
                <YAxis tickFormatter={(v) => compact.format(v)} width={52} {...axisProps} axisLine={false} />
                <Tooltip {...tooltipProps} labelFormatter={(y) => `Year ${y}`} />
                <Line type="monotone" dataKey="ending_balance" name="Balance" stroke="var(--series-1)" strokeWidth={2} dot={false} activeDot={{ r: 5 }} />
              </LineChart>
            </ResponsiveContainer>
          </figure>
          <DataTable
            columns={["Year", "Principal", "Interest", "Balance"]}
            rows={result.yearly.map((y) => [y.year, y.principal_paid, y.interest_paid, y.ending_balance])}
          />
        </div>
      )}
    </Card>
  );
}

export function FinanceView() {
  return (
    <section className="finance" aria-label="Finance">
      <header className="page-head">
        <h1>Finance</h1>
        <p className="muted">
          Deterministic calculators — the same tools Jarvis uses when you ask in chat. Nothing here
          is sent to the AI model.
        </p>
      </header>
      <div className="card-grid">
        <RunwayCard />
        <EconomicsCard />
        <ForecastCard />
        <BreakEvenCard />
        <LoanCard />
      </div>
    </section>
  );
}
