import { useState } from "react";
import { csvToRecords } from "../lib/csv";
import { Card, Stat, fmt } from "./toolkit";
import { ErrorLine, useTool } from "./securityKit";
import { ScoreRing } from "./CyberPanels";

const localTz = (() => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
})();

// ------------------------------------------------------------------ cron
interface CronResult {
  expression: string;
  description: string;
  timezone: string;
  next_runs: string[];
  runs_per_day_estimate: number;
  notes: string[];
}

const PRESETS: [string, string][] = [
  ["Weekdays 9:00", "0 9 * * MON-FRI"],
  ["Every 15 min", "*/15 * * * *"],
  ["1st of month", "0 8 1 * *"],
  ["Mondays 7:30", "30 7 * * MON"],
];

function CronCard() {
  const [expr, setExpr] = useState("0 9 * * MON-FRI");
  const [tz, setTz] = useState(localTz);
  const { data, error, loading, run } = useTool<CronResult>("cron_schedule");
  const fmtRun = (iso: string) =>
    new Date(iso).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: tz });
  return (
    <Card title="Schedule builder (cron)" subtitle="Plain-English meaning and the next runs, daylight-saving aware.">
      <div className="preset-row" role="group" aria-label="Presets">
        {PRESETS.map(([label, e]) => (
          <button key={e} type="button" className={`chip-btn${expr === e ? " on" : ""}`} onClick={() => setExpr(e)}>
            {label}
          </button>
        ))}
      </div>
      <form
        className="tool-form"
        onSubmit={(e) => {
          e.preventDefault();
          void run({ expression: expr, timezone: tz, count: 6 });
        }}
      >
        <div className="field">
          <label htmlFor="cron-expr">Cron expression</label>
          <input id="cron-expr" value={expr} onChange={(e) => setExpr(e.target.value)} spellCheck={false} className="mono" />
        </div>
        <div className="field">
          <label htmlFor="cron-tz">Time zone</label>
          <input id="cron-tz" value={tz} onChange={(e) => setTz(e.target.value)} />
        </div>
        <div className="form-actions">
          <button className="btn primary" disabled={loading}>
            {loading ? "Checking…" : "Explain schedule"}
          </button>
        </div>
      </form>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <p className="cron-desc">{data.description}</p>
          <ol className="run-list small">
            {data.next_runs.map((r) => (
              <li key={r}>
                <time dateTime={r}>{fmtRun(r)}</time>
              </li>
            ))}
          </ol>
          <p className="small muted">About {fmt(data.runs_per_day_estimate, 2)} runs per day.</p>
          {data.notes.map((n) => (
            <p key={n} className="small">
              {n}
            </p>
          ))}
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ data profiler
interface ProfileResult {
  rows: number;
  columns: number;
  duplicate_rows: number;
  quality_score: number;
  column_profiles: { name: string; inferred_type: string; missing_pct: number; unique: number; issues: string[]; mean?: number | null }[];
  suggestions: string[];
}

const SAMPLE_CSV = `customer_id,name,signup_date,plan,mrr,active
1001,Acme Ltd ,2026-01-04,Pro,490,yes
1002,acme ltd,2026-01-09,Pro,490,yes
1003,Globex,04/02/2026,Starter,49,no
1004,Initech,2026-02-11,,99,yes
1005,Umbrella,2026-02-15,Enterprise,24000,yes
1005,Umbrella,2026-02-15,Enterprise,24000,yes
1006,Hooli,2026-03-01,Starter,n/a,yes`;

function ProfilerCard() {
  const [text, setText] = useState(SAMPLE_CSV);
  const { data, error, loading, run } = useTool<ProfileResult>("data_profiler");
  return (
    <Card title="Data quality profiler" subtitle="Check a CSV export before importing it into your CRM, ERP or BI tool.">
      <form
        className="stack-form"
        onSubmit={(e) => {
          e.preventDefault();
          void run({ csv_text: text });
        }}
      >
        <label className="small" htmlFor="prof-csv">
          CSV with a header row
        </label>
        <textarea id="prof-csv" rows={6} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} className="mono" />
        <div className="form-actions">
          <button className="btn primary" disabled={loading || !text.trim()}>
            {loading ? "Profiling…" : "Profile data"}
          </button>
        </div>
      </form>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="verdict-row">
            <ScoreRing score={data.quality_score} label="Data quality score" />
            <div className="stats compact-stats">
              <Stat label="Rows" value={fmt(data.rows)} />
              <Stat label="Columns" value={fmt(data.columns)} />
              <Stat label="Duplicates" value={fmt(data.duplicate_rows)} />
            </div>
          </div>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th scope="col">Column</th>
                  <th scope="col">Type</th>
                  <th scope="col">Missing</th>
                  <th scope="col">Unique</th>
                  <th scope="col">Issues</th>
                </tr>
              </thead>
              <tbody>
                {data.column_profiles.map((c) => (
                  <tr key={c.name}>
                    <td>
                      <code>{c.name}</code>
                    </td>
                    <td>{c.inferred_type}</td>
                    <td>{fmt(c.missing_pct, 0)}%</td>
                    <td>{fmt(c.unique)}</td>
                    <td className="small">{c.issues.join(" ") || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <ul className="notes">
            {data.suggestions.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ document extractor
interface ExtractResult {
  emails: string[];
  phones: string[];
  urls: string[];
  amounts: { raw: string; currency: string | null; value: number }[];
  dates: string[];
  percentages: string[];
  reference_numbers: string[];
  ibans: string[];
  card_numbers_masked: string[];
  pii_count: number;
  redacted_text: string | null;
}

const SAMPLE_DOC = `Hi Priya, please find invoice INV-2026-0412 for $18,450.00 (incl. 18% GST), due 15 January 2027.
PO 88231 covers the first milestone; the balance of EUR 4,200 follows on 2027-02-28.
Remit to IBAN GB82 WEST 1234 5698 7654 32. Questions: +44 20 7946 0958 or ap@northwind-traders.com.
Portal: https://pay.northwind-traders.com/inv/0412`;

function ExtractorCard() {
  const [text, setText] = useState(SAMPLE_DOC);
  const [redact, setRedact] = useState(true);
  const { data, error, loading, run } = useTool<ExtractResult>("document_extractor");
  const groups: [string, string[]][] = data
    ? [
        ["Amounts", data.amounts.map((a) => `${a.currency ?? ""} ${a.value.toLocaleString()}`.trim())],
        ["Dates", data.dates],
        ["References", data.reference_numbers],
        ["Emails", data.emails],
        ["Phones", data.phones],
        ["IBANs", data.ibans],
        ["Cards (masked)", data.card_numbers_masked],
        ["Links", data.urls],
        ["Percentages", data.percentages],
      ]
    : [];
  return (
    <Card title="Document extractor & PII redaction" subtitle="Turn invoices, emails and contracts into fields, and mask personal data before sharing.">
      <form
        className="stack-form"
        onSubmit={(e) => {
          e.preventDefault();
          void run({ text, redact });
        }}
      >
        <label className="small" htmlFor="ext-text">
          Text
        </label>
        <textarea id="ext-text" rows={5} value={text} onChange={(e) => setText(e.target.value)} />
        <div className="form-actions">
          <label className="small">
            <input type="checkbox" checked={redact} onChange={(e) => setRedact(e.target.checked)} /> Also produce a redacted copy
          </label>
          <button className="btn primary" disabled={loading || !text.trim()}>
            {loading ? "Extracting…" : "Extract"}
          </button>
        </div>
      </form>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <dl className="entity-grid">
            {groups
              .filter(([, items]) => items.length)
              .map(([label, items]) => (
                <div key={label}>
                  <dt className="small muted">{label}</dt>
                  <dd>
                    {items.map((i) => (
                      <span key={i} className="entity-chip">
                        {i}
                      </span>
                    ))}
                  </dd>
                </div>
              ))}
          </dl>
          <p className="small">
            {data.pii_count} personal-data item{data.pii_count === 1 ? "" : "s"} found.
          </p>
          {data.redacted_text && <pre className="redacted">{data.redacted_text}</pre>}
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ rules engine
interface RulesResult {
  rule_hits: { rule: string; action: string; matched: number; record_ids: string[] }[];
  routing: { record: string; rule: string | null; action: string }[];
  unmatched: number;
  action_counts: Record<string, number>;
}

const SAMPLE_RECORDS = `id,amount,department,country,vendor
EXP-101,12500,Sales,US,Delta Airlines
EXP-102,380,IT,US,Dropbox
EXP-103,6400,Marketing,DE,Muster GmbH
EXP-104,95,Ops,US,Staples
EXP-105,22000,IT,IN,Infra Pvt Ltd`;

const SAMPLE_RULES = JSON.stringify(
  [
    { name: "Large spend", conditions: [{ field: "amount", op: "gt", value: 10000 }], action: "CFO approval" },
    { name: "Mid spend", conditions: [{ field: "amount", op: "gte", value: 5000 }], action: "Department head approval" },
    { name: "Cross-border", match: "any", conditions: [{ field: "country", op: "not_in", value: ["US"] }], action: "Tax review" },
  ],
  null,
  2,
);

function RulesCard() {
  const [records, setRecords] = useState(SAMPLE_RECORDS);
  const [rules, setRules] = useState(SAMPLE_RULES);
  const [parseError, setParseError] = useState<string | null>(null);
  const { data, error, loading, run } = useTool<RulesResult>("rules_engine");
  const max = data ? Math.max(1, ...Object.values(data.action_counts)) : 1;
  return (
    <Card title="Approval & routing rules" subtitle="If-this-then-that rules over expenses, leads or tickets. First matching rule wins.">
      <form
        className="stack-form"
        onSubmit={(e) => {
          e.preventDefault();
          setParseError(null);
          let parsed: unknown;
          try {
            parsed = JSON.parse(rules);
          } catch {
            setParseError("Rules must be valid JSON.");
            return;
          }
          const header = records.trim().split(/\r?\n/)[0]?.split(",")[0]?.trim();
          void run({ records: csvToRecords(records), rules: parsed, id_field: header || undefined, default_action: "Auto-approve" });
        }}
      >
        <div className="two-col">
          <div>
            <label className="small" htmlFor="rules-records">
              Records (CSV)
            </label>
            <textarea id="rules-records" rows={8} value={records} onChange={(e) => setRecords(e.target.value)} spellCheck={false} className="mono" />
          </div>
          <div>
            <label className="small" htmlFor="rules-json">
              Rules (JSON: field, op, value)
            </label>
            <textarea id="rules-json" rows={8} value={rules} onChange={(e) => setRules(e.target.value)} spellCheck={false} className="mono" />
          </div>
        </div>
        <div className="form-actions">
          <button className="btn primary" disabled={loading}>
            {loading ? "Running…" : "Run rules"}
          </button>
          <span className="small muted">Operators: eq, ne, gt, gte, lt, lte, contains, in, not_in, exists, missing</span>
        </div>
      </form>
      <ErrorLine error={parseError ?? error} />
      {data && (
        <div className="result">
          <ul className="action-bars">
            {Object.entries(data.action_counts).map(([action, n]) => (
              <li key={action}>
                <span className="small">{action}</span>
                <span className="bar" style={{ width: `${(n / max) * 100}%` }}>
                  {n}
                </span>
              </li>
            ))}
          </ul>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th scope="col">Record</th>
                  <th scope="col">Matched rule</th>
                  <th scope="col">Action</th>
                </tr>
              </thead>
              <tbody>
                {data.routing.map((r) => (
                  <tr key={r.record}>
                    <td>
                      <code>{r.record}</code>
                    </td>
                    <td>{r.rule ?? "—"}</td>
                    <td>{r.action}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Card>
  );
}

export function AutomationView() {
  return (
    <section className="finance" aria-label="Automation">
      <header className="page-head">
        <h1>Automation</h1>
        <p className="muted">
          Schedules, data clean-up, document extraction and approval routing. Ask Jarvis in chat to run any of these on your own
          data.
        </p>
      </header>
      <div className="card-grid">
        <RulesCard />
        <ExtractorCard />
        <ProfilerCard />
        <CronCard />
      </div>
    </section>
  );
}
