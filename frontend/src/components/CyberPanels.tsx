import { useState } from "react";
import { Stat, fmt, money } from "./toolkit";
import { ErrorLine, Findings, Panel, useTool, type Finding } from "./securityKit";

// ------------------------------------------------------------------ phishing analyzer
interface PhishingResult {
  verdict: "likely phishing" | "suspicious" | "no strong indicators";
  risk_score: number;
  from_address: string | null;
  reply_to: string | null;
  subject: string | null;
  links: { text: string; url: string; domain: string; flags: string[] }[];
  attachments: string[];
  findings: Finding[];
  recommended_actions: string[];
  note: string;
}

const SAMPLE_EMAIL = `From: "Accounts" <billing@acme-payments.co>
Reply-To: ceo.office@gmail.com
Subject: URGENT: updated banking details for overdue invoice
Authentication-Results: mx.acme.com; spf=fail; dkim=none; dmarc=fail

Please process the wire transfer today to our new bank account.
Portal: http://185.22.1.9/login`;

export function RiskMeter({ score, label }: { score: number; label: string }) {
  const tone = score >= 50 ? "bad" : score >= 20 ? "warn" : "good";
  return (
    <div className={`risk-meter ${tone}`} role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={score} aria-label={label}>
      <div className="risk-track">
        <span style={{ width: `${Math.max(score, 2)}%` }} />
      </div>
      <span className="risk-num">{score}/100</span>
    </div>
  );
}

