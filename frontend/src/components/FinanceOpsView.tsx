import { useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { csvToToolRecords } from "../lib/records";
import { Card, Stat, axisProps, compact, fmt, money, tooltipProps } from "./toolkit";
import { ErrorLine, useTool } from "./securityKit";
import { Bars, Insights, MiniField, Pill, TextForm, pct } from "./bizKit";
import { Table, isoDay, signTone, signed, statusTone } from "./opsKit";

// ------------------------------------------------------------------ financial statements
interface StatementsResult {
  income_statement: { label: string; amount: number; pct_of_revenue: number | null }[];
  balance_sheet: { section: string; label: string; amount: number }[];
  revenue: number;
  gross_profit: number;
  ebitda: number;
  net_income: number;
  gross_margin_pct: number | null;
  net_margin_pct: number | null;
  balances: boolean | null;
  balance_check: number | null;
  ratios: { name: string; value: number; unit: "x" | "%" | "days"; status: string; benchmark: string }[];
  insights: string[];
}

const SAMPLE_ACCOUNTS = `name,type,amount
Product sales,revenue,1250000
Services,revenue,180000
Materials & hosting,cogs,520000
Salaries,opex,410000
Rent,opex,96000
Marketing,opex,120000
Depreciation,depreciation,40000
Loan interest,interest,18000
Income tax,tax,52000
Bank,cash,310000
Trade debtors,receivables,240000
Stock,inventory,90000
Equipment (net),fixed_asset,260000
Trade creditors,payables,110000
Accrued expenses,other_current_liability,45000
Term loan,long_term_debt,200000
Share capital & reserves,equity,371000`;

const L_HIGHLIGHT = new Set(["Gross profit", "EBITDA", "Net income", "Total assets", "Total liabilities"]);

function StatementsCard() {
  const [csv, setCsv] = useState(SAMPLE_ACCOUNTS);
  const [months, setMonths] = useState("12");
  const { data, error, loading, run } = useTool<StatementsResult>("financial_statements");
  return (
    <Card title="Financial statements" subtitle="P&L and balance sheet from account balances, with a balance check and health-rated ratios.">
      <TextForm
        id="fs-csv"
        label="Accounts (CSV): name, type (revenue, cogs, opex, depreciation, interest, tax, cash, receivables, inventory, fixed_asset, payables, long_term_debt, equity…), amount"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Build statements"
        onSubmit={() => void run({ accounts: csvToToolRecords(csv, { text: ["name", "type"] }), period_months: Number(months) })}
      >
        <MiniField id="fs-months" label="Months covered" value={months} onChange={setMonths} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Revenue" value={money.format(data.revenue)} />
            <Stat label="Gross margin" value={pct(data.gross_margin_pct, 1)} />
            <Stat label="EBITDA" value={money.format(data.ebitda)} />
            <Stat label="Net income" value={money.format(data.net_income)} tone={data.net_income >= 0 ? "good" : "bad"} />
          </div>
          {data.balances != null && (
            <p className="small">
              <Pill tone={data.balances ? "good" : "bad"}>{data.balances ? "Balance sheet balances" : `Out by ${money.format(data.balance_check ?? 0)}`}</Pill>
            </p>
          )}
          <Table
            label="Income statement"
            head={["Income statement", "Amount", "% of revenue"]}
            rows={data.income_statement.map((l) => [
              L_HIGHLIGHT.has(l.label) ? <strong>{l.label}</strong> : l.label,
              money.format(l.amount),
              pct(l.pct_of_revenue, 1),
            ])}
          />
          {data.ratios.length > 0 && (
            <Table
              label="Ratios"
              head={["Ratio", "Value", "Status", "Benchmark"]}
              rows={data.ratios.map((r) => [
                r.name,
                r.unit === "%" ? pct(r.value, 1) : r.unit === "days" ? `${fmt(r.value)} d` : `${fmt(r.value, 2)}×`,
                <Pill tone={statusTone(r.status)}>{r.status}</Pill>,
                <span className="small muted">{r.benchmark}</span>,
              ])}
            />
          )}
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ 13-week cash flow
interface CashResult {
  weeks: { week: number; week_start: string; inflows: number; outflows: number; net: number; closing_cash: number; closing_cash_certain_only: number; below_buffer: boolean }[];
  ending_cash: number;
  lowest_cash: number;
  lowest_week: number;
  first_shortfall_week: number | null;
  funding_needed: number;
  at_risk_inflows: number;
  insights: string[];
}

const sampleCash = () => `name,kind,amount,date,frequency,probability_pct
Customer receipts,inflow,42000,${isoDay(3)},weekly,100
Payroll,outflow,95000,${isoDay(10)},monthly,100
Rent,outflow,18000,${isoDay(1)},monthly,100
Cloud & software,outflow,9000,${isoDay(6)},monthly,100
Overdue invoice (Acme),inflow,60000,${isoDay(21)},once,60
GST / VAT payment,outflow,34000,${isoDay(28)},quarterly,100
Supplier batch,outflow,70000,${isoDay(35)},once,100`;

function CashFlowCard() {
  const [csv, setCsv] = useState(sampleCash);
  const [opening, setOpening] = useState("150000");
  const [buffer, setBuffer] = useState("50000");
  const [start, setStart] = useState(isoDay(0));
  const { data, error, loading, run } = useTool<CashResult>("cash_flow_13_week");
  return (
    <Card title="13-week cash flow" subtitle="Weekly cash from dated, recurring receipts and payments. Uncertain receipts are probability-weighted.">
      <TextForm
        id="cf-csv"
        label="Items (CSV): name, kind (inflow/outflow), amount, date, frequency (once, weekly, biweekly, monthly, quarterly), probability_pct"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Project 13 weeks"
        onSubmit={() =>
          void run({
            opening_cash: Number(opening),
            start_date: start,
            min_cash_buffer: Number(buffer),
            items: csvToToolRecords(csv, { text: ["name", "kind", "date", "frequency"] }),
          })
        }
      >
        <MiniField id="cf-open" label="Opening cash" value={opening} onChange={setOpening} />
        <MiniField id="cf-start" label="Week 1 starts" value={start} onChange={setStart} />
        <MiniField id="cf-buffer" label="Minimum buffer" value={buffer} onChange={setBuffer} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Ending cash" value={money.format(data.ending_cash)} />
            <Stat label={`Low point (week ${data.lowest_week})`} value={money.format(data.lowest_cash)} tone={data.first_shortfall_week ? "bad" : "good"} />
            <Stat label="Funding needed" value={money.format(data.funding_needed)} />
            <Stat label="Uncertain receipts" value={money.format(data.at_risk_inflows)} />
          </div>
          <figure className="chart" aria-label="Closing cash by week">
            <figcaption className="small muted">Closing cash by week</figcaption>
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={data.weeks} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="week" {...axisProps} />
                <YAxis tickFormatter={(v) => compact.format(v)} width={52} {...axisProps} axisLine={false} />
                <Tooltip {...tooltipProps} labelFormatter={(w) => `Week ${w}`} />
                <Legend verticalAlign="top" align="right" iconType="plainline" wrapperStyle={{ fontSize: 12, color: "var(--text-muted)" }} />
                <ReferenceLine y={Number(buffer) || 0} stroke="var(--bad)" strokeDasharray="4 4" />
                <Line type="monotone" dataKey="closing_cash" name="Expected" stroke="var(--series-1)" strokeWidth={2} dot={false} activeDot={{ r: 5 }} />
                <Line type="monotone" dataKey="closing_cash_certain_only" name="Certain receipts only" stroke="var(--series-2)" strokeWidth={2} strokeDasharray="5 3" dot={false} />
              </LineChart>
            </ResponsiveContainer>
          </figure>
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ AR collections
interface ArResult {
  total_outstanding: number;
  overdue: number;
  overdue_pct: number;
  expected_credit_loss: number;
  dso_days: number | null;
  buckets: { label: string; amount: number; invoices: number; share_pct: number }[];
  customers: { priority: number; customer: string; outstanding: number; overdue: number; oldest_days_overdue: number; stage: string; next_action: string }[];
  insights: string[];
}

const sampleAr = () => `customer,invoice_id,amount_due,due_date
Northwind,INV-1042,18500,${isoDay(12)}
Northwind,INV-0998,9200,${isoDay(-18)}
Globex,INV-0951,42000,${isoDay(-104)}
Initech,INV-1010,6400,${isoDay(-41)}
Umbrella,INV-1021,12800,${isoDay(-7)}
Hooli,INV-0930,3100,${isoDay(-200)}
Stark & Co,INV-1037,27000,${isoDay(5)}`;

const BUCKET_TONE = ["good", "neutral", "warn", "warn", "bad", "bad"] as const;

function ArCard() {
  const [csv, setCsv] = useState(sampleAr);
  const [revenue, setRevenue] = useState("1200000");
  const { data, error, loading, run } = useTool<ArResult>("ar_collections");
  return (
    <Card title="Receivables & collections" subtitle="Ageing buckets, expected credit loss, DSO and a prioritised chase list with the next dunning step.">
      <TextForm
        id="ar-csv"
        label="Open invoices (CSV): customer, invoice_id, amount_due, due_date"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Age receivables"
        onSubmit={() => {
          const args: Record<string, unknown> = { invoices: csvToToolRecords(csv, { text: ["customer", "invoice_id", "due_date"] }) };
          if (revenue.trim()) args.annual_revenue = Number(revenue);
          void run(args);
        }}
      >
        <MiniField id="ar-rev" label="Annual credit sales (for DSO)" value={revenue} onChange={setRevenue} placeholder="optional" />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Outstanding" value={money.format(data.total_outstanding)} />
            <Stat label="Overdue" value={`${money.format(data.overdue)} (${pct(data.overdue_pct)})`} tone={data.overdue_pct > 40 ? "bad" : data.overdue_pct > 20 ? "warn" : "good"} />
            <Stat label="Expected credit loss" value={money.format(data.expected_credit_loss)} />
            {data.dso_days != null && <Stat label="DSO" value={`${fmt(data.dso_days)} days`} />}
          </div>
          <Bars
            label="Receivables by age"
            items={data.buckets.map((b, i) => ({ key: b.label, label: b.label, value: b.amount, display: `${money.format(b.amount)} · ${b.invoices}`, tone: BUCKET_TONE[i] }))}
          />
          <Table
            label="Collections priority"
            head={["#", "Customer", "Overdue", "Oldest", "Stage", "Next action"]}
            rows={data.customers.map((c) => [
              c.priority,
              c.customer,
              money.format(c.overdue),
              c.oldest_days_overdue ? `${c.oldest_days_overdue} d` : "—",
              <Pill tone={c.oldest_days_overdue > 60 ? "bad" : c.oldest_days_overdue > 0 ? "warn" : "good"}>{c.stage}</Pill>,
              <span className="small">{c.next_action}</span>,
            ])}
          />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ budget variance
interface VarianceResult {
  rows: { name: string; kind: string; budget: number; actual: number; variance: number; variance_pct: number | null; favourable: boolean; material: boolean; profit_impact: number; full_year_landing: number | null; full_year_gap: number | null }[];
  profit_budget: number;
  profit_actual: number;
  profit_variance: number;
  insights: string[];
}

const SAMPLE_BUDGET = `name,kind,budget,actual,full_year_budget
Subscription revenue,revenue,600000,640000,1250000
Services revenue,revenue,120000,84000,250000
Salaries,expense,330000,342000,680000
Marketing,expense,90000,121000,180000
Cloud hosting,expense,48000,44500,96000
Travel,expense,20000,9000,40000
Office,expense,36000,36000,72000`;

function VarianceCard() {
  const [csv, setCsv] = useState(SAMPLE_BUDGET);
  const [months, setMonths] = useState("6");
  const [mat, setMat] = useState("10");
  const { data, error, loading, run } = useTool<VarianceResult>("budget_variance");
  return (
    <Card title="Budget vs actual" subtitle="Sign-aware variances, materiality flags, the drivers of the profit gap and a run-rate full-year landing.">
      <TextForm
        id="bv-csv"
        label="Lines (CSV): name, kind (revenue/expense), budget, actual, full_year_budget (optional)"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Analyse variance"
        onSubmit={() => {
          const args: Record<string, unknown> = { lines: csvToToolRecords(csv, { text: ["name", "kind"] }), materiality_pct: Number(mat) };
          if (months.trim()) args.months_elapsed = Number(months);
          void run(args);
        }}
      >
        <MiniField id="bv-months" label="Months elapsed" value={months} onChange={setMonths} placeholder="optional" />
        <MiniField id="bv-mat" label="Material at (%)" value={mat} onChange={setMat} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="verdict-row">
            <div className={`big-number ${data.profit_variance >= 0 ? "good" : "bad"}`}>
              <span>{signed(data.profit_variance)}</span>
              <small>
                profit vs budget ({money.format(data.profit_actual)} actual, {money.format(data.profit_budget)} planned)
              </small>
            </div>
          </div>
          <Bars
            label="Effect of each line on profit"
            items={data.rows.map((r) => ({
              key: r.name,
              label: (
                <>
                  {r.name} {r.material && <Pill tone={r.favourable ? "good" : "bad"}>material</Pill>}
                </>
              ),
              value: r.profit_impact,
              display: `${signed(r.profit_impact)}${r.variance_pct != null ? ` (${signed(r.variance_pct, 0)}%)` : ""}`,
              tone: signTone(r.profit_impact),
            }))}
          />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ transactions
interface TxResult {
  transactions: number;
  total_in: number;
  total_out: number;
  net: number;
  uncategorised: number;
  categories: { category: string; money_in: number; money_out: number; count: number; share_of_spend_pct: number }[];
  recurring: { merchant: string; cadence: string; typical_amount: number; annualised_cost: number; next_expected: string }[];
  possible_duplicates: { date: string; description: string; amount: number; reason: string }[];
  unusual: { date: string; description: string; amount: number; reason: string }[];
  insights: string[];
}

const sampleTx = () =>
  [
    "date,description,amount",
    ...[-62, -31, 0].flatMap((o) => [`${isoDay(o)},SLACK TECHNOLOGIES,-87.50`, `${isoDay(o + 1)},GOOGLE WORKSPACE,-144`, `${isoDay(o + 2)},STRIPE PAYOUT,${18000 + o * 20}`]),
    `${isoDay(-58)},UBER TRIP,-23.40`,
    `${isoDay(-50)},UBER TRIP,-18.90`,
    `${isoDay(-44)},UBER TRIP,-26.10`,
    `${isoDay(-30)},UBER TRIP,-21.00`,
    `${isoDay(-20)},UBER TRIP,-19.75`,
    `${isoDay(-12)},UBER TRIP,-312.00`,
    `${isoDay(-40)},AMAZON MKTPLACE,-129.99`,
    `${isoDay(-39)},AMAZON MKTPLACE,-129.99`,
    `${isoDay(-25)},PAYROLL RUN,-42000`,
    `${isoDay(-15)},GOOGLE ADS,-2400`,
    `${isoDay(-5)},OFFICE RENT,-6000`,
    `${isoDay(-3)},MISC TRANSFER 8812,-350`,
  ].join("\n");

function TransactionsCard() {
  const [csv, setCsv] = useState(sampleTx);
  const { data, error, loading, run } = useTool<TxResult>("transaction_analyzer");
  return (
    <Card title="Bank statement analyzer" subtitle="Categorise bank or card lines offline, find subscriptions, duplicate payments and unusual amounts.">
      <TextForm
        id="tx-csv"
        label="Transactions (CSV): date, description, amount (negative = money out)"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Analyse transactions"
        onSubmit={() => void run({ transactions: csvToToolRecords(csv, { text: ["date", "description", "category"] }) })}
      />
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Money in" value={money.format(data.total_in)} />
            <Stat label="Money out" value={money.format(data.total_out)} />
            <Stat label="Net" value={money.format(data.net)} tone={data.net >= 0 ? "good" : "warn"} />
            <Stat label="Uncategorised" value={fmt(data.uncategorised)} />
          </div>
          <Bars
            label="Spend by category"
            items={data.categories
              .filter((c) => c.money_out > 0)
              .slice(0, 8)
              .map((c) => ({ key: c.category, label: c.category, value: c.money_out, display: `${money.format(c.money_out)} · ${pct(c.share_of_spend_pct)}` }))}
          />
          {data.recurring.length > 0 && (
            <Table
              label="Recurring charges"
              head={["Recurring", "Cadence", "Amount", "Per year", "Next"]}
              rows={data.recurring.map((r) => [r.merchant, r.cadence, money.format(r.typical_amount), money.format(r.annualised_cost), r.next_expected])}
            />
          )}
          {(data.possible_duplicates.length > 0 || data.unusual.length > 0) && (
            <ul className="theme-list">
              {data.possible_duplicates.map((d) => (
                <li key={`d${d.date}${d.description}`} className="small">
                  <Pill tone="warn">Duplicate?</Pill> {d.date} {d.description} {money.format(d.amount)}: {d.reason}
                </li>
              ))}
              {data.unusual.map((d) => (
                <li key={`u${d.date}${d.description}`} className="small">
                  <Pill tone="bad">Unusual</Pill> {d.date} {d.description} {money.format(d.amount)}: {d.reason}
                </li>
              ))}
            </ul>
          )}
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ price-volume-mix
interface PvmResult {
  prior_revenue: number;
  current_revenue: number;
  change: number;
  change_pct: number | null;
  bridge: { label: string; value: number }[];
  products: { name: string; change: number; volume: number; mix: number; price: number; new_or_lost: number; status: string }[];
  insights: string[];
}

const SAMPLE_PVM = `name,prior_units,prior_price,current_units,current_price
Starter plan,1200,29,1450,29
Pro plan,640,79,610,89
Enterprise,45,1200,52,1150
Add-on: SSO,0,0,38,150
Legacy plan,90,19,0,0`;

function PvmCard() {
  const [csv, setCsv] = useState(SAMPLE_PVM);
  const { data, error, loading, run } = useTool<PvmResult>("price_volume_mix");
  return (
    <Card title="Price-volume-mix bridge" subtitle="Why revenue moved: more units, a richer or poorer mix, price changes, new and discontinued products.">
      <TextForm
        id="pvm-csv"
        label="Products (CSV): name, prior_units, prior_price, current_units, current_price"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Build bridge"
        onSubmit={() => void run({ products: csvToToolRecords(csv, { text: ["name"] }) })}
      />
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="verdict-row">
            <div className={`big-number ${data.change >= 0 ? "good" : "bad"}`}>
              <span>{signed(data.change)}</span>
              <small>
                {money.format(data.prior_revenue)} → {money.format(data.current_revenue)}
                {data.change_pct != null && ` (${signed(data.change_pct, 1)}%)`}
              </small>
            </div>
          </div>
          <Bars
            label="Revenue bridge"
            items={data.bridge.slice(1, -1).map((s) => ({ key: s.label, label: s.label, value: s.value, display: signed(s.value), tone: signTone(s.value) }))}
          />
          <Table
            label="By product"
            head={["Product", "Change", "Volume", "Mix", "Price", "New / lost"]}
            rows={data.products.map((p) => [p.name, signed(p.change), signed(p.volume), signed(p.mix), signed(p.price), p.status === "continuing" ? "—" : signed(p.new_or_lost)])}
          />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

export function FinanceOpsView() {
  return (
    <section className="finance" aria-label="Finance operations">
      <header className="page-head">
        <h1>Finance ops</h1>
        <p className="muted">
          Close the books, plan cash week by week, chase receivables, review the budget, clean up bank statements and explain revenue
          changes. Every card runs on sample data; paste your own CSV, or ask Jarvis in chat.
        </p>
      </header>
      <div className="card-grid">
        <StatementsCard />
        <CashFlowCard />
        <ArCard />
        <VarianceCard />
        <TransactionsCard />
        <PvmCard />
      </div>
    </section>
  );
}
