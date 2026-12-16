import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { parseCsv } from "../lib/csv";
import { csvToToolRecords } from "../lib/records";
import { Card, Stat, axisProps, compact, fmt, money, tooltipProps, useToolForm } from "./toolkit";
import { ErrorLine, Findings, useTool, type Finding } from "./securityKit";
import { RiskMeter } from "./CyberPanels";
import { Bars, Insights, MiniField, Pill, TextForm, pct, type Tone } from "./bizKit";

const isoDay = (offsetDays: number) => {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

// ------------------------------------------------------------------ decision matrix
interface DecisionResult {
  ranking: { option: string; score: number; rank: number; strengths: string[]; weaknesses: string[] }[];
  winner: string;
  margin_points: number;
  robust: boolean;
  sensitivity: { criterion: string; weight_share_pct: number; flips_winner_at: string | null; new_winner: string | null }[];
  dominated: string[];
  insights: string[];
}

const SAMPLE_DECISION = `criterion,weight,direction,Build in-house,Buy SaaS,Agency
Cost ($k),30,lower_better,180,60,120
Time to launch (weeks),20,lower_better,26,4,12
Fit to workflow (1-10),25,higher_better,9,6,7
Control & IP (1-10),15,higher_better,10,3,6
Vendor risk (1-10),10,lower_better,2,6,5`;

export function parseDecision(text: string) {
  const [header, ...rows] = parseCsv(text.trim());
  const options = (header ?? []).slice(3).map((o) => o.trim());
  const criteria = rows.map((r) => ({
    name: (r[0] ?? "").trim(),
    weight: Number(r[1]),
    direction: (r[2] ?? "").trim() || "higher_better",
    scores: r.slice(3).map((c) => Number(c)),
  }));
  return { options, criteria };
}

function DecisionCard() {
  const [text, setText] = useState(SAMPLE_DECISION);
  const { data, error, loading, run } = useTool<DecisionResult>("decision_matrix");
  return (
    <Card title="Decision matrix" subtitle="Weighted scoring for build-vs-buy, vendor or hiring choices, with a check of how fragile the winner is.">
      <TextForm
        id="dm-csv"
        label="CSV: criterion, weight, direction (higher_better / lower_better), then one column per option"
        value={text}
        onChange={setText}
        busy={loading}
        action="Rank options"
        onSubmit={() => void run(parseDecision(text))}
      />
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="verdict-row">
            <div className="big-number good">
              <span>{data.winner}</span>
              <small>
                wins by {fmt(data.margin_points, 1)} points · <Pill tone={data.robust ? "good" : "warn"}>{data.robust ? "robust" : "sensitive to weights"}</Pill>
              </small>
            </div>
          </div>
          <Bars
            label="Weighted score by option"
            max={100}
            items={data.ranking.map((r) => ({
              key: r.option,
              label: `${r.rank}. ${r.option}`,
              value: r.score,
              display: fmt(r.score, 1),
              tone: r.rank === 1 ? "good" : data.dominated.includes(r.option) ? "bad" : "neutral",
            }))}
          />
          <ul className="theme-list">
            {data.ranking.map((r) => (
              <li key={r.option} className="small">
                <strong>{r.option}</strong>
                {r.strengths.length > 0 && <span className="good-text"> + {r.strengths.join(", ")}</span>}
                {r.weaknesses.length > 0 && <span className="bad-text"> − {r.weaknesses.join(", ")}</span>}
              </li>
            ))}
          </ul>
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ market sizing
interface SizingResult {
  approaches: { approach: "bottom_up" | "top_down"; tam: number; sam: number; som: number }[];
  primary: "bottom_up" | "top_down";
  gap_ratio: number | null;
  customers_needed: number | null;
  projection: { year: number; tam: number; sam: number; som: number; customers: number | null }[];
  insights: string[];
}

function MarketRings({ tam, sam, som }: { tam: number; sam: number; som: number }) {
  // Area-true circles: radius ∝ √value.
  const r = (v: number) => Math.max(6, 88 * Math.sqrt(v / Math.max(tam, 1)));
  const rows: [string, number, string][] = [
    ["TAM", tam, "ring-tam"],
    ["SAM", sam, "ring-sam"],
    ["SOM", som, "ring-som"],
  ];
  return (
    <div className="rings-wrap">
      <svg viewBox="0 0 200 190" className="market-rings" role="img" aria-label={`TAM ${compact.format(tam)}, SAM ${compact.format(sam)}, SOM ${compact.format(som)}`}>
        {rows.map(([k, v, cls], i) => (
          <circle key={k} cx={100} cy={186 - r(v)} r={r(v)} className={cls} style={{ animationDelay: `${i * 0.15}s` }} />
        ))}
      </svg>
      <dl className="kv">
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{money.format(v)}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function MarketCard() {
  const { form, result } = useToolForm<SizingResult>("market_sizing", [
    { name: "target_customers", label: "Target customers (bottom-up)", initial: 40000, optional: true },
    { name: "annual_price", label: "Annual price per customer", initial: 6000, optional: true },
    { name: "total_market_value", label: "Total market value (top-down)", initial: 500000000, optional: true },
    { name: "serviceable_pct", label: "Serviceable share", initial: 30, suffix: "%" },
    { name: "obtainable_pct", label: "Obtainable share of SAM", initial: 5, suffix: "%" },
    { name: "years", label: "Projection years", initial: 5 },
    { name: "market_growth_pct", label: "Market growth / year", initial: 12, suffix: "%" },
  ]);
  const primary = result?.approaches.find((a) => a.approach === result.primary);
  return (
    <Card title="Market sizing (TAM · SAM · SOM)" subtitle="Bottom-up, top-down or both, with a sanity check between them and a growth projection.">
      {form}
      {result && primary && (
        <div className="result">
          <MarketRings tam={primary.tam} sam={primary.sam} som={primary.som} />
          <div className="stats">
            <Stat label="Primary method" value={result.primary === "bottom_up" ? "Bottom-up" : "Top-down"} />
            {result.gap_ratio != null && <Stat label="Methods differ by" value={`${fmt(result.gap_ratio, 1)}×`} tone={result.gap_ratio > 3 ? "warn" : "good"} />}
            {result.customers_needed != null && <Stat label="Customers for SOM" value={fmt(result.customers_needed)} />}
            {result.projection.length > 0 && <Stat label={`SOM in year ${result.projection[result.projection.length - 1].year}`} value={money.format(result.projection[result.projection.length - 1].som)} />}
          </div>
          <Insights items={result.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ project estimator
interface ProjectResult {
  expected_duration_days: number;
  std_dev_days: number;
  p50_days: number;
  p80_days: number;
  p95_days: number;
  critical_path: string[];
  deadline_probability_pct: number | null;
  finish_date_p50: string | null;
  finish_date_p80: string | null;
  tasks: { id: string; name: string | null; expected_days: number; early_start: number; early_finish: number; slack_days: number; critical: boolean; criticality_pct: number }[];
  insights: string[];
}

const SAMPLE_PROJECT = `id,name,optimistic,most_likely,pessimistic,depends_on
A,Discovery,3,5,8,
B,Design,4,6,10,A
C,Backend build,8,12,20,B
D,Frontend build,6,10,16,B
E,Integrations,3,5,12,C
F,QA & launch,2,4,7,D;E`;

function ProjectCard() {
  const [csv, setCsv] = useState(SAMPLE_PROJECT);
  const [deadline, setDeadline] = useState("40");
  const { data, error, loading, run } = useTool<ProjectResult>("project_estimator");
  const end = data ? Math.max(data.p95_days, ...data.tasks.map((t) => t.early_finish)) : 1;
  return (
    <Card title="Project risk estimator" subtitle="Three-point (PERT) estimates, critical path and a 3,000-run Monte Carlo of the finish date.">
      <TextForm
        id="proj-csv"
        label="Tasks (CSV, days). depends_on: ids separated by ;"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Simulate project"
        onSubmit={() =>
          void run({
            tasks: csvToToolRecords(csv, { text: ["id", "name"], list: ["depends_on"] }),
            ...(deadline.trim() ? { deadline_days: Number(deadline) } : {}),
            start_date: isoDay(0),
          })
        }
      >
        <MiniField id="proj-deadline" label="Deadline (days)" value={deadline} onChange={setDeadline} placeholder="optional" />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="50% likely by" value={`${fmt(data.p50_days, 1)} d`} />
            <Stat label="80% likely by" value={`${fmt(data.p80_days, 1)} d`} />
            <Stat label="95% likely by" value={`${fmt(data.p95_days, 1)} d`} />
            {data.deadline_probability_pct != null && (
              <Stat
                label="Chance to hit deadline"
                value={pct(data.deadline_probability_pct)}
                tone={data.deadline_probability_pct >= 80 ? "good" : data.deadline_probability_pct >= 50 ? "warn" : "bad"}
              />
            )}
          </div>
          <ol className="gantt" aria-label="Schedule, critical tasks highlighted">
            {data.tasks.map((t) => (
              <li key={t.id}>
                <span className="small gantt-label">
                  {t.name ?? t.id}
                  {t.critical && <span className="tag">critical</span>}
                </span>
                <span className="gantt-lane">
                  <span
                    className={`gantt-bar${t.critical ? " critical" : ""}`}
                    style={{ left: `${(t.early_start / end) * 100}%`, width: `${Math.max(1.5, (t.expected_days / end) * 100)}%` }}
                    title={`${fmt(t.expected_days, 1)} days, slack ${fmt(t.slack_days, 1)}`}
                  />
                  {t.slack_days > 0 && (
                    <span className="gantt-slack" style={{ left: `${(t.early_finish / end) * 100}%`, width: `${(t.slack_days / end) * 100}%` }} />
                  )}
                </span>
              </li>
            ))}
            <li aria-hidden="true">
              <span />
              <span className="gantt-lane markers">
                <i style={{ left: `${(data.p50_days / end) * 100}%` }}>P50</i>
                <i style={{ left: `${(data.p80_days / end) * 100}%` }}>P80</i>
              </span>
            </li>
          </ol>
          {data.finish_date_p80 && <p className="small">80% confidence finish: {data.finish_date_p80}</p>}
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ OKRs
type OkrStatus = "on_track" | "at_risk" | "off_track" | "done";
interface OkrResult {
  objectives: { title: string; owner: string | null; score: number; status: OkrStatus; key_results: { name: string; progress_pct: number; score: number; projected_score: number | null; status: OkrStatus }[] }[];
  overall_score: number;
  status_counts: Record<string, number>;
  insights: string[];
}

const SAMPLE_OKRS = `objective,owner,key_result,start,target,current,weight
Grow revenue,CEO,ARR ($k),1200,2000,1640,2
Grow revenue,CEO,New logos,0,60,38,1
Delight customers,COO,NPS,32,50,41,1
Delight customers,COO,Median first response (min),90,30,55,1
Ship faster,CTO,Deploys per week,5,20,9,1`;

const OKR_TONE: Record<OkrStatus, Tone> = { done: "good", on_track: "good", at_risk: "warn", off_track: "bad" };
const OKR_LABEL: Record<OkrStatus, string> = { done: "done", on_track: "on track", at_risk: "at risk", off_track: "off track" };

export function groupOkrs(csv: string) {
  const rows = csvToToolRecords(csv, { text: ["objective", "owner", "key_result"] });
  const map = new Map<string, { title: string; owner?: string; key_results: Record<string, unknown>[] }>();
  for (const r of rows) {
    const title = String(r.objective ?? "");
    if (!map.has(title)) map.set(title, { title, ...(r.owner ? { owner: String(r.owner) } : {}), key_results: [] });
    map.get(title)!.key_results.push({
      name: r.key_result,
      start: r.start,
      target: r.target,
      current: r.current,
      ...(r.weight != null ? { weight: r.weight } : {}),
    });
  }
  return [...map.values()];
}

function OkrCard() {
  const [csv, setCsv] = useState(SAMPLE_OKRS);
  const [elapsed, setElapsed] = useState("60");
  const { data, error, loading, run } = useTool<OkrResult>("okr_scorer");
  return (
    <Card title="OKR scorecard" subtitle="Scores each key result 0–1, handles “lower is better” targets, and checks pace against time elapsed.">
      <TextForm
        id="okr-csv"
        label="One key result per row (CSV). Target below start = lower is better"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Score OKRs"
        onSubmit={() => void run({ objectives: groupOkrs(csv), ...(elapsed.trim() ? { elapsed_pct: Number(elapsed) } : {}) })}
      >
        <MiniField id="okr-elapsed" label="Quarter elapsed %" value={elapsed} onChange={setElapsed} placeholder="optional" />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Overall score" value={fmt(data.overall_score, 2)} tone={data.overall_score >= 0.7 ? "good" : data.overall_score >= 0.4 ? "warn" : "bad"} />
            {(["on_track", "at_risk", "off_track"] as OkrStatus[]).map((s) => (
              <Stat key={s} label={`Key results ${OKR_LABEL[s]}`} value={fmt(data.status_counts[s] ?? 0)} />
            ))}
          </div>
          <ul className="okr-list">
            {data.objectives.map((o) => (
              <li key={o.title}>
                <div className="seg-head">
                  <strong>
                    {o.title}
                    {o.owner && <span className="muted small"> · {o.owner}</span>}
                  </strong>
                  <Pill tone={OKR_TONE[o.status]}>
                    {fmt(o.score, 2)} · {OKR_LABEL[o.status]}
                  </Pill>
                </div>
                <Bars
                  label={`Key results for ${o.title}`}
                  max={100}
                  items={o.key_results.map((k) => ({ key: k.name, label: k.name, value: k.progress_pct, display: pct(k.progress_pct), tone: OKR_TONE[k.status] }))}
                />
              </li>
            ))}
          </ul>
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ staffing
interface StaffingResult {
  hours: { label: string; volume: number; agents_required: number; agents_scheduled: number; service_level_pct: number; avg_wait_seconds: number; occupancy_pct: number }[];
  peak_label: string;
  peak_agents_scheduled: number;
  total_agent_hours: number;
  cost_total: number | null;
  cost_per_contact: number | null;
  insights: string[];
}

function StaffingCard() {
  const { form, result } = useToolForm<StaffingResult>(
    "staffing_planner",
    [
      { name: "volumes", label: "Contacts per hour (from 09:00)", initial: "42, 68, 95, 110, 102, 80, 88, 97, 74, 51", kind: "numbers", wide: true },
      { name: "avg_handle_time_seconds", label: "Average handle time", initial: 300, suffix: "s" },
      { name: "target_answer_seconds", label: "Answer within", initial: 20, suffix: "s" },
      { name: "target_service_level_pct", label: "Service level target", initial: 80, suffix: "%" },
      { name: "shrinkage_pct", label: "Shrinkage (breaks, training)", initial: 30, suffix: "%" },
      { name: "hourly_cost", label: "Cost per agent hour", initial: 28, optional: true },
    ],
    (args) => {
      const n = (args.volumes as number[]).length;
      return n <= 15 ? { ...args, hour_labels: Array.from({ length: n }, (_, i) => `${String(9 + i).padStart(2, "0")}:00`) } : args;
    },
  );
  return (
    <Card title="Support staffing planner" subtitle="Erlang C: agents needed each hour to hit your answer-time target, after shrinkage.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label={`Peak (${result.peak_label})`} value={`${result.peak_agents_scheduled} agents`} />
            <Stat label="Agent hours" value={fmt(result.total_agent_hours, 1)} />
            {result.cost_total != null && <Stat label="Daily cost" value={money.format(result.cost_total)} />}
            {result.cost_per_contact != null && <Stat label="Cost per contact" value={fmt(result.cost_per_contact, 2)} />}
          </div>
          <figure className="chart" aria-label="Agents to schedule by hour">
            <ResponsiveContainer width="100%" height={200}>
              <BarChart data={result.hours} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="label" {...axisProps} />
                <YAxis width={32} {...axisProps} axisLine={false} allowDecimals={false} />
                <Tooltip {...tooltipProps} formatter={(v: unknown) => fmt(Number(v))} />
                <Bar dataKey="agents_scheduled" name="Agents to schedule" fill="var(--series-1)" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </figure>
          <Insights items={result.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ working capital
interface WcResult {
  dso_days: number;
  dio_days: number | null;
  dpo_days: number | null;
  cash_conversion_cycle_days: number;
  net_working_capital: number;
  annual_carrying_cost: number;
  levers: { lever: string; current_days: number; target_days: number; cash_released: number }[];
  total_cash_released: number;
  insights: string[];
}

function CycleBar({ dio, dso, dpo }: { dio: number; dso: number; dpo: number }) {
  const span = Math.max(dio + dso, dpo, 1);
  const w = (d: number) => `${(d / span) * 100}%`;
  return (
    <div className="cycle" role="img" aria-label={`Inventory ${fmt(dio)} days, receivables ${fmt(dso)} days, payables ${fmt(dpo)} days`}>
      <div className="cycle-row">
        {dio > 0 && <span className="c-inv" style={{ width: w(dio) }}>Inventory {fmt(dio)}d</span>}
        <span className="c-ar" style={{ width: w(dso) }}>Receivables {fmt(dso)}d</span>
      </div>
      <div className="cycle-row">
        {dpo > 0 && <span className="c-ap" style={{ width: w(dpo) }}>Payables {fmt(dpo)}d</span>}
        <span className="c-gap" style={{ width: w(Math.max(0, dio + dso - dpo)) }}>Cash gap {fmt(Math.max(0, dio + dso - dpo))}d</span>
      </div>
    </div>
  );
}

function WorkingCapitalCard() {
  const { form, result } = useToolForm<WcResult>("working_capital", [
    { name: "annual_revenue", label: "Annual revenue", initial: 4800000 },
    { name: "cost_of_goods_sold", label: "Cost of goods sold", initial: 2900000 },
    { name: "accounts_receivable", label: "Accounts receivable", initial: 720000 },
    { name: "inventory", label: "Inventory", initial: 540000 },
    { name: "accounts_payable", label: "Accounts payable", initial: 310000 },
    { name: "target_dso", label: "Target DSO", initial: 45, suffix: "d", optional: true },
    { name: "target_dio", label: "Target DIO", initial: 50, suffix: "d", optional: true },
    { name: "target_dpo", label: "Target DPO", initial: 45, suffix: "d", optional: true },
    { name: "cost_of_capital_pct", label: "Cost of capital", initial: 10, suffix: "%" },
  ]);
  return (
    <Card title="Working capital & cash cycle" subtitle="Days to collect, days of stock and days to pay, plus the cash each improvement releases.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Cash conversion cycle" value={`${fmt(result.cash_conversion_cycle_days, 1)} days`} tone={result.cash_conversion_cycle_days <= 45 ? "good" : result.cash_conversion_cycle_days <= 90 ? "warn" : "bad"} />
            <Stat label="Net working capital" value={money.format(result.net_working_capital)} />
            <Stat label="Carrying cost / year" value={money.format(result.annual_carrying_cost)} />
            <Stat label="Cash released by targets" value={money.format(result.total_cash_released)} tone={result.total_cash_released > 0 ? "good" : undefined} />
          </div>
          <CycleBar dio={result.dio_days ?? 0} dso={result.dso_days} dpo={result.dpo_days ?? 0} />
          {result.levers.length > 0 && (
            <Bars
              label="Cash released per lever"
              items={result.levers.map((l) => ({
                key: l.lever,
                label: `${l.lever}: ${fmt(l.current_days)} → ${fmt(l.target_days)} d`,
                value: l.cash_released,
                display: money.format(l.cash_released),
                tone: l.cash_released > 0 ? "good" : "bad",
              }))}
            />
          )}
          <Insights items={result.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ SaaS spend audit
interface SaasResult {
  total_monthly: number;
  total_annual: number;
  savings_monthly: number;
  savings_annual: number;
  savings_by_type: Record<string, number>;
  findings: { name: string; category: string; monthly_cost: number; utilisation_pct: number | null; recommendation: string; monthly_saving: number }[];
  overlaps: { category: string; tools: string[]; keep: string; monthly_saving: number }[];
  upcoming_renewals: { name: string; renewal_date: string; days_away: number; monthly_cost: number }[];
  insights: string[];
}

const sampleSaas = () => `name,category,monthly_cost,seats,active_users,billing,renewal_date,owner
Slack,chat,1250,100,92,annual,${isoDay(160)},IT
Microsoft Teams,chat,600,100,15,monthly,,IT
Salesforce,crm,3000,20,18,annual,${isoDay(95)},Sales
Old CRM,crm,400,10,0,monthly,,Sales
Figma,design,540,12,5,annual,${isoDay(22)},Design
Notion,docs,800,100,64,monthly,,Ops
Confluence,docs,575,100,20,monthly,,Engineering`;

function SaasCard() {
  const [csv, setCsv] = useState(sampleSaas);
  const { data, error, loading, run } = useTool<SaasResult>("saas_spend_audit");
  return (
    <Card title="SaaS spend audit" subtitle="Finds unused seats, duplicate tools and annual-billing savings, and lists renewals coming up.">
      <TextForm
        id="saas-csv"
        label="Subscriptions (CSV). billing: monthly or annual; renewal_date: YYYY-MM-DD"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Audit spend"
        onSubmit={() => void run({ subscriptions: csvToToolRecords(csv, { text: ["name", "category", "billing", "renewal_date", "owner"] }) })}
      />
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Annual spend" value={money.format(data.total_annual)} />
            <Stat label="Savings / year" value={money.format(data.savings_annual)} tone={data.savings_annual > 0 ? "good" : undefined} />
            <Stat label="Share of spend" value={pct((data.savings_monthly / Math.max(1, data.total_monthly)) * 100)} />
          </div>
          <div className="table-scroll">
            <table className="wide-table">
              <thead>
                <tr>
                  <th scope="col">Tool</th>
                  <th scope="col">Used</th>
                  <th scope="col">Recommendation</th>
                  <th scope="col">Saves / mo</th>
                </tr>
              </thead>
              <tbody>
                {data.findings.map((f) => (
                  <tr key={f.name}>
                    <td>{f.name}</td>
                    <td>{pct(f.utilisation_pct)}</td>
                    <td className="small">{f.recommendation}</td>
                    <td>{money.format(f.monthly_saving)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.overlaps.map((o) => (
            <p key={o.category} className="small">
              <Pill tone="warn">{o.category}</Pill> {o.tools.join(" + ")} overlap: keep <strong>{o.keep}</strong>, save {money.format(o.monthly_saving)}/mo.
            </p>
          ))}
          {data.upcoming_renewals.length > 0 && (
            <p className="small">
              Renewing soon:{" "}
              {data.upcoming_renewals.map((r) => `${r.name} in ${r.days_away} days (${r.renewal_date})`).join(" · ")}
            </p>
          )}
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ contract scanner
interface ContractResult {
  risk_score: number;
  risk_level: "low" | "moderate" | "elevated" | "high";
  findings: Finding[];
  key_terms: { term: string; value: string }[];
  missing_protections: string[];
  word_count: number;
  disclaimer: string;
}

const SAMPLE_CONTRACT = `MASTER SERVICES AGREEMENT
1. Term. This Agreement starts on the Effective Date for an initial term of 36 months and shall automatically renew for successive 12-month periods unless either party gives notice of non-renewal at least 90 days before the end of the then-current term.
2. Fees. Customer shall pay all invoices within 15 days. Late payments accrue interest at 2% per month. Provider may increase fees at any time on 30 days' notice.
3. Liability. Customer shall indemnify Provider against any and all claims arising from Customer's use of the Services. Provider's total liability shall not exceed the fees paid in the prior 3 months.
4. Intellectual property. All work product, including deliverables created for Customer, is owned by Provider.
5. Changes. Provider may modify these terms at its sole discretion by posting an updated version on its website.
6. Termination. Provider may terminate for convenience on 30 days' notice. Customer may terminate only for material breach uncured after 60 days.
7. Governing law. This Agreement is governed by the laws of the State of Delaware.`;

const LEVEL_TONE: Record<ContractResult["risk_level"], Tone> = { low: "good", moderate: "warn", elevated: "bad", high: "bad" };

function ContractCard() {
  const [text, setText] = useState(SAMPLE_CONTRACT);
  const [role, setRole] = useState("customer");
  const { data, error, loading, run } = useTool<ContractResult>("contract_risk_scanner");
  return (
    <Card title="Contract risk scanner" subtitle="Offline clause review: renewal traps, one-sided liability, IP, data, payment and termination terms.">
      <TextForm id="contract-text" label="Contract text (stays on this server, never sent to the AI model)" value={text} onChange={setText} busy={loading} action="Scan contract" rows={8} mono={false} onSubmit={() => void run({ text, party_role: role })}>
        <MiniField id="contract-role" label="You are the" value={role} onChange={setRole} options={[["customer", "Customer / buyer"], ["vendor", "Vendor / supplier"]]} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="verdict-row">
            <Pill tone={LEVEL_TONE[data.risk_level]}>{data.risk_level} risk</Pill>
            <RiskMeter score={data.risk_score} label="Contract risk score" />
          </div>
          {data.key_terms.length > 0 && (
            <dl className="kv small">
              {data.key_terms.map((t) => (
                <div key={t.term}>
                  <dt>{t.term}</dt>
                  <dd>{t.value}</dd>
                </div>
              ))}
            </dl>
          )}
          <Findings findings={data.findings.filter((f) => f.severity !== "pass")} />
          {data.missing_protections.length > 0 && (
            <p className="small">
              <strong>Missing protections:</strong> {data.missing_protections.join(" · ")}
            </p>
          )}
          <p className="small muted">{data.disclaimer}</p>
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ carbon footprint
interface CarbonResult {
  reporting_year: number;
  total_tonnes: number;
  scope_1_tonnes: number;
  scope_2_location_tonnes: number;
  scope_2_market_tonnes: number;
  scope_3_tonnes: number;
  lines: { source: string; scope: string; activity: number; unit: string; tonnes: number; share_pct: number }[];
  tonnes_per_employee: number | null;
  tonnes_per_million_revenue: number | null;
  target_total_tonnes: number;
  levers: { lever: string; tonnes_saved: number }[];
  levers_cover_target_pct: number;
  insights: string[];
}

function ScopeBar({ s1, s2, s3 }: { s1: number; s2: number; s3: number }) {
  const total = Math.max(1e-9, s1 + s2 + s3);
  const parts: [string, number, string][] = [
    ["Scope 1", s1, "sc1"],
    ["Scope 2", s2, "sc2"],
    ["Scope 3", s3, "sc3"],
  ];
  return (
    <div className="scope-bar" role="img" aria-label={parts.map(([l, v]) => `${l} ${fmt(v, 1)} tonnes`).join(", ")}>
      {parts.map(([l, v, cls]) =>
        v > 0 ? (
          <span key={l} className={cls} style={{ flexGrow: v / total }}>
            {v / total > 0.12 ? `${l} · ${fmt((v / total) * 100)}%` : ""}
          </span>
        ) : null,
      )}
    </div>
  );
}

function CarbonCard() {
  const { form, result } = useToolForm<CarbonResult>("carbon_footprint", [
    { name: "reporting_year", label: "Reporting year", initial: new Date().getFullYear() },
    { name: "electricity_kwh", label: "Electricity", initial: 180000, suffix: "kWh" },
    { name: "grid_kg_per_kwh", label: "Grid factor, kg CO₂e/kWh (US ≈0.37, UK ≈0.21, India ≈0.71)", initial: 0.4 },
    { name: "renewable_pct", label: "Renewable electricity", initial: 20, suffix: "%" },
    { name: "natural_gas_kwh", label: "Natural gas", initial: 60000, suffix: "kWh" },
    { name: "diesel_litres", label: "Diesel (fleet, generators)", initial: 1500, suffix: "L" },
    { name: "car_km", label: "Business car travel", initial: 42000, suffix: "km" },
    { name: "flight_km", label: "Flights", initial: 310000, suffix: "km" },
    { name: "rail_km", label: "Rail", initial: 8000, suffix: "km" },
    { name: "employees", label: "Employees", initial: 45, optional: true },
    { name: "revenue", label: "Revenue", initial: 6000000, optional: true },
    { name: "reduction_target_pct", label: "Reduction target", initial: 42, suffix: "%" },
  ]);
  const lines = useMemo(() => (result ? [...result.lines].sort((a, b) => b.tonnes - a.tonnes) : []), [result]);
  return (
    <Card title="Carbon footprint (Scope 1 · 2 · 3)" subtitle="GHG Protocol-style estimate from energy, fuel and travel, with intensity ratios and reduction levers.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Total" value={`${fmt(result.total_tonnes, 1)} tCO₂e`} />
            {result.tonnes_per_employee != null && <Stat label="Per employee" value={`${fmt(result.tonnes_per_employee, 2)} t`} />}
            {result.tonnes_per_million_revenue != null && <Stat label="Per $1M revenue" value={`${fmt(result.tonnes_per_million_revenue, 1)} t`} />}
            <Stat label="Levers cover target" value={pct(result.levers_cover_target_pct)} tone={result.levers_cover_target_pct >= 100 ? "good" : "warn"} />
          </div>
          <ScopeBar s1={result.scope_1_tonnes} s2={result.scope_2_market_tonnes} s3={result.scope_3_tonnes} />
          <Bars
            label="Emissions by source, tonnes CO2e"
            items={lines.slice(0, 6).map((l) => ({ key: l.source, label: `${l.source} (${l.scope.replace("_", " ")})`, value: l.tonnes, display: `${fmt(l.tonnes, 1)} t` }))}
          />
          {result.levers.length > 0 && (
            <p className="small">
              <strong>Reduction levers:</strong> {result.levers.map((l) => `${l.lever} (−${fmt(l.tonnes_saved, 1)} t)`).join(" · ")}
            </p>
          )}
          <Insights items={result.insights} />
        </div>
      )}
    </Card>
  );
}

export function StrategyView() {
  return (
    <section className="finance" aria-label="Strategy and operations">
      <header className="page-head">
        <h1>Strategy & ops</h1>
        <p className="muted">
          Decide, size the market, de-risk delivery, run the operating rhythm and keep costs, contracts and emissions in check.
          Every card runs on sample data; replace it with yours, or ask Jarvis in chat.
        </p>
      </header>
      <div className="card-grid">
        <DecisionCard />
        <MarketCard />
        <ProjectCard />
        <OkrCard />
        <WorkingCapitalCard />
        <SaasCard />
        <ContractCard />
        <StaffingCard />
        <CarbonCard />
      </div>
    </section>
  );
}
