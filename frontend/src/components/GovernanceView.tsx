import { useState } from "react";
import { csvToToolRecords } from "../lib/records";
import { Card, Stat, fmt, money, useToolForm } from "./toolkit";
import { ErrorLine, Findings, Grade, useTool, type Finding } from "./securityKit";
import { Bars, Insights, MiniField, Pill, TextForm, pct } from "./bizKit";
import { Table, isoDay, statusTone } from "./opsKit";

// ------------------------------------------------------------------ feature prioritizer
interface FeatureResult {
  method: string;
  features: { rank: number; name: string; rice: number; wsjf: number | null; effort: number; label: string; quarter: number | null; note: string | null }[];
  quarter_load: number[];
  backlog: string[];
  insights: string[];
}

const SAMPLE_FEATURES = `name,reach,impact,confidence_pct,effort,depends_on
SSO / SAML,400,3,90,6,
Usage-based billing,1500,2,60,10,
Mobile app,5000,1,50,24,
Onboarding checklist,3000,1,80,2,
Public API,800,2,70,8,
Zapier integration,1200,1,80,3,Public API
Dark mode,4000,0.25,100,2,`;

const LABEL_TONE: Record<string, "good" | "warn" | "bad" | "neutral"> = { "quick win": "good", "big bet": "neutral", "fill-in": "warn", "money pit": "bad" };

