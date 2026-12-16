import { useCallback, useEffect, useState } from "react";
import { ApiError, api, runTool } from "../lib/api";
import { CyberRiskPanel, LookalikePanel, PhishingPanel, PosturePanel } from "./CyberPanels";
import { Findings, Grade, Panel, useTool, type Finding } from "./securityKit";
import { estimateStrength, sha1Hex } from "../lib/password";

interface DomainInfo {
  domain: string;
  verified: boolean;
  allowlisted: boolean;
  method: string | null;
  dns_record: { name: string; type: string; value: string };
  file: { url: string; content: string };
}
interface AuditRow {
  at: string;
  tool: string;
  target: string;
  tier: number;
  outcome: "allowed" | "denied";
  reason: string;
  caller: string;
}


// ---------------------------------------------------------------- domains
function DomainsPanel({ domains, refresh, allowlist }: { domains: DomainInfo[]; refresh: () => void; allowlist: string[] }) {
  const [input, setInput] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const add = async () => {
    setBusy(true);
    setMsg(null);
    try {
      await api("/api/security/domains", { method: "POST", body: JSON.stringify({ domain: input }) });
      setInput("");
      refresh();
    } catch (e) {
      setMsg(e instanceof ApiError ? e.message : "Could not add domain.");
    } finally {
      setBusy(false);
    }
  };
  const verify = async (domain: string, method: "dns" | "file") => {
    setMsg(null);
    try {
      const r = await api<{ success: boolean }>(`/api/security/domains/${encodeURIComponent(domain)}/verify`, {
        method: "POST",
        body: JSON.stringify({ method }),
      });
      setMsg(r.success ? `${domain} verified.` : `Verification record not found yet for ${domain}. DNS changes can take a few minutes.`);
      refresh();
    } catch (e) {
      setMsg(e instanceof ApiError ? e.message : "Verification failed.");
    }
  };
  const remove = async (domain: string) => {
    await api(`/api/security/domains/${encodeURIComponent(domain)}`, { method: "DELETE" }).catch(() => undefined);
    refresh();
  };

  return (
    <Panel title="Domain ownership">
      <p className="muted small">
        Website and port checks run only on domains you prove you own <em>and</em> that the server operator allowlists
        (<code>JARVIS_SECURITY_ALLOWED_DOMAINS</code>
        {allowlist.length ? `: ${allowlist.join(", ")}` : ", currently empty"}).
      </p>
      <form
        className="inline-form"
        onSubmit={(e) => {
          e.preventDefault();
          void add();
        }}
      >
        <label className="sr-only" htmlFor="new-domain">
          Domain
        </label>
        <input id="new-domain" placeholder="yourcompany.com" value={input} onChange={(e) => setInput(e.target.value)} />
        <button className="btn primary" disabled={busy || input.trim().length < 3}>
          Add domain
        </button>
      </form>
      {msg && (
        <p className="banner" role="status">
          {msg}
        </p>
      )}
      {domains.length === 0 ? (
        <p className="muted small">No domains yet.</p>
      ) : (
        <ul className="domain-list">
          {domains.map((d) => (
            <li key={d.domain}>
              <div className="domain-row">
                <strong>{d.domain}</strong>
                <span className={`status ${d.verified ? "good" : "warn"}`}>
                  <span className="status-icon" aria-hidden="true">{d.verified ? "✓" : "!"}</span>
                  {d.verified ? `Verified (${d.method})` : "Not verified"}
                </span>
                <span className={`status ${d.allowlisted ? "good" : "warn"}`}>
                  <span className="status-icon" aria-hidden="true">{d.allowlisted ? "✓" : "!"}</span>
                  {d.allowlisted ? "Allowlisted" : "Not allowlisted"}
                </span>
                <button className="icon-btn ghost" aria-label={`Remove ${d.domain}`} onClick={() => void remove(d.domain)}>
                  ×
                </button>
              </div>
              {!d.verified && (
                <div className="verify-steps small">
                  <p>
                    <strong>Option A, DNS:</strong> add a TXT record <code>{d.dns_record.name}</code> with value{" "}
                    <code className="copyable">{d.dns_record.value}</code>{" "}
                    <button className="link-btn" onClick={() => void verify(d.domain, "dns")}>
                      Check DNS
                    </button>
                  </p>
                  <p>
                    <strong>Option B, file:</strong> serve <code>{d.file.url}</code> containing{" "}
                    <code className="copyable">{d.file.content}</code>{" "}
                    <button className="link-btn" onClick={() => void verify(d.domain, "file")}>
                      Check file
                    </button>
                  </p>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

// ---------------------------------------------------------------- checks
interface GradedResult {
  domain: string;
  score: number;
  grade: string;
  findings: Finding[];
}

function DomainCheckPanel({ tool, title, tier, help }: { tool: string; title: string; tier: string; help: string }) {
  const [domain, setDomain] = useState("");
  const { data, error, loading, run } = useTool<GradedResult & Record<string, unknown>>(tool);
  return (
    <Panel title={title} tier={tier}>
      <p className="muted small">{help}</p>
      <form
        className="inline-form"
        onSubmit={(e) => {
          e.preventDefault();
          void run({ domain });
        }}
      >
        <label className="sr-only" htmlFor={`${tool}-domain`}>
          Domain
        </label>
        <input id={`${tool}-domain`} placeholder="example.com" value={domain} onChange={(e) => setDomain(e.target.value)} />
        <button className="btn primary" disabled={loading || domain.trim().length < 3}>
          {loading ? "Checking…" : "Check"}
        </button>
      </form>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      {data && (
        <div className="result-row">
          <Grade grade={data.grade} score={data.score} />
          <Findings findings={data.findings} />
        </div>
      )}
    </Panel>
  );
}

interface PortResult {
  domain: string;
  ip: string;
  ports: { port: number; service: string; state: "open" | "closed" | "filtered" }[];
  findings: Finding[];
}

function PortPanel({ domains }: { domains: DomainInfo[] }) {
  const eligible = domains.filter((d) => d.verified && d.allowlisted);
  const [domain, setDomain] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const { data, error, loading, run } = useTool<PortResult>("port_exposure_check");
  const selected = domain || eligible[0]?.domain || "";
  return (
    <Panel title="Port exposure" tier="Active · verified + allowlisted + confirmation">
      <p className="muted small">
        Attempts one TCP connection to each of 17 common service ports and reports which are reachable from the
        internet. Nothing is sent over the connections. Limited to one run per domain every 5 minutes.
      </p>
      {eligible.length === 0 ? (
        <p className="banner">Verify a domain above (and have it allowlisted) to enable this check.</p>
      ) : (
        <form
          className="stack-form"
          onSubmit={(e) => {
            e.preventDefault();
            void run({ domain: selected, confirm_authorized: confirmed });
          }}
        >
          <label htmlFor="port-domain" className="small">
            Domain
          </label>
          <select id="port-domain" value={selected} onChange={(e) => setDomain(e.target.value)}>
            {eligible.map((d) => (
              <option key={d.domain}>{d.domain}</option>
            ))}
          </select>
          <label className="switch">
            <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />I own this
            domain or have written permission to test it.
          </label>
          <button className="btn primary" disabled={loading || !confirmed}>
            {loading ? "Checking…" : "Run port check"}
          </button>
        </form>
      )}
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      {data && (
        <>
          <div className="port-grid" aria-label={`Ports on ${data.ip}`}>
            {data.ports.map((p) => (
              <span key={p.port} className={`port ${p.state}`}>
                <b>{p.port}</b> {p.service} · {p.state}
              </span>
            ))}
          </div>
          {data.findings.length > 0 ? <Findings findings={data.findings} /> : <p className="small">No open ports found.</p>}
        </>
      )}
    </Panel>
  );
}

function PasswordPanel() {
  const [pw, setPw] = useState("");
  const [show, setShow] = useState(false);
  const [breach, setBreach] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const s = pw ? estimateStrength(pw) : null;

  const checkBreach = async () => {
    setChecking(true);
    setBreach(null);
    try {
      const hash = await sha1Hex(pw);
      const r = await runTool<{ suffixes: Record<string, number> }>("password_breach_range", { sha1_prefix: hash.slice(0, 5) });
      if (!r.ok || !r.data) throw new Error(r.error?.message);
      const count = r.data.suffixes[hash.slice(5)] ?? 0;
      setBreach(count ? `Found in ${count.toLocaleString()} known breaches. Do not use this password.` : "Not found in known breaches.");
    } catch {
      setBreach("Breach check unavailable right now.");
    } finally {
      setChecking(false);
    }
  };

  return (
    <Panel title="Password checker" tier="Local only">
      <p className="muted small">
        Strength is calculated in your browser. The breach check sends only the first 5 characters of the password's
        SHA-1 hash (k-anonymity). The password is never sent to our server or the AI.
      </p>
      <div className="inline-form">
        <label className="sr-only" htmlFor="pw">
          Password
        </label>
        <input
          id="pw"
          type={show ? "text" : "password"}
          autoComplete="off"
          value={pw}
          onChange={(e) => {
            setPw(e.target.value);
            setBreach(null);
          }}
        />
        <button className="btn" type="button" onClick={() => setShow((v) => !v)}>
          {show ? "Hide" : "Show"}
        </button>
      </div>
      {s && (
        <div className="pw-result">
          <div className="meter" role="meter" aria-valuemin={0} aria-valuemax={4} aria-valuenow={s.score} aria-label="Password strength">
            {[0, 1, 2, 3].map((i) => (
              <span key={i} className={i < s.score ? `on s${s.score}` : ""} />
            ))}
          </div>
          <p className="small">
            <strong>{s.label}</strong> · about {s.bits} bits · offline crack time ≈ {s.crackTime}
          </p>
          {s.warnings.length > 0 && (
            <ul className="notes small">
              {s.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}
          <button className="btn" onClick={() => void checkBreach()} disabled={checking}>
            {checking ? "Checking…" : "Check known breaches"}
          </button>
          {breach && (
            <p className="banner" role="status">
              {breach}
            </p>
          )}
        </div>
      )}
    </Panel>
  );
}

interface JwtResult {
  header: Record<string, unknown>;
  claims: Record<string, unknown>;
  expires_at: string | null;
  findings: Finding[];
  note: string;
}

function JwtPanel() {
  const [token, setToken] = useState("");
  const { data, error, loading, run } = useTool<JwtResult>("jwt_inspect");
  return (
    <Panel title="JWT inspector" tier="Not sent to AI">
      <p className="muted small">Decodes a token and flags weak settings. Use test tokens where possible.</p>
      <form
        className="stack-form"
        onSubmit={(e) => {
          e.preventDefault();
          void run({ token });
        }}
      >
        <label className="sr-only" htmlFor="jwt">
          JWT
        </label>
        <textarea id="jwt" rows={3} placeholder="eyJhbGciOi…" value={token} onChange={(e) => setToken(e.target.value)} />
        <button className="btn primary" disabled={loading || token.trim().length < 10}>
          Inspect
        </button>
      </form>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      {data && (
        <>
          <div className="jwt-cols">
            <pre aria-label="Header">{JSON.stringify(data.header, null, 2)}</pre>
            <pre aria-label="Claims">{JSON.stringify(data.claims, null, 2)}</pre>
          </div>
          <Findings findings={data.findings} />
          <p className="muted small">{data.note}</p>
        </>
      )}
    </Panel>
  );
}

function AuditPanel({ rows }: { rows: AuditRow[] }) {
  return (
    <Panel title="Audit log">
      {rows.length === 0 ? (
        <p className="muted small">No security checks yet.</p>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Time</th>
                <th scope="col">Check</th>
                <th scope="col">Target</th>
                <th scope="col">Outcome</th>
                <th scope="col">By</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td>{new Date(r.at).toLocaleString()}</td>
                  <td>{r.tool}</td>
                  <td>{r.target}</td>
                  <td>
                    <span className={`status ${r.outcome === "allowed" ? "good" : "warn"}`}>
                      {r.outcome}
                      {r.reason ? ` (${r.reason})` : ""}
                    </span>
                  </td>
                  <td>{r.caller}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

export function SecurityView() {
  const [domains, setDomains] = useState<DomainInfo[]>([]);
  const [allowlist, setAllowlist] = useState<string[]>([]);
  const [audit, setAudit] = useState<AuditRow[]>([]);

  const refresh = useCallback(() => {
    api<{ domains: DomainInfo[]; allowlist: string[] }>("/api/security/domains")
      .then((r) => {
        setDomains(r.domains);
        setAllowlist(r.allowlist);
      })
      .catch(() => undefined);
    api<AuditRow[]>("/api/security/audit?limit=25")
      .then(setAudit)
      .catch(() => undefined);
  }, []);

  useEffect(refresh, [refresh]);

  return (
    <section className="finance security" aria-label="Security lab">
      <header className="page-head">
        <h1>Security lab</h1>
        <p className="muted">
          Defensive checks for systems you own. Every check is rate-limited and recorded in the audit log. There are no
          attack, exploit or brute-force features.
        </p>
      </header>
      <div className="card-grid" onClickCapture={() => setTimeout(refresh, 1500)}>
        <DomainsPanel domains={domains} refresh={refresh} allowlist={allowlist} />
        <DomainCheckPanel
          tool="email_security_check"
          title="Email spoofing protection"
          tier="Public DNS · any domain"
          help="Checks SPF, DMARC, MX, CAA and MTA-STS records through a public DNS resolver. The domain's own servers are not contacted."
        />
        <DomainCheckPanel
          tool="website_security_check"
          title="Website security headers & TLS"
          tier="Passive · verified domains"
          help="One normal HTTPS visit to grade security headers, cookie flags, the HTTPS redirect and certificate expiry."
        />
        <PhishingPanel />
        <LookalikePanel />
        <PortPanel domains={domains} />
        <PosturePanel />
        <CyberRiskPanel />
        <PasswordPanel />
        <JwtPanel />
        <AuditPanel rows={audit} />
      </div>
    </section>
  );
}
