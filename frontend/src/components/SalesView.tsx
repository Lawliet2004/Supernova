import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { parseCsv } from "../lib/csv";
import { csvToToolRecords, splitList } from "../lib/records";
import { Card, Stat, axisProps, compact, fmt, money, tooltipProps } from "./toolkit";
import { ErrorLine, useTool } from "./securityKit";
import { Bars, Insights, MiniField, Pill, TextForm, pct, type Tone } from "./bizKit";

// ------------------------------------------------------------------ lead scoring
interface LeadResult {
  leads: { id: string; score: number; fit: number; intent: number; grade: "A" | "B" | "C" | "D"; is_mql: boolean; reasons: string[]; next_action: string }[];
  grade_counts: Record<string, number>;
  mql_count: number;
  average_score: number;
  insights: string[];
}

const SAMPLE_LEADS = `id,company_size,industry,seniority,budget_confirmed,demo_requested,pricing_page_views,website_visits_30d,email_engagement_pct,days_since_last_activity
L-101,240,software,vp,yes,yes,6,14,62,2
L-102,12,retail,individual,no,no,0,2,8,40
L-103,850,fintech,c_level,no,yes,3,9,45,5
L-104,60,software,manager,no,no,1,5,20,12
L-105,3000,manufacturing,director,yes,no,2,4,30,25
L-106,150,healthcare,director,no,yes,4,11,55,1`;

const GRADE_TONE: Record<string, Tone> = { A: "good", B: "good", C: "warn", D: "bad" };