function FeatureCard() {
  const [csv, setCsv] = useState(SAMPLE_FEATURES);
  const [cap, setCap] = useState("16");
  const [quarters, setQuarters] = useState("2");
  const { data, error, loading, run } = useTool<FeatureResult>("feature_prioritizer");
  return (
    <Card title="Feature prioritizer" subtitle="RICE scores, quick wins vs money pits, and a capacity-aware quarter plan that respects dependencies.">
      <TextForm
        id="feat-csv"
        label="Features (CSV): name, reach, impact (0.25-3), confidence_pct, effort (person-weeks), depends_on (a;b)"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Prioritise"
        onSubmit={() => {
          const args: Record<string, unknown> = { features: csvToToolRecords(csv, { text: ["name"], list: ["depends_on"] }), quarters: Number(quarters) };
          if (cap.trim()) args.capacity_per_quarter = Number(cap);
          void run(args);
        }}
      >
        <MiniField id="feat-cap" label="Person-weeks / quarter" value={cap} onChange={setCap} placeholder="optional" />
        <MiniField id="feat-q" label="Quarters" value={quarters} onChange={setQuarters} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <Table
            label="Ranked backlog"
            head={["#", "Feature", "RICE", "Effort", "Type", "Quarter"]}
            rows={data.features.map((f) => [
              f.rank,
              f.note ? (
                <span title={f.note}>
                  {f.name} <span className="muted">ⓘ</span>
                </span>
              ) : (
                f.name
              ),
              fmt(f.rice, 1),
              fmt(f.effort, 1),
              <Pill tone={LABEL_TONE[f.label] ?? "neutral"}>{f.label}</Pill>,
              f.quarter ? `Q${f.quarter}` : "backlog",
            ])}
          />
          {data.quarter_load.length > 0 && (
            <Bars label="Planned load per quarter" items={data.quarter_load.map((l, i) => ({ key: String(i), label: `Q${i + 1}`, value: l, display: `${fmt(l, 1)} / ${cap} pw` }))} max={Number(cap) || undefined} />
          )}
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ ticket triage
interface TriageResult {
  tickets: { id: string; category: string; queue: string; priority: string; sentiment: string; churn_risk: boolean; reasons: string[]; sla_status: string | null; suggested_reply: string }[];
  by_category: { category: string; tickets: number; share_pct: number }[];
  by_priority: Record<string, number>;
  breached: number;
  at_risk: number;
  insights: string[];
}

const hoursAgo = (h: number) => new Date(Date.now() - h * 3600_000).toISOString().slice(0, 16);

const sampleTickets = () => `id,subject,body,customer_tier,created_at
T-311,Dashboard down for all users,"Nothing loads since 9am, this is URGENT for our whole team!!!",enterprise,${hoursAgo(3)}
T-312,Charged twice,"We were charged twice this month. Unacceptable, please refund or we will cancel.",business,${hoursAgo(9)}
T-313,How do I export reports?,"How do I export the monthly report to CSV? Thanks!",free,${hoursAgo(2)}
T-314,Can't log in,"Password reset email never arrives, locked out",standard,${hoursAgo(30)}
T-315,Feature request,"It would be great to have a dark mode",standard,${hoursAgo(50)}
T-316,Export button broken,"The export button is broken again, still not working after the update",business,${hoursAgo(20)}`;

const PRI_TONE: Record<string, "good" | "warn" | "bad" | "neutral"> = { urgent: "bad", high: "warn", normal: "neutral", low: "good" };

function TriageCard() {
  const [csv, setCsv] = useState(sampleTickets);
  const { data, error, loading, run } = useTool<TriageResult>("ticket_triage");
  return (
    <Card title="Support ticket triage" subtitle="Category, queue and priority from text, tier and age; SLA breach risk, churn flags and a suggested first reply.">
      <TextForm
        id="tri-csv"
        label="Tickets (CSV): id, subject, body, customer_tier (enterprise/business/standard/free), created_at"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Triage tickets"
        onSubmit={() => void run({ tickets: csvToToolRecords(csv, { text: ["id", "subject", "body", "customer_tier", "created_at"] }) })}
      />
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Urgent" value={fmt(data.by_priority.urgent ?? 0)} tone={data.by_priority.urgent ? "bad" : "good"} />
            <Stat label="High" value={fmt(data.by_priority.high ?? 0)} />
            <Stat label="SLA breached" value={fmt(data.breached)} tone={data.breached ? "bad" : "good"} />
            <Stat label="SLA at risk" value={fmt(data.at_risk)} />
          </div>
          <Table
            label="Triage queue"
            tall
            head={["Ticket", "Priority", "Category → queue", "SLA", "Why"]}
            rows={data.tickets.map((t) => [
              <>
                {t.id} {t.churn_risk && <Pill tone="bad">churn</Pill>}
              </>,
              <Pill tone={PRI_TONE[t.priority]}>{t.priority}</Pill>,
              `${t.category} → ${t.queue}`,
              t.sla_status ? <Pill tone={statusTone(t.sla_status)}>{t.sla_status}</Pill> : "—",
              <span className="small" title={t.suggested_reply}>
                {t.reasons.join("; ")}
              </span>,
            ])}
          />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ deal desk quote
interface QuoteResult {
  lines: { product: string; quantity: number; effective_discount_pct: number; net_unit_price: number; contract_value: number; margin_pct: number | null }[];
  list_value: number;
  discount_value: number;
  blended_discount_pct: number;
  arr: number;
  first_year_value: number;
  total_contract_value: number;
  tax: number;
  total_with_tax: number;
  gross_margin_pct: number | null;
  schedule: { year: number; months: number; total: number }[];
  approval_required: string;
  approval_reasons: string[];
  give_gets: string[];
  insights: string[];
}

const SAMPLE_QUOTE = `product,list_price,quantity,discount_pct,unit_cost,billing
Platform seats,60,120,15,9,recurring
Analytics add-on,20,120,25,3,recurring
Premium support,1500,1,0,400,recurring
Onboarding package,8000,1,50,3000,one_time`;

function QuoteCard() {
  const [csv, setCsv] = useState(SAMPLE_QUOTE);
  const [term, setTerm] = useState("24");
  const [uplift, setUplift] = useState("5");
  const [floor, setFloor] = useState("70");
  const { data, error, loading, run } = useTool<QuoteResult>("deal_desk_quote");
  return (
    <Card title="Deal desk quote" subtitle="Price a B2B deal: discounts, multi-year schedule, ARR and TCV, margin floor, required approver and give-gets.">
      <TextForm
        id="q-csv"
        label="Lines (CSV): product, list_price (per month if recurring), quantity, discount_pct, unit_cost, billing (recurring/one_time)"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Price quote"
        onSubmit={() => {
          const args: Record<string, unknown> = {
            lines: csvToToolRecords(csv, { text: ["product", "billing"] }),
            term_months: Number(term),
            annual_uplift_pct: Number(uplift),
            volume_tiers: [
              { min_quantity: 50, discount_pct: 5 },
              { min_quantity: 100, discount_pct: 10 },
            ],
          };
          if (floor.trim()) args.min_margin_pct = Number(floor);
          void run(args);
        }}
      >
        <MiniField id="q-term" label="Term (months)" value={term} onChange={setTerm} />
        <MiniField id="q-uplift" label="Annual uplift %" value={uplift} onChange={setUplift} />
        <MiniField id="q-floor" label="Margin floor %" value={floor} onChange={setFloor} placeholder="optional" />
      </TextForm>
      <p className="small muted">Volume tiers applied: 5% from 50 units, 10% from 100.</p>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="ARR" value={money.format(data.arr)} />
            <Stat label="Total contract value" value={money.format(data.total_contract_value)} />
            <Stat label="Blended discount" value={pct(data.blended_discount_pct, 1)} tone={data.blended_discount_pct > 30 ? "bad" : data.blended_discount_pct > 20 ? "warn" : "good"} />
            {data.gross_margin_pct != null && <Stat label="Gross margin" value={pct(data.gross_margin_pct, 1)} />}
          </div>
          <p>
            Approval: <Pill tone={/CFO|deal desk/i.test(data.approval_required) ? "bad" : "warn"}>{data.approval_required}</Pill>{" "}
            <span className="small muted">{data.approval_reasons.join(" ")}</span>
          </p>
          <Table
            label="Quote lines"
            head={["Line", "Qty", "Discount", "Net unit", "Contract value"]}
            rows={data.lines.map((l) => [l.product, fmt(l.quantity), pct(l.effective_discount_pct, 1), fmt(l.net_unit_price, 2), money.format(l.contract_value)])}
          />
          <Bars label="Billing by contract year" items={data.schedule.map((y) => ({ key: String(y.year), label: `Year ${y.year} (${y.months} mo)`, value: y.total, display: money.format(y.total) }))} />
          {data.give_gets.length > 0 && (
            <>
              <h3 className="small">Give-gets for the discount</h3>
              <Insights items={data.give_gets} />
            </>
          )}
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ privacy data map
interface PrivacyResult {
  score: number;
  grade: string;
  findings: Finding[];
  activities: { name: string; risk: string; sensitive: boolean; findings: number }[];
  processors: string[];
  countries: string[];
  dpia_recommended: string[];
  insights: string[];
}

const SAMPLE_ROPA = `name,data_categories,data_subjects,purpose,lawful_basis,retention_days,processors,processor_agreements,transfer_countries,encrypted,records
Customer accounts,name;email;phone,customers,Provide the service,contract,1095,AWS;Stripe,yes,Ireland;Germany,yes,40000
Newsletter,email,customers,Marketing emails,consent,,Mailchimp,no,United States,yes,25000
Health questionnaire,health;name;email,patients,Personalised plans,legitimate_interests,,Typeform,,United States,,30000
Payroll,name;bank account;salary;government id,employees,Pay staff,legal_obligation,2555,Deel,yes,India,yes,60`;

function PrivacyCard() {
  const [csv, setCsv] = useState(SAMPLE_ROPA);
  const [law, setLaw] = useState("eu_gdpr");
  const { data, error, loading, run } = useTool<PrivacyResult>("privacy_data_map");
  return (
    <Card title="Privacy data map (GDPR / DPDP)" subtitle="Review your record of processing: lawful basis, sensitive data, retention, processors, transfers and DPIAs. Not legal advice.">
      <TextForm
        id="pr-csv"
        label="Activities (CSV): name, data_categories (a;b), data_subjects, purpose, lawful_basis, retention_days, processors (a;b), processor_agreements (yes/no), transfer_countries (a;b), encrypted (yes/no), records"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Review privacy"
        onSubmit={() =>
          void run({
            jurisdiction: law,
            activities: csvToToolRecords(csv, {
              text: ["name", "data_subjects", "purpose", "lawful_basis"],
              list: ["data_categories", "processors", "transfer_countries"],
              bool: ["processor_agreements", "encrypted"],
            }),
          })
        }
      >
        <MiniField
          id="pr-law"
          label="Law"
          value={law}
          onChange={setLaw}
          options={[
            ["eu_gdpr", "EU GDPR"],
            ["uk_gdpr", "UK GDPR"],
            ["india_dpdp", "India DPDP Act"],
            ["other", "Other"],
          ]}
        />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="verdict-row">
            <Grade grade={data.grade} score={data.score} />
            <div className="stats compact-stats">
              <Stat label="Activities" value={fmt(data.activities.length)} />
              <Stat label="High-risk activities" value={fmt(data.activities.filter((a) => a.risk === "high").length)} />
              <Stat label="DPIA recommended" value={fmt(data.dpia_recommended.length)} />
            </div>
          </div>
          <Findings findings={data.findings} />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ risk register
interface RiskResult {
  risks: { id: string; title: string; inherent: number; residual: number; rating: string; above_appetite: boolean; expected_annual_loss: number | null; owner: string | null; review_overdue: boolean; actions: string[] }[];
  heatmap: { likelihood: number; impact: number; count: number; ids: string[] }[];
  above_appetite: number;
  total_expected_loss: number;
  insights: string[];
}

const sampleRisks = () => `id,title,category,likelihood,impact,control_effectiveness_pct,owner,last_reviewed,loss_if_occurs
R-01,Largest customer churns,Commercial,3,5,20,CEO,${isoDay(-30)},900000
R-02,Ransomware outage,Cyber,3,4,50,CTO,${isoDay(-200)},400000
R-03,Key engineer leaves,People,4,3,30,,,150000
R-04,Payment processor freeze,Financial,2,4,40,CFO,${isoDay(-20)},250000
R-05,Data protection fine,Compliance,2,5,60,DPO,${isoDay(-60)},500000
R-06,Office flood,Operational,1,2,50,Office manager,${isoDay(-400)},20000`;

function RiskCard() {
  const [csv, setCsv] = useState(sampleRisks);
  const [appetite, setAppetite] = useState("9");
  const { data, error, loading, run } = useTool<RiskResult>("risk_register");
  const cell = (l: number, i: number) => data?.heatmap.find((c) => c.likelihood === l && c.impact === i);
  return (
    <Card title="Risk register" subtitle="Inherent and residual scores on a 5×5 matrix, appetite breaches, expected annual loss and stale reviews.">
      <TextForm
        id="rk-csv"
        label="Risks (CSV): id, title, category, likelihood (1-5), impact (1-5), control_effectiveness_pct, owner, last_reviewed, loss_if_occurs"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Assess risks"
        onSubmit={() => void run({ risks: csvToToolRecords(csv, { text: ["id", "title", "category", "owner", "last_reviewed"] }), appetite: Number(appetite) })}
      >
        <MiniField id="rk-app" label="Appetite (max residual)" value={appetite} onChange={setAppetite} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Above appetite" value={fmt(data.above_appetite)} tone={data.above_appetite ? "bad" : "good"} />
            <Stat label="Expected annual loss" value={money.format(data.total_expected_loss)} />
          </div>
          <div className="table-scroll">
            <table className="heatmap" aria-label="Inherent risk heat map: likelihood by impact">
              <thead>
                <tr>
                  <th scope="col">L \ I</th>
                  {[1, 2, 3, 4, 5].map((i) => (
                    <th scope="col" key={i}>
                      {i}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {[5, 4, 3, 2, 1].map((l) => (
                  <tr key={l}>
                    <th scope="row">{l}</th>
                    {[1, 2, 3, 4, 5].map((i) => {
                      const c = cell(l, i);
                      const sev = l * i;
                      const color = sev >= 17 ? "var(--bad)" : sev >= 10 ? "var(--series-2)" : sev >= 5 ? "var(--series-4)" : "var(--series-3)";
                      return (
                        <td key={i} title={c?.ids.join(", ")} className={c?.count ? "hot" : undefined} style={{ background: `color-mix(in srgb, ${color} ${c?.count ? 80 : 18}%, var(--surface))` }}>
                          {c?.count ? c.ids.join(" ") : ""}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Table
            label="Risks by residual score"
            head={["Risk", "Inherent", "Residual", "Rating", "Expected loss"]}
            rows={data.risks.map((r) => [`${r.id} ${r.title}`, r.inherent, fmt(r.residual, 1), <Pill tone={statusTone(r.rating)}>{r.rating}</Pill>, r.expected_annual_loss == null ? "—" : money.format(r.expected_annual_loss)])}
          />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ process mining
interface ProcessResult {
  cases: number;
  variants_total: number;
  variants: { path: string[]; cases: number; share_pct: number; avg_hours: number }[];
  median_cycle_hours: number;
  p90_cycle_hours: number;
  bottleneck: { source: string; target: string; count: number; avg_wait_hours: number; total_wait_hours: number } | null;
  transitions: { source: string; target: string; count: number; avg_wait_hours: number; total_wait_hours: number }[];
  rework_rate_pct: number;
  insights: string[];
}

const sampleLog = () => {
  const base = Date.now() - 20 * 86400_000;
  const at = (d: number, h: number) => new Date(base + d * 86400_000 + h * 3600_000).toISOString().slice(0, 16);
  const rows = ["case_id,activity,timestamp,resource"];
  const plans: [string, [string, number, string][]][] = [
    ["PO-1", [["Request", 0, "Ana"], ["Approve", 4, "Raj"], ["Order", 6, "Ops"], ["Receive", 72, "Store"], ["Pay", 120, "Finance"]]],
    ["PO-2", [["Request", 0, "Ben"], ["Approve", 30, "Raj"], ["Order", 33, "Ops"], ["Receive", 96, "Store"], ["Pay", 200, "Finance"]]],
    ["PO-3", [["Request", 0, "Ana"], ["Approve", 50, "Raj"], ["Request", 52, "Ana"], ["Approve", 70, "Raj"], ["Order", 71, "Ops"], ["Receive", 140, "Store"], ["Pay", 190, "Finance"]]],
    ["PO-4", [["Request", 0, "Cy"], ["Approve", 3, "Raj"], ["Order", 5, "Ops"], ["Receive", 60, "Store"], ["Pay", 170, "Finance"]]],
    ["PO-5", [["Request", 0, "Ben"], ["Approve", 26, "Raj"], ["Order", 27, "Ops"], ["Pay", 30, "Finance"], ["Receive", 90, "Store"]]],
  ];
  plans.forEach(([id, steps], k) => steps.forEach(([act, h, who]) => rows.push(`${id},${act},${at(k * 2, h)},${who}`)));
  return rows.join("\n");
};

function ProcessCard() {
  const [csv, setCsv] = useState(sampleLog);
  const { data, error, loading, run } = useTool<ProcessResult>("process_mining");
  return (
    <Card title="Process mining" subtitle="Feed an event log to see the real paths, cycle times, the slowest hand-off and rework loops.">
      <TextForm
        id="pm-csv"
        label="Event log (CSV): case_id, activity, timestamp, resource"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Mine process"
        onSubmit={() => void run({ events: csvToToolRecords(csv, { text: ["case_id", "activity", "timestamp", "resource"] }) })}
      />
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Cases" value={fmt(data.cases)} />
            <Stat label="Median cycle" value={`${fmt(data.median_cycle_hours, 1)} h`} />
            <Stat label="Slowest 10% over" value={`${fmt(data.p90_cycle_hours, 1)} h`} />
            <Stat label="Rework" value={pct(data.rework_rate_pct)} tone={data.rework_rate_pct > 15 ? "warn" : "good"} />
          </div>
          {data.bottleneck && (
            <p>
              <Pill tone="bad">Bottleneck</Pill> {data.bottleneck.source} → {data.bottleneck.target}: avg {fmt(data.bottleneck.avg_wait_hours, 1)} h wait over {data.bottleneck.count} hand-offs
            </p>
          )}
          <Bars label="Process variants" items={data.variants.map((v, i) => ({ key: String(i), label: v.path.join(" → "), value: v.cases, display: `${v.cases} · ${pct(v.share_pct)} · ${fmt(v.avg_hours, 0)} h` }))} />
          <Table
            label="Hand-offs by total waiting time"
            head={["From → to", "Count", "Avg wait (h)", "Total (h)"]}
            rows={data.transitions.slice(0, 8).map((t) => [`${t.source} → ${t.target}`, t.count, fmt(t.avg_wait_hours, 1), fmt(t.total_wait_hours, 0)])}
          />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ business health
interface HealthResult {
  score: number;
  grade: string;
  metrics: { metric: string; label: string; value: number; score: number; status: string; benchmark: string }[];
  dimensions: { dimension: string; score: number }[];
  red_flags: string[];
  actions: string[];
  investor_update: string;
  insights: string[];
}

function HealthCard() {
  const [copied, setCopied] = useState(false);
  const { form, result } = useToolForm<HealthResult>("business_health_score", [
    { name: "company_name", label: "Company", initial: "Acme Analytics", kind: "text" },
    { name: "period", label: "Period", initial: "Q4 2026", kind: "text" },
    { name: "stage", label: "Stage", initial: "series_a", options: ["pre_seed", "seed", "series_a", "series_b", "growth"] },
    { name: "business_model", label: "Model", initial: "saas", options: ["saas", "marketplace", "ecommerce", "services"] },
    { name: "revenue_growth_pct", label: "Revenue growth YoY", initial: 110, suffix: "%", optional: true },
    { name: "gross_margin_pct", label: "Gross margin", initial: 74, suffix: "%", optional: true },
    { name: "burn_multiple", label: "Burn multiple", initial: 1.8, suffix: "×", optional: true },
    { name: "cac_payback_months", label: "CAC payback", initial: 16, suffix: "mo", optional: true },
    { name: "net_revenue_retention_pct", label: "Net revenue retention", initial: 108, suffix: "%", optional: true },
    { name: "monthly_churn_pct", label: "Monthly logo churn", initial: 1.6, suffix: "%", optional: true },
    { name: "runway_months", label: "Runway", initial: 14, suffix: "mo", optional: true },
    { name: "ebitda_margin_pct", label: "EBITDA margin", initial: -35, suffix: "%", optional: true },
  ]);
  return (
    <Card title="Business health score & investor update" subtitle="Stage-aware benchmarks, a composite grade, red flags with actions, and an investor update draft.">
      {form}
      {result && (
        <div className="result">
          <div className="verdict-row">
            <Grade grade={result.grade} score={result.score} />
            <div className="stats compact-stats">
              {result.dimensions.map((d) => (
                <Stat key={d.dimension} label={d.dimension} value={`${d.score}/100`} tone={d.score >= 75 ? "good" : d.score >= 45 ? "warn" : "bad"} />
              ))}
            </div>
          </div>
          <Bars label="Score by metric" max={100} items={result.metrics.map((m) => ({ key: m.metric, label: m.label, value: m.score, display: `${m.score} · ${fmt(m.value, 1)}`, tone: statusTone(m.status) }))} />
          {result.actions.length > 0 && (
            <>
              <h3 className="small">Do next</h3>
              <Insights items={result.actions} />
            </>
          )}
          <details className="small">
            <summary>Investor update draft (Markdown)</summary>
            <pre className="mono update-draft">{result.investor_update}</pre>
            <button
              type="button"
              className="btn"
              onClick={() => {
                void navigator.clipboard?.writeText(result.investor_update).then(() => setCopied(true));
              }}
            >
              {copied ? "Copied" : "Copy"}
            </button>
          </details>
          <Insights items={result.insights} />
        </div>
      )}
    </Card>
  );
}

export function GovernanceView() {
  return (
    <section className="finance" aria-label="Product and governance">
      <header className="page-head">
        <h1>Product & governance</h1>
        <p className="muted">
          Prioritise the roadmap, triage support, price deals, check privacy compliance, keep a risk register, find process bottlenecks and
          grade company health. Every card runs on sample data; paste your own CSV, or ask Jarvis in chat.
        </p>
      </header>
      <div className="card-grid">
        <HealthCard />
        <FeatureCard />
        <TriageCard />
        <QuoteCard />
        <PrivacyCard />
        <RiskCard />
        <ProcessCard />
      </div>
    </section>
  );
}
