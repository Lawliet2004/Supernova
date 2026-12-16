import { useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { csvToRecords, parseNumbers } from "../lib/csv";
import { Card, Stat, axisProps, compact, fmt, money, tooltipProps, useToolForm } from "./toolkit";
import { ErrorLine, useTool } from "./securityKit";

// Deterministic sample data so every card works with one click.
const SAMPLE_REVENUE = Array.from({ length: 36 }, (_, i) =>
  Math.round(42000 + i * 900 + 6000 * Math.sin((2 * Math.PI * (i - 2)) / 12) + ((i * 7919) % 13) * 250),
).join(", ");
const SAMPLE_DAILY = Array.from({ length: 42 }, (_, i) => {
  const base = 1200 + 180 * Math.sin((2 * Math.PI * i) / 7) + ((i * 104729) % 11) * 12;
  return Math.round(i === 17 ? base * 2.4 : i === 31 ? base * 0.35 : base);
}).join(", ");

// ------------------------------------------------------------------ forecast
interface ForecastResult {
  method: string;
  parameters: Record<string, number>;
  forecast: { step: number; label: string | null; value: number; lower: number; upper: number }[];
  fitted: number[];
  backtest_mape_pct: number | null;
  trend_per_period: number;
  total_forecast: number;
  insights: string[];
}

function ForecastCard() {
  const [history, setHistory] = useState<number[]>([]);
  const { form, result } = useToolForm<ForecastResult>(
    "time_series_forecast",
    [
      { name: "values", label: "History, oldest first (e.g. monthly revenue)", initial: SAMPLE_REVENUE, kind: "numbers", wide: true },
      { name: "horizon", label: "Periods ahead", initial: 12 },
      { name: "season_length", label: "Season length", initial: 12, optional: true, hint: "12 = yearly for monthly data" },
      { name: "confidence_pct", label: "Interval", initial: 90, suffix: "%" },
    ],
    (args) => {
      setHistory(args.values as number[]);
      return args;
    },
  );
  const data = useMemo(() => {
    if (!result) return [];
    const n = result.fitted.length;
    const hist = history.length === n ? history : result.fitted;
    const rows: { t: number; actual?: number; fitted?: number; forecast?: number; band?: [number, number] }[] = hist.map((v, i) => ({
      t: i + 1,
      actual: v,
      fitted: result.fitted[i],
    }));
    rows[rows.length - 1].forecast = rows[rows.length - 1].actual;
    result.forecast.forEach((p) => rows.push({ t: n + p.step, forecast: p.value, band: [p.lower, p.upper] }));
    return rows;
  }, [result, history]);
  return (
    <Card title="Time-series forecast" subtitle="Holt-Winters exponential smoothing with prediction intervals and a backtest.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Model" value={result.method === "holt_winters" ? "Holt-Winters" : "Holt trend"} />
            <Stat
              label="Backtest error (MAPE)"
              value={result.backtest_mape_pct == null ? "n/a" : `${fmt(result.backtest_mape_pct, 1)}%`}
              tone={result.backtest_mape_pct == null ? undefined : result.backtest_mape_pct < 10 ? "good" : result.backtest_mape_pct < 20 ? "warn" : "bad"}
            />
            <Stat label="Forecast total" value={money.format(result.total_forecast)} />
            <Stat label="Trend / period" value={`${result.trend_per_period >= 0 ? "+" : ""}${fmt(result.trend_per_period, 0)}`} />
          </div>
          <figure className="chart" aria-label="History and forecast with prediction interval">
            <ResponsiveContainer width="100%" height={260}>
              <ComposedChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="t" {...axisProps} />
                <YAxis tickFormatter={(v) => compact.format(v)} width={52} {...axisProps} axisLine={false} />
                <Tooltip {...tooltipProps} formatter={(v: unknown) => (Array.isArray(v) ? v.map((x) => money.format(Number(x))).join(" – ") : money.format(Number(v)))} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Area dataKey="band" name="Interval" stroke="none" fill="var(--series-1)" fillOpacity={0.15} isAnimationActive />
                <Line dataKey="actual" name="Actual" stroke="var(--text-muted)" strokeWidth={1.5} dot={false} />
                <Line dataKey="forecast" name="Forecast" stroke="var(--series-1)" strokeWidth={2.5} dot={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </figure>
          <ul className="notes">
            {result.insights.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ anomalies
interface AnomalyResult {
  anomalies: { index: number; value: number; expected: number; deviation_pct: number | null; direction: "spike" | "drop"; score: number }[];
  anomaly_count: number;
  expected: number[];
  summary: string;
}

function AnomalyCard() {
  const [text, setText] = useState(SAMPLE_DAILY);
  const [sensitivity, setSensitivity] = useState("medium");
  const { data, error, loading, run } = useTool<AnomalyResult>("anomaly_detection");
  const values = useMemo(() => parseNumbers(text), [text]);
  const rows = useMemo(() => {
    if (!data || data.expected.length !== values.length) return [];
    const flagged = new Set(data.anomalies.map((a) => a.index));
    return values.map((v, i) => ({ t: i + 1, value: v, expected: data.expected[i], anomaly: flagged.has(i) ? v : undefined }));
  }, [data, values]);
  return (
    <Card title="Anomaly detection" subtitle="Spot unusual spikes and drops in spend, sales, traffic or logins.">
      <form
        className="stack-form"
        onSubmit={(e) => {
          e.preventDefault();
          void run({ values, sensitivity, window: 7 });
        }}
      >
        <label className="small" htmlFor="anom-values">
          Values in time order
        </label>
        <textarea id="anom-values" rows={3} value={text} onChange={(e) => setText(e.target.value)} />
        <div className="form-actions">
          <label className="small">
            Sensitivity{" "}
            <select value={sensitivity} onChange={(e) => setSensitivity(e.target.value)}>
              <option value="low">Low</option>
              <option value="medium">Medium</option>
              <option value="high">High</option>
            </select>
          </label>
          <button className="btn primary" disabled={loading || values.length < 8}>
            {loading ? "Scanning…" : "Find anomalies"}
          </button>
        </div>
      </form>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <p className="small">{data.summary}</p>
          <figure className="chart" aria-label="Values with expected range and anomalies">
            <ResponsiveContainer width="100%" height={220}>
              <ComposedChart data={rows} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="t" {...axisProps} />
                <YAxis tickFormatter={(v) => compact.format(v)} width={52} {...axisProps} axisLine={false} />
                <Tooltip {...tooltipProps} />
                <Line dataKey="expected" name="Expected" stroke="var(--text-muted)" strokeDasharray="4 4" dot={false} />
                <Line dataKey="value" name="Value" stroke="var(--series-1)" strokeWidth={2} dot={false} />
                <Scatter dataKey="anomaly" name="Anomaly" fill="var(--bad)" />
              </ComposedChart>
            </ResponsiveContainer>
          </figure>
          {data.anomalies.length > 0 && (
            <ul className="notes">
              {data.anomalies.slice(0, 6).map((a) => (
                <li key={a.index}>
                  Point {a.index + 1}: {a.direction} to {fmt(a.value, 2)} (expected about {fmt(a.expected, 2)}
                  {a.deviation_pct != null ? `, ${a.deviation_pct > 0 ? "+" : ""}${fmt(a.deviation_pct, 0)}%` : ""})
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ A/B test
interface AbResult {
  control_rate_pct: number;
  variant_rate_pct: number;
  relative_lift_pct: number | null;
  p_value: number;
  significant: boolean;
  confidence_interval_pp: [number, number];
  probability_variant_better_pct: number;
  sample_size_per_arm_needed: number | null;
  sample_ratio_mismatch: boolean;
  verdict: string;
}

function normalPdf(x: number, m: number, s: number) {
  return Math.exp(-0.5 * ((x - m) / s) ** 2) / (s * Math.sqrt(2 * Math.PI));
}

function AbCard() {
  const [inputs, setInputs] = useState<Record<string, number>>({});
  const { form, result } = useToolForm<AbResult>(
    "ab_test_analyzer",
    [
      { name: "control_visitors", label: "A visitors", initial: 12000 },
      { name: "control_conversions", label: "A conversions", initial: 540 },
      { name: "variant_visitors", label: "B visitors", initial: 11900 },
      { name: "variant_conversions", label: "B conversions", initial: 630 },
      { name: "confidence_pct", label: "Confidence", initial: 95, suffix: "%" },
    ],
    (args) => {
      setInputs(args as Record<string, number>);
      return args;
    },
  );
  const curves = useMemo(() => {
    if (!result || !inputs.control_visitors) return [];
    const pa = result.control_rate_pct / 100;
    const pb = result.variant_rate_pct / 100;
    const sa = Math.sqrt((pa * (1 - pa)) / inputs.control_visitors) || 1e-6;
    const sb = Math.sqrt((pb * (1 - pb)) / inputs.variant_visitors) || 1e-6;
    const lo = Math.min(pa - 4 * sa, pb - 4 * sb);
    const hi = Math.max(pa + 4 * sa, pb + 4 * sb);
    return Array.from({ length: 80 }, (_, i) => {
      const x = lo + ((hi - lo) * i) / 79;
      return { x: +(x * 100).toFixed(3), A: normalPdf(x, pa, sa), B: normalPdf(x, pb, sb) };
    });
  }, [result, inputs]);
  return (
    <Card title="A/B test analyzer" subtitle="Significance, lift, chance B beats A and the sample size you still need.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Lift" value={result.relative_lift_pct == null ? "—" : `${result.relative_lift_pct > 0 ? "+" : ""}${fmt(result.relative_lift_pct, 1)}%`} tone={result.significant ? "good" : "warn"} />
            <Stat label="p-value" value={fmt(result.p_value, 4)} />
            <Stat label="P(B beats A)" value={`${fmt(result.probability_variant_better_pct, 1)}%`} />
            <Stat label="Needed per arm" value={result.sample_size_per_arm_needed == null ? "—" : fmt(result.sample_size_per_arm_needed)} />
          </div>
          <figure className="chart" aria-label="Estimated conversion-rate distributions for A and B">
            <figcaption className="small muted">Where each conversion rate probably lies (%)</figcaption>
            <ResponsiveContainer width="100%" height={180}>
              <AreaChart data={curves} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <XAxis dataKey="x" type="number" domain={["dataMin", "dataMax"]} tickFormatter={(v) => `${fmt(v, 1)}%`} {...axisProps} />
                <YAxis hide />
                <Area dataKey="A" name="A" stroke="var(--text-muted)" fill="var(--text-muted)" fillOpacity={0.2} />
                <Area dataKey="B" name="B" stroke="var(--series-1)" fill="var(--series-1)" fillOpacity={0.25} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
              </AreaChart>
            </ResponsiveContainer>
          </figure>
          <p className="small">{result.verdict}</p>
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ Monte Carlo
interface McResult {
  probability_cash_out_pct: number;
  median_cash_out_month: number | null;
  ending_cash_p10: number;
  ending_cash_p50: number;
  ending_cash_p90: number;
  fan: { month: number; p10: number; p50: number; p90: number }[];
  summary: string;
}

function MonteCarloCard() {
  const { form, result } = useToolForm<McResult>(
    "monte_carlo_scenarios",
    [
      { name: "starting_cash", label: "Cash today", initial: 600000 },
      { name: "monthly_revenue", label: "Revenue / month", initial: 45000 },
      { name: "monthly_costs", label: "Costs / month", initial: 80000 },
      { name: "g_low", label: "Growth worst", initial: -1, suffix: "%" },
      { name: "g_likely", label: "Growth likely", initial: 4, suffix: "%" },
      { name: "g_high", label: "Growth best", initial: 8, suffix: "%" },
      { name: "revenue_volatility_pct", label: "Monthly noise", initial: 8, suffix: "%" },
      { name: "months", label: "Months", initial: 24 },
    ],
    ({ g_low, g_likely, g_high, ...rest }) => ({ ...rest, revenue_growth_pct: { low: g_low, likely: g_likely, high: g_high } }),
  );
  const fan = result?.fan.map((p) => ({ month: p.month, band: [p.p10, p.p90] as [number, number], p50: p.p50 })) ?? [];
  const risk = result?.probability_cash_out_pct ?? 0;
  return (
    <Card title="Monte Carlo cash simulator" subtitle="4,000 simulated futures with uncertain growth: how likely are you to run out?">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Chance of cash-out" value={`${fmt(risk, 1)}%`} tone={risk < 5 ? "good" : risk < 30 ? "warn" : "bad"} />
            <Stat label="Typical cash-out month" value={result.median_cash_out_month == null ? "—" : `Month ${result.median_cash_out_month}`} />
            <Stat label="Ending cash P50" value={money.format(result.ending_cash_p50)} />
            <Stat label="P10 / P90" value={`${compact.format(result.ending_cash_p10)} / ${compact.format(result.ending_cash_p90)}`} />
          </div>
          <figure className="chart" aria-label="Fan chart of simulated cash balance">
            <figcaption className="small muted">Cash balance: median and 10th–90th percentile band</figcaption>
            <ResponsiveContainer width="100%" height={240}>
              <ComposedChart data={fan} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="month" {...axisProps} />
                <YAxis tickFormatter={(v) => compact.format(v)} width={52} {...axisProps} axisLine={false} />
                <Tooltip {...tooltipProps} formatter={(v: unknown) => (Array.isArray(v) ? v.map((x) => money.format(Number(x))).join(" – ") : money.format(Number(v)))} />
                <ReferenceLine y={0} stroke="var(--bad)" strokeDasharray="4 4" />
                <Area dataKey="band" name="P10–P90" stroke="none" fill="var(--series-3)" fillOpacity={0.2} />
                <Line dataKey="p50" name="Median" stroke="var(--series-3)" strokeWidth={2.5} dot={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </figure>
          <p className="small">{result.summary}</p>
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ inventory
interface InventoryResult {
  economic_order_quantity: number;
  safety_stock: number;
  reorder_point: number;
  days_between_orders: number;
  annual_total_cost: number;
  reorder_now: boolean | null;
  notes: string[];
}

function InventoryCard() {
  const [inp, setInp] = useState<Record<string, number>>({});
  const { form, result } = useToolForm<InventoryResult>(
    "inventory_optimizer",
    [
      { name: "avg_daily_demand", label: "Units / day", initial: 40 },
      { name: "demand_std_daily", label: "Daily std dev", initial: 9 },
      { name: "lead_time_days", label: "Lead time (days)", initial: 12 },
      { name: "unit_cost", label: "Unit cost", initial: 18 },
      { name: "order_cost", label: "Cost per order", initial: 120 },
      { name: "service_level_pct", label: "Service level", initial: 97, suffix: "%" },
      { name: "current_stock", label: "On hand now", initial: 520, optional: true },
    ],
    (args) => {
      setInp(args as Record<string, number>);
      return args;
    },
  );
  // Deterministic sawtooth: stock falls by daily demand; an order lands lead-time days after hitting the reorder point.
  const saw = useMemo(() => {
    if (!result || !inp.avg_daily_demand) return [];
    const d = inp.avg_daily_demand;
    const L = Math.round(inp.lead_time_days);
    const Q = result.economic_order_quantity;
    let stock = result.safety_stock + Q;
    let arrival = -1;
    const out = [];
    const days = Math.min(400, Math.ceil(result.days_between_orders * 3.2) + L);
    for (let t = 0; t <= days; t++) {
      if (t === arrival) {
        stock += Q;
        arrival = -1;
      }
      out.push({ day: t, stock: Math.max(0, Math.round(stock)) });
      if (arrival < 0 && stock <= result.reorder_point) arrival = t + Math.max(L, 1);
      stock -= d;
    }
    return out;
  }, [result, inp]);
  return (
    <Card title="Inventory optimizer" subtitle="Order quantity, safety stock and reorder point for a target service level.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Order quantity (EOQ)" value={fmt(result.economic_order_quantity)} />
            <Stat label="Safety stock" value={fmt(result.safety_stock)} />
            <Stat label="Reorder at" value={fmt(result.reorder_point)} tone={result.reorder_now == null ? undefined : result.reorder_now ? "bad" : "good"} />
            <Stat label="Yearly cost" value={money.format(result.annual_total_cost)} />
          </div>
          <figure className="chart" aria-label="Projected stock level">
            <figcaption className="small muted">Projected stock level (units by day)</figcaption>
            <ResponsiveContainer width="100%" height={200}>
              <AreaChart data={saw} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="day" {...axisProps} />
                <YAxis width={44} {...axisProps} axisLine={false} />
                <Tooltip {...tooltipProps} formatter={(v: unknown) => fmt(Number(v))} />
                <ReferenceLine y={result.reorder_point} stroke="var(--warn)" strokeDasharray="4 4" label={{ value: "reorder", fill: "var(--text-muted)", fontSize: 11, position: "insideTopRight" }} />
                <ReferenceLine y={result.safety_stock} stroke="var(--bad)" strokeDasharray="2 4" />
                <Area type="linear" dataKey="stock" stroke="var(--series-1)" fill="var(--series-1)" fillOpacity={0.15} />
              </AreaChart>
            </ResponsiveContainer>
          </figure>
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

// ------------------------------------------------------------------ RFM segmentation
interface RfmResult {
  segments: { segment: string; customers: number; share_pct: number; revenue: number; revenue_share_pct: number; avg_recency_days: number; action: string }[];
  top_20pct_revenue_share_pct: number;
  insights: string[];
}

const SAMPLE_CUSTOMERS =
  "id,recency_days,frequency,monetary\n" +
  Array.from({ length: 40 }, (_, i) => {
    const r = (i * 37) % 360;
    const f = 1 + ((i * 13) % 24);
    const m = Math.round(f * (60 + ((i * 29) % 140)));
    return `C${String(i + 1).padStart(3, "0")},${r},${f},${m}`;
  }).join("\n");

function RfmCard() {
  const [text, setText] = useState(SAMPLE_CUSTOMERS);
  const { data, error, loading, run } = useTool<RfmResult>("rfm_segmentation");
  return (
    <Card title="Customer segmentation (RFM)" subtitle="Champions, loyal, at-risk and hibernating customers, with the next action for each.">
      <form
        className="stack-form"
        onSubmit={(e) => {
          e.preventDefault();
          const customers = csvToRecords(text).map((r) => ({
            id: String(r.id ?? ""),
            recency_days: Number(r.recency_days),
            frequency: Number(r.frequency),
            monetary: Number(r.monetary),
          }));
          void run({ customers });
        }}
      >
        <label className="small" htmlFor="rfm-csv">
          CSV: id, recency_days, frequency, monetary
        </label>
        <textarea id="rfm-csv" rows={5} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} />
        <div className="form-actions">
          <button className="btn primary" disabled={loading}>
            {loading ? "Segmenting…" : "Segment customers"}
          </button>
        </div>
      </form>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <ul className="seg-bars">
            {data.segments.map((s) => (
              <li key={s.segment}>
                <div className="seg-head small">
                  <strong>{s.segment}</strong>
                  <span className="muted">
                    {s.customers} customers · {fmt(s.revenue_share_pct, 0)}% of revenue
                  </span>
                </div>
                <div className="seg-track" aria-hidden="true">
                  <span className="cust" style={{ width: `${s.share_pct}%` }} />
                  <span className="rev" style={{ width: `${s.revenue_share_pct}%` }} />
                </div>
                <p className="small muted">{s.action}</p>
              </li>
            ))}
          </ul>
          <ul className="legend small" aria-hidden="true">
            <li>
              <span className="sw s1" />
              Share of customers
            </li>
            <li>
              <span className="sw s3" />
              Share of revenue
            </li>
          </ul>
          <ul className="notes">
            {data.insights.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

export function InsightsView() {
  return (
    <section className="finance" aria-label="Forecasts and AI">
      <header className="page-head">
        <h1>Forecasts & AI</h1>
        <p className="muted">
          Forecasting, anomaly detection, experiments, simulation and segmentation. Every number comes from tested code, and Jarvis
          uses the same tools in chat.
        </p>
      </header>
      <div className="card-grid">
        <ForecastCard />
        <AnomalyCard />
        <MonteCarloCard />
        <AbCard />
        <InventoryCard />
        <RfmCard />
      </div>
    </section>
  );
}