function LeadCard() {
  const [csv, setCsv] = useState(SAMPLE_LEADS);
  const [industries, setIndustries] = useState("software, fintech, healthcare");
  const [threshold, setThreshold] = useState("60");
  const { data, error, loading, run } = useTool<LeadResult>("lead_scoring");
  return (
    <Card title="Lead scoring" subtitle="Fit × intent score with reasons and a next step for every lead. Transparent rules, no black box.">
      <TextForm
        id="lead-csv"
        label="Leads (CSV). Seniority: c_level, vp, director, manager, individual"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Score leads"
        onSubmit={() =>
          void run({
            leads: csvToToolRecords(csv, { text: ["id", "industry", "seniority"], bool: ["budget_confirmed", "demo_requested"] }),
            target_industries: splitList(industries),
            mql_threshold: Number(threshold) || 60,
          })
        }
      >
        <MiniField id="lead-ind" label="Target industries" value={industries} onChange={setIndustries} />
        <MiniField id="lead-mql" label="MQL threshold" value={threshold} onChange={setThreshold} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Marketing-qualified" value={`${data.mql_count} of ${data.leads.length}`} />
            <Stat label="Average score" value={fmt(data.average_score, 0)} />
            <Stat label="Grades A / B / C / D" value={["A", "B", "C", "D"].map((g) => data.grade_counts[g] ?? 0).join(" / ")} />
          </div>
          <div className="table-scroll tall">
            <table className="wide-table">
              <thead>
                <tr>
                  <th scope="col">Lead</th>
                  <th scope="col">Score</th>
                  <th scope="col">Grade</th>
                  <th scope="col">Why</th>
                  <th scope="col">Next step</th>
                </tr>
              </thead>
              <tbody>
                {data.leads.map((l) => (
                  <tr key={l.id}>
                    <td>
                      <code>{l.id}</code>
                      {l.is_mql && <span className="tag">MQL</span>}
                    </td>
                    <td>
                      <span className="score-cell">
                        <span className="mini-track" aria-hidden="true">
                          <span style={{ width: `${l.score}%` }} />
                        </span>
                        {fmt(l.score)}
                      </span>
                    </td>
                    <td>
                      <Pill tone={GRADE_TONE[l.grade]}>{l.grade}</Pill>
                    </td>
                    <td className="small">{l.reasons.slice(0, 3).join(" · ")}</td>
                    <td className="small">{l.next_action}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ churn risk
interface ChurnResult {
  accounts: { id: string; risk_pct: number; level: "high" | "medium" | "low"; mrr: number; expected_arr_loss: number; renewal_soon: boolean; drivers: string[]; playbook: string }[];
  level_counts: Record<string, number>;
  total_arr: number;
  expected_arr_loss: number;
  arr_at_high_risk: number;
  insights: string[];
}

const SAMPLE_ACCOUNTS = `id,mrr,logins_last_30d,logins_prev_30d,seats_purchased,seats_active,support_tickets_90d,nps_score,payment_failures_90d,tenure_months,days_to_renewal
ACME,4200,120,310,50,22,7,4,0,26,45
GLOBEX,900,80,85,10,9,1,9,0,14,200
INITECH,2600,0,40,30,3,2,,2,8,20
HOOLI,12000,900,940,200,180,3,8,0,40,300
UMBRELLA,1500,30,60,15,9,5,6,1,5,90`;

const LEVEL_TONE: Record<string, Tone> = { high: "bad", medium: "warn", low: "good" };

function ChurnCard() {
  const [csv, setCsv] = useState(SAMPLE_ACCOUNTS);
  const { data, error, loading, run } = useTool<ChurnResult>("churn_risk");
  return (
    <Card title="Churn early warning" subtitle="Usage drops, unused seats, tickets, NPS and failed payments turned into a ranked save list.">
      <TextForm
        id="churn-csv"
        label="Accounts (CSV, blank cells are fine)"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Assess churn risk"
        onSubmit={() => void run({ accounts: csvToToolRecords(csv, { text: ["id"] }) })}
      />
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Total ARR" value={money.format(data.total_arr)} />
            <Stat label="Expected ARR loss" value={money.format(data.expected_arr_loss)} tone={data.expected_arr_loss / Math.max(1, data.total_arr) > 0.1 ? "bad" : "warn"} />
            <Stat label="ARR at high risk" value={money.format(data.arr_at_high_risk)} />
          </div>
          <ul className="risk-list">
            {data.accounts.map((a) => (
              <li key={a.id}>
                <div className="seg-head">
                  <strong>{a.id}</strong>
                  <span className="small">
                    <Pill tone={LEVEL_TONE[a.level]}>{a.level} · {pct(a.risk_pct)}</Pill> {a.renewal_soon && <span className="tag">renews soon</span>}
                  </span>
                </div>
                <span className="mini-track wide" aria-hidden="true">
                  <span className={`t-${LEVEL_TONE[a.level]}`} style={{ width: `${a.risk_pct}%` }} />
                </span>
                {a.drivers.length > 0 && <p className="small muted">{a.drivers.join(" · ")}</p>}
                <p className="small">{a.playbook}</p>
              </li>
            ))}
          </ul>
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ cohort retention
interface CohortResult {
  matrix: { label: string; size: number; retention_pct: number[] }[];
  curve: { month: number; retention_pct: number; cohorts: number; projected: boolean }[];
  month_1_pct: number | null;
  month_3_pct: number | null;
  month_6_pct: number | null;
  month_12_pct: number | null;
  expected_lifetime_months: number;
  ltv: number | null;
  best_cohort: string | null;
  worst_cohort: string | null;
  insights: string[];
}

const SAMPLE_COHORTS = `Jan 2026, 120, 104, 95, 90, 86, 84, 83
Feb 2026, 140, 118, 108, 101, 97, 95
Mar 2026, 160, 141, 130, 124, 120
Apr 2026, 155, 139, 129, 122
May 2026, 180, 165, 153
Jun 2026, 175, 160`;

function parseCohorts(text: string) {
  return parseCsv(text.trim()).map((r) => ({
    label: (r[0] ?? "").trim(),
    size: Number(r[1]),
    retained: r.slice(2).map((c) => Number(c.trim())).filter((n) => Number.isFinite(n)),
  }));
}

function CohortCard() {
  const [text, setText] = useState(SAMPLE_COHORTS);
  const [arpu, setArpu] = useState("120");
  const [margin, setMargin] = useState("80");
  const { data, error, loading, run } = useTool<CohortResult>("cohort_retention");
  const curve = useMemo(() => {
    if (!data) return [];
    const lastObserved = [...data.curve].reverse().find((p) => !p.projected)?.month;
    return [{ month: 0, observed: 100 }, ...data.curve.map((p) => ({
      month: p.month,
      observed: p.projected ? undefined : p.retention_pct,
      projected: p.projected || p.month === lastObserved ? p.retention_pct : undefined,
    }))];
  }, [data]);
  const cols = data ? Math.max(...data.matrix.map((m) => m.retention_pct.length)) : 0;
  return (
    <Card title="Cohort retention & LTV" subtitle="Retention heatmap, size-weighted curve, projected lifetime and lifetime value.">
      <TextForm
        id="cohort-text"
        label="One cohort per line: label, starting customers, customers still active after month 1, 2, 3…"
        value={text}
        onChange={setText}
        busy={loading}
        action="Analyse cohorts"
        onSubmit={() =>
          void run({
            cohorts: parseCohorts(text),
            ...(arpu.trim() ? { monthly_revenue_per_customer: Number(arpu) } : {}),
            gross_margin_pct: Number(margin) || 80,
          })
        }
      >
        <MiniField id="cohort-arpu" label="Monthly revenue / customer" value={arpu} onChange={setArpu} placeholder="optional" />
        <MiniField id="cohort-margin" label="Gross margin %" value={margin} onChange={setMargin} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Month 1" value={pct(data.month_1_pct, 1)} />
            <Stat label="Month 3" value={pct(data.month_3_pct, 1)} />
            <Stat label="Month 6" value={pct(data.month_6_pct, 1)} />
            <Stat label="Expected lifetime" value={`${fmt(data.expected_lifetime_months, 1)} mo`} />
            {data.ltv != null && <Stat label="Lifetime value (gross margin)" value={money.format(data.ltv)} />}
          </div>
          <div className="table-scroll">
            <table className="heatmap" aria-label="Retention by cohort and month, percent">
              <thead>
                <tr>
                  <th scope="col">Cohort</th>
                  <th scope="col">Size</th>
                  {Array.from({ length: cols }, (_, i) => (
                    <th scope="col" key={i}>
                      M{i + 1}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.matrix.map((row) => (
                  <tr key={row.label}>
                    <th scope="row">{row.label}</th>
                    <td>{fmt(row.size)}</td>
                    {Array.from({ length: cols }, (_, i) => {
                      const v = row.retention_pct[i];
                      return v == null ? (
                        <td key={i} />
                      ) : (
                        <td key={i} className={v >= 60 ? "hot" : undefined} style={{ background: `color-mix(in srgb, var(--series-1) ${Math.round(v * 0.85)}%, var(--surface))` }}>
                          {fmt(v, 0)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <figure className="chart" aria-label="Retention curve, observed and projected">
            <ResponsiveContainer width="100%" height={200}>
              <LineChart data={curve} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="month" {...axisProps} />
                <YAxis domain={[0, 100]} width={36} {...axisProps} axisLine={false} unit="%" />
                <Tooltip {...tooltipProps} formatter={(v: unknown) => `${fmt(Number(v), 1)}%`} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Line dataKey="observed" name="Observed" stroke="var(--series-1)" strokeWidth={2.5} dot={false} connectNulls />
                <Line dataKey="projected" name="Projected" stroke="var(--series-1)" strokeDasharray="5 4" strokeWidth={2} dot={false} connectNulls />
              </LineChart>
            </ResponsiveContainer>
          </figure>
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ commissions
interface CommissionResult {
  reps: { name: string; attainment_pct: number; commission: number; effective_rate_pct: number; total_compensation: number | null }[];
  total_bookings: number;
  total_commission: number;
  commission_cost_pct: number;
  reps_at_or_above_quota: number;
  insights: string[];
}

const SAMPLE_REPS = `name,quota,bookings,base_salary
Asha,600000,720000,90000
Ben,600000,480000,85000
Chen,500000,515000,80000
Dana,500000,210000,80000`;

function parseTiers(text: string) {
  const tiers = splitList(text).map((t) => {
    const [from, rate] = t.split(":").map((s) => Number(s.trim()));
    return { from_attainment_pct: from, rate_pct: rate };
  });
  return tiers.every((t) => Number.isFinite(t.from_attainment_pct) && Number.isFinite(t.rate_pct)) ? tiers : null;
}

function CommissionCard() {
  const [csv, setCsv] = useState(SAMPLE_REPS);
  const [tiers, setTiers] = useState("0:5, 50:10, 100:15, 150:20");
  const [cap, setCap] = useState("");
  const [local, setLocal] = useState<string | null>(null);
  const { data, error, loading, run } = useTool<CommissionResult>("commission_calculator");
  return (
    <Card title="Sales commission calculator" subtitle="Tiered (marginal) plans with accelerators and an optional cap, per rep.">
      <TextForm
        id="comm-csv"
        label="Reps (CSV)"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Calculate payouts"
        rows={5}
        onSubmit={() => {
          const t = parseTiers(tiers);
          setLocal(t ? null : "Tiers must look like 0:5, 50:10, 100:15 (attainment %: rate %).");
          if (t) void run({ reps: csvToToolRecords(csv, { text: ["name"] }), tiers: t, ...(cap.trim() ? { cap_attainment_pct: Number(cap) } : {}) });
        }}
      >
        <MiniField id="comm-tiers" label="Tiers (attainment %: rate %)" value={tiers} onChange={setTiers} />
        <MiniField id="comm-cap" label="Cap at attainment %" value={cap} onChange={setCap} placeholder="none" />
      </TextForm>
      <ErrorLine error={local ?? error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Total commission" value={money.format(data.total_commission)} />
            <Stat label="Cost of sales" value={pct(data.commission_cost_pct, 1)} />
            <Stat label="At or above quota" value={`${data.reps_at_or_above_quota} of ${data.reps.length}`} />
          </div>
          <Bars
            label="Quota attainment by rep"
            max={Math.max(150, ...data.reps.map((r) => r.attainment_pct))}
            items={data.reps.map((r) => ({
              key: r.name,
              label: (
                <>
                  {r.name} <span className="muted">· {money.format(r.commission)}</span>
                </>
              ),
              value: r.attainment_pct,
              display: pct(r.attainment_pct),
              tone: r.attainment_pct >= 100 ? "good" : r.attainment_pct >= 70 ? "warn" : "bad",
            }))}
          />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ NPS
interface NpsResult {
  nps: number;
  ci_low: number;
  ci_high: number;
  responses: number;
  promoters_pct: number;
  passives_pct: number;
  detractors_pct: number;
  distribution: number[];
  segments: { segment: string; responses: number; nps: number }[];
  themes: { theme: string; mentions: number; avg_score: number; detractor_share_pct: number; effect: string; examples: string[] }[];
  insights: string[];
}

const SAMPLE_NPS = `score,comment,segment
10,"Love the reporting, it saves me hours every week",Enterprise
9,Support team is fast and friendly,SMB
4,Too expensive for what we use,SMB
8,Good product but onboarding was slow,Enterprise
2,"Constant bugs in the mobile app, support never replied",SMB
10,Integrations with our CRM are great,Enterprise
6,Pricing went up again,SMB
9,Easy to use,Enterprise
7,,SMB
3,The app is slow and crashes,SMB
10,Best support we have had from a vendor,Enterprise
5,Missing features we need and price is high,SMB`;

function NpsCard() {
  const [csv, setCsv] = useState(SAMPLE_NPS);
  const { data, error, loading, run } = useTool<NpsResult>("nps_analyzer");
  const peak = data ? Math.max(1, ...data.distribution) : 1;
  return (
    <Card title="NPS & feedback themes" subtitle="Score with a confidence interval, segment split, and what drives detractors and promoters.">
      <TextForm
        id="nps-csv"
        label="Survey responses (CSV: score 0–10, comment, segment)"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Analyse feedback"
        onSubmit={() => void run({ responses: csvToToolRecords(csv, { text: ["comment", "segment"] }) })}
      />
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="verdict-row">
            <div className={`big-number ${data.nps >= 30 ? "good" : data.nps >= 0 ? "warn" : "bad"}`}>
              <span>{data.nps > 0 ? "+" : ""}{fmt(data.nps)}</span>
              <small>
                NPS · 95% CI {fmt(data.ci_low)} to {fmt(data.ci_high)}
              </small>
            </div>
            <div className="histo" role="img" aria-label={`Score distribution: ${data.distribution.map((n, i) => `${i}: ${n}`).join(", ")}`}>
              {data.distribution.map((n, i) => (
                <span key={i} className={i <= 6 ? "det" : i <= 8 ? "pas" : "pro"}>
                  <i style={{ height: `${(n / peak) * 100}%` }} />
                  <b>{i}</b>
                </span>
              ))}
            </div>
          </div>
          <div className="stats">
            <Stat label="Promoters" value={pct(data.promoters_pct)} />
            <Stat label="Passives" value={pct(data.passives_pct)} />
            <Stat label="Detractors" value={pct(data.detractors_pct)} />
            {data.segments.map((s) => (
              <Stat key={s.segment} label={`${s.segment} (${s.responses})`} value={`${s.nps > 0 ? "+" : ""}${fmt(s.nps)}`} />
            ))}
          </div>
          {data.themes.length > 0 && (
            <ul className="theme-list">
              {data.themes.map((t) => (
                <li key={t.theme}>
                  <Pill tone={t.effect === "driver of detraction" ? "bad" : t.effect === "driver of promotion" ? "good" : "neutral"}>{t.theme}</Pill>
                  <span className="small muted">
                    {t.mentions} mentions · avg {fmt(t.avg_score, 1)} · {t.effect}
                  </span>
                  {t.examples[0] && <q className="small">{t.examples[0]}</q>}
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

// ------------------------------------------------------------------ marketing budget
interface BudgetResult {
  channels: { name: string; current_spend: number; recommended_spend: number; change_pct: number; current_cpa: number; projected_cpa: number; marginal_cpa: number }[];
  current_total_spend: number;
  current_conversions: number;
  projected_conversions: number;
  uplift_vs_current_mix_pct: number;
  projected_cpa: number;
  projected_roi_pct: number | null;
  unallocated: number;
  insights: string[];
}

const SAMPLE_CHANNELS = `name,current_spend,current_conversions
Google Ads,40000,800
LinkedIn,25000,250
Meta,15000,420
Content & SEO,10000,300
Events,10000,60`;

function BudgetCard() {
  const [csv, setCsv] = useState(SAMPLE_CHANNELS);
  const [total, setTotal] = useState("100000");
  const [value, setValue] = useState("400");
  const [maxChange, setMaxChange] = useState("50");
  const { data, error, loading, run } = useTool<BudgetResult>("marketing_budget_allocator");
  return (
    <Card title="Marketing budget optimiser" subtitle="Moves spend to the channel with the cheapest next conversion, allowing for diminishing returns.">
      <TextForm
        id="mkt-csv"
        label="Channels (CSV, optional columns: diminishing_returns, min_spend, max_spend)"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Optimise budget"
        rows={5}
        onSubmit={() =>
          void run({
            channels: csvToToolRecords(csv, { text: ["name"] }),
            total_budget: Number(total),
            ...(value.trim() ? { value_per_conversion: Number(value) } : {}),
            max_change_pct: maxChange.trim() ? Number(maxChange) : null,
          })
        }
      >
        <MiniField id="mkt-total" label="Total budget" value={total} onChange={setTotal} />
        <MiniField id="mkt-value" label="Value / conversion" value={value} onChange={setValue} placeholder="optional" />
        <MiniField id="mkt-max" label="Max change per channel %" value={maxChange} onChange={setMaxChange} placeholder="no limit" />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Projected conversions" value={fmt(data.projected_conversions)} />
            <Stat label="Uplift vs same mix" value={`${data.uplift_vs_current_mix_pct >= 0 ? "+" : ""}${pct(data.uplift_vs_current_mix_pct, 1)}`} tone={data.uplift_vs_current_mix_pct > 0 ? "good" : undefined} />
            <Stat label="Blended CPA" value={money.format(data.projected_cpa)} />
            {data.projected_roi_pct != null && <Stat label="ROI" value={pct(data.projected_roi_pct)} />}
          </div>
          <figure className="chart" aria-label="Current and recommended spend by channel">
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={data.channels} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="name" {...axisProps} interval={0} />
                <YAxis tickFormatter={(v) => compact.format(v)} width={48} {...axisProps} axisLine={false} />
                <Tooltip {...tooltipProps} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="current_spend" name="Current" fill="var(--text-muted)" radius={[4, 4, 0, 0]} />
                <Bar dataKey="recommended_spend" name="Recommended" fill="var(--series-1)" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </figure>
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

export function SalesView() {
  return (
    <section className="finance" aria-label="Sales and customers">
      <header className="page-head">
        <h1>Sales & customers</h1>
        <p className="muted">
          Prioritise leads, save at-risk accounts, read retention, pay commissions and spend marketing money where it converts.
          Every card runs on sample data; paste your own CSV, or ask Jarvis in chat.
        </p>
      </header>
      <div className="card-grid">
        <LeadCard />
        <ChurnCard />
        <CohortCard />
        <NpsCard />
        <BudgetCard />
        <CommissionCard />
      </div>
    </section>
  );
}