export function PhishingPanel() {
  const [raw, setRaw] = useState("");
  const [domains, setDomains] = useState("");
  const { data, error, loading, run } = useTool<PhishingResult>("phishing_analyzer");
  const tone = data?.verdict === "likely phishing" ? "bad" : data?.verdict === "suspicious" ? "warn" : "good";
  return (
    <Panel title="Phishing & invoice-fraud analyzer" tier="Offline · links never opened">
      <p className="muted small">
        Paste a suspicious email, ideally its full source (“Show original” in Gmail, “View source” in Outlook). Jarvis checks
        SPF/DKIM/DMARC results, reply-to tricks, look-alike senders, disguised links, risky attachments and payment-change
        language.
      </p>
      <form
        className="stack-form"
        onSubmit={(e) => {
          e.preventDefault();
          void run({
            raw_email: raw,
            protected_domains: domains.split(/[,\s]+/).filter(Boolean),
          });
        }}
      >
        <label className="small" htmlFor="phish-raw">
          Email source or text
        </label>
        <textarea id="phish-raw" rows={7} value={raw} onChange={(e) => setRaw(e.target.value)} placeholder="From: …" spellCheck={false} />
        <label className="small" htmlFor="phish-domains">
          Your company domains (optional, to catch look-alikes)
        </label>
        <input id="phish-domains" value={domains} onChange={(e) => setDomains(e.target.value)} placeholder="acme.com" />
        <div className="form-actions">
          <button className="btn primary" disabled={loading || raw.trim().length < 10}>
            {loading ? "Analysing…" : "Analyse email"}
          </button>
          <button type="button" className="link-btn small" onClick={() => setRaw(SAMPLE_EMAIL)}>
            Load a sample
          </button>
        </div>
      </form>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="verdict-row">
            <span className={`status ${tone}`}>
              <span className="status-icon" aria-hidden="true">
                {tone === "good" ? "✓" : tone === "warn" ? "!" : "✕"}
              </span>
              {data.verdict}
            </span>
            <RiskMeter score={data.risk_score} label="Phishing risk score" />
          </div>
          {(data.from_address || data.reply_to) && (
            <dl className="kv small">
              {data.from_address && (
                <div>
                  <dt>From</dt>
                  <dd>{data.from_address}</dd>
                </div>
              )}
              {data.reply_to && (
                <div>
                  <dt>Reply-To</dt>
                  <dd>{data.reply_to}</dd>
                </div>
              )}
            </dl>
          )}
          {data.findings.length > 0 && <Findings findings={data.findings} />}
          {data.links.some((l) => l.flags.length) && (
            <ul className="link-flags small">
              {data.links
                .filter((l) => l.flags.length)
                .map((l, i) => (
                  <li key={i}>
                    <code>{l.domain}</code> {l.flags.join(" · ")}
                  </li>
                ))}
            </ul>
          )}
          <ul className="notes">
            {data.recommended_actions.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
          <p className="muted small">{data.note}</p>
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ look-alike domains
interface LookalikeResult {
  domain: string;
  variants_checked: number;
  registered: { domain: string; technique: string; has_mail_server: boolean; resolves: boolean; risk: "high" | "medium" | "low" }[];
  findings: Finding[];
  recommendations: string[];
  note: string;
}

export function LookalikePanel() {
  const [domain, setDomain] = useState("");
  const { data, error, loading, run } = useTool<LookalikeResult>("lookalike_domains");
  return (
    <Panel title="Brand look-alike monitor" tier="Public DNS · any domain">
      <p className="muted small">
        Checks common typo, homoglyph and TLD variants of your domain and lists the ones someone has already registered, with
        a flag when they can send email (the usual sign of invoice fraud).
      </p>
      <form
        className="inline-form"
        onSubmit={(e) => {
          e.preventDefault();
          void run({ domain });
        }}
      >
        <label className="sr-only" htmlFor="lookalike-domain">
          Your domain
        </label>
        <input id="lookalike-domain" value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="yourcompany.com" />
        <button className="btn primary" disabled={loading || domain.trim().length < 3}>
          {loading ? "Checking…" : "Scan look-alikes"}
        </button>
      </form>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <p className="small">
            Checked {data.variants_checked} variants of <strong>{data.domain}</strong>: {data.registered.length} registered.
          </p>
          {data.registered.length > 0 && (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th scope="col">Domain</th>
                    <th scope="col">Technique</th>
                    <th scope="col">Email</th>
                    <th scope="col">Website</th>
                    <th scope="col">Risk</th>
                  </tr>
                </thead>
                <tbody>
                  {data.registered.map((r) => (
                    <tr key={r.domain}>
                      <td>
                        <code>{r.domain}</code>
                      </td>
                      <td>{r.technique}</td>
                      <td>{r.has_mail_server ? "Yes" : "No"}</td>
                      <td>{r.resolves ? "Yes" : "No"}</td>
                      <td>
                        <span className={`prio-chip ${r.risk}`}>{r.risk}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <Findings findings={data.findings} />
          <ul className="notes">
            {data.recommendations.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
          <p className="muted small">{data.note}</p>
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ posture assessment
type Answer = "yes" | "partial" | "no" | "unknown";
const CONTROLS: [string, string][] = [
  ["mfa", "MFA on email, VPN and admin accounts"],
  ["backups", "Offline backups, restore-tested"],
  ["patching", "Critical patches within 14 days"],
  ["endpoint_protection", "EDR / antivirus everywhere"],
  ["email_protection", "Email filtering + DMARC enforced"],
  ["security_training", "Phishing training yearly"],
  ["least_privilege", "Admin rights restricted"],
  ["incident_response_plan", "Tested incident plan"],
  ["password_manager", "Company password manager"],
  ["logging_monitoring", "Central logs with alerts"],
  ["asset_inventory", "Device & SaaS inventory"],
  ["encryption", "Laptop disk encryption"],
  ["vendor_risk", "Supplier security reviews"],
];

interface PostureResult {
  score: number;
  maturity_level: number;
  maturity_label: string;
  risk_tier: "low" | "moderate" | "elevated" | "high";
  gaps: { control: string; status: string; priority: "critical" | "high" | "medium" | "low"; effort: string; framework_ref: string; action: string }[];
  quick_wins: string[];
  compliance_notes: string[];
  unknown_count: number;
}

export function ScoreRing({ score, label }: { score: number; label: string }) {
  const r = 34;
  const c = 2 * Math.PI * r;
  const tone = score >= 75 ? "good" : score >= 50 ? "warn" : "bad";
  return (
    <svg className={`score-ring ${tone}`} viewBox="0 0 80 80" role="img" aria-label={`${label}: ${score} out of 100`}>
      <circle cx="40" cy="40" r={r} className="track" />
      <circle cx="40" cy="40" r={r} className="arc" strokeDasharray={c} strokeDashoffset={c * (1 - score / 100)} />
      <text x="40" y="45" textAnchor="middle">
        {score}
      </text>
    </svg>
  );
}

export function PosturePanel() {
  const [answers, setAnswers] = useState<Record<string, Answer>>(() => Object.fromEntries(CONTROLS.map(([k]) => [k, "unknown"])));
  const [employees, setEmployees] = useState("25");
  const [cards, setCards] = useState(false);
  const [personal, setPersonal] = useState(true);
  const { data, error, loading, run } = useTool<PostureResult>("security_posture_assessment");
  return (
    <Panel title="Security posture assessment" tier="Questionnaire · CIS Controls">
      <p className="muted small">Answer honestly; “unknown” counts as missing. You get a maturity score and a prioritised plan.</p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run({
            employee_count: Number(employees) || 1,
            handles_card_payments: cards,
            handles_personal_data: personal,
            ...answers,
          });
        }}
      >
        <div className="posture-grid">
          {CONTROLS.map(([key, label]) => (
            <label key={key} className="posture-q small">
              <span>{label}</span>
              <select value={answers[key]} onChange={(e) => setAnswers((a) => ({ ...a, [key]: e.target.value as Answer }))}>
                <option value="yes">Yes</option>
                <option value="partial">Partly</option>
                <option value="no">No</option>
                <option value="unknown">Unknown</option>
              </select>
            </label>
          ))}
        </div>
        <div className="posture-extra small">
          <label>
            Employees{" "}
            <input inputMode="numeric" value={employees} onChange={(e) => setEmployees(e.target.value)} style={{ width: 80 }} />
          </label>
          <label>
            <input type="checkbox" checked={cards} onChange={(e) => setCards(e.target.checked)} /> We handle card payments
          </label>
          <label>
            <input type="checkbox" checked={personal} onChange={(e) => setPersonal(e.target.checked)} /> We hold personal data
          </label>
        </div>
        <div className="form-actions">
          <button className="btn primary" disabled={loading}>
            {loading ? "Scoring…" : "Score my posture"}
          </button>
        </div>
      </form>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="verdict-row">
            <ScoreRing score={data.score} label="Security posture score" />
            <div>
              <strong>
                Level {data.maturity_level}: {data.maturity_label}
              </strong>
              <p className="small">
                Risk tier <span className={`prio-chip ${data.risk_tier === "high" ? "high" : data.risk_tier === "elevated" ? "medium" : "low"}`}>{data.risk_tier}</span>
              </p>
            </div>
          </div>
          {data.quick_wins.length > 0 && (
            <>
              <h3 className="small">Quick wins (low effort, high impact)</h3>
              <ul className="notes">
                {data.quick_wins.map((q) => (
                  <li key={q}>{q}</li>
                ))}
              </ul>
            </>
          )}
          {data.gaps.length > 0 && (
            <ol className="gap-list">
              {data.gaps.map((g) => (
                <li key={g.control}>
                  <span className={`prio-chip ${g.priority}`}>{g.priority}</span>
                  <div>
                    <strong>{g.control}</strong> <span className="muted small">({g.status} · effort {g.effort} · {g.framework_ref})</span>
                    <p className="small">{g.action}</p>
                  </div>
                </li>
              ))}
            </ol>
          )}
          {data.compliance_notes.map((n) => (
            <p key={n} className="small muted">
              {n}
            </p>
          ))}
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ cyber risk / ROSI
interface RiskResult {
  single_loss_expectancy: number;
  annualized_loss_expectancy: number;
  loss_breakdown: Record<string, number>;
  controls: { name: string; annual_cost: number; loss_avoided: number; net_benefit: number; rosi_pct: number | null; worth_it: boolean }[];
  residual_ale_with_all_controls: number | null;
  summary: string;
}

export function CyberRiskPanel() {
  const [v, setV] = useState({
    annual_incident_probability_pct: "15",
    records_at_risk: "20000",
    cost_per_record: "150",
    downtime_hours: "48",
    downtime_cost_per_hour: "1500",
    response_costs: "40000",
  });
  const [controls, setControls] = useState([
    { name: "EDR on all endpoints", annual_cost: "12000", risk_reduction_pct: "35" },
    { name: "MFA everywhere", annual_cost: "4000", risk_reduction_pct: "40" },
    { name: "24/7 managed SOC", annual_cost: "90000", risk_reduction_pct: "30" },
  ]);
  const { data, error, loading, run } = useTool<RiskResult>("cyber_risk_quantifier");
  const fields: [keyof typeof v, string][] = [
    ["annual_incident_probability_pct", "Chance of a serious incident / year %"],
    ["records_at_risk", "Records that could leak"],
    ["cost_per_record", "Cost per record"],
    ["downtime_hours", "Outage hours"],
    ["downtime_cost_per_hour", "Cost per hour down"],
    ["response_costs", "Response & legal costs"],
  ];
  const total = data ? Object.values(data.loss_breakdown).reduce((a, b) => a + b, 0) || 1 : 1;
  return (
    <Panel title="Cyber risk in money (ALE & ROSI)" tier="Board-ready numbers">
      <p className="muted small">Turn security risk into expected yearly loss and see which controls pay for themselves.</p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run({
            ...Object.fromEntries(Object.entries(v).map(([k, x]) => [k, Number(x) || 0])),
            controls: controls
              .filter((c) => c.name.trim())
              .map((c) => ({ name: c.name, annual_cost: Number(c.annual_cost) || 0, risk_reduction_pct: Number(c.risk_reduction_pct) || 1 })),
          });
        }}
      >
        <div className="tool-form">
          {fields.map(([k, label]) => (
            <div className="field" key={k}>
              <label htmlFor={`risk-${k}`}>{label}</label>
              <input id={`risk-${k}`} inputMode="decimal" value={v[k]} onChange={(e) => setV((o) => ({ ...o, [k]: e.target.value }))} />
            </div>
          ))}
        </div>
        <fieldset className="line-items">
          <legend className="small">Controls to compare (name · yearly cost · risk reduction %)</legend>
          {controls.map((c, i) => (
            <div className="line-row" key={i}>
              <input aria-label={`Control ${i + 1} name`} value={c.name} onChange={(e) => setControls((xs) => xs.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} />
              <input aria-label={`Control ${i + 1} yearly cost`} inputMode="decimal" value={c.annual_cost} onChange={(e) => setControls((xs) => xs.map((x, j) => (j === i ? { ...x, annual_cost: e.target.value } : x)))} />
              <input aria-label={`Control ${i + 1} risk reduction percent`} inputMode="decimal" value={c.risk_reduction_pct} onChange={(e) => setControls((xs) => xs.map((x, j) => (j === i ? { ...x, risk_reduction_pct: e.target.value } : x)))} />
              <button type="button" className="icon-btn ghost" aria-label={`Remove control ${i + 1}`} onClick={() => setControls((xs) => xs.filter((_, j) => j !== i))}>
                ×
              </button>
            </div>
          ))}
          <button type="button" className="link-btn small" onClick={() => setControls((xs) => [...xs, { name: "", annual_cost: "0", risk_reduction_pct: "10" }])} disabled={controls.length >= 20}>
            + Add control
          </button>
        </fieldset>
        <div className="form-actions">
          <button className="btn primary" disabled={loading}>
            {loading ? "Calculating…" : "Quantify risk"}
          </button>
        </div>
      </form>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Cost of one incident" value={money.format(data.single_loss_expectancy)} />
            <Stat label="Expected loss / year" value={money.format(data.annualized_loss_expectancy)} />
            {data.residual_ale_with_all_controls != null && <Stat label="With all controls" value={money.format(data.residual_ale_with_all_controls)} tone="good" />}
          </div>
          <div className="own-bar" role="img" aria-label={Object.entries(data.loss_breakdown).map(([k, x]) => `${k} ${money.format(x)}`).join(", ")}>
            {Object.entries(data.loss_breakdown)
              .filter(([, x]) => x > 0)
              .map(([k, x], i) => (
                <span key={k} className={`own-seg s${i + 1}`} style={{ width: `${(x / total) * 100}%` }} title={`${k}: ${money.format(x)}`}>
                  {x / total >= 0.15 ? k : ""}
                </span>
              ))}
          </div>
          {data.controls.length > 0 && (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th scope="col">Control</th>
                    <th scope="col">Cost / yr</th>
                    <th scope="col">Loss avoided</th>
                    <th scope="col">Net</th>
                    <th scope="col">ROSI</th>
                  </tr>
                </thead>
                <tbody>
                  {data.controls.map((c) => (
                    <tr key={c.name}>
                      <td>{c.name}</td>
                      <td>{money.format(c.annual_cost)}</td>
                      <td>{money.format(c.loss_avoided)}</td>
                      <td className={c.worth_it ? "pos" : "neg"}>{money.format(c.net_benefit)}</td>
                      <td>{c.rosi_pct == null ? "—" : `${fmt(c.rosi_pct, 0)}%`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="small">{data.summary}</p>
          <p className="muted small">Estimates are only as good as the inputs. Not insurance or legal advice.</p>
        </div>
      )}
    </Panel>
  );
}
