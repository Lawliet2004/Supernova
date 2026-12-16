import { useState, type ReactNode } from "react";
import { ApiError, runTool } from "../lib/api";

// Shared display kit for Security-tab panels (findings lists, grades, panels, tool runner).

export type Severity = "pass" | "info" | "low" | "medium" | "high" | "critical";
export interface Finding {
  check: string;
  severity: Severity;
  detail: string;
  recommendation: string;
}

export const SEV_META: Record<Severity, { label: string; tone: string; icon: string }> = {
  pass: { label: "Pass", tone: "good", icon: "✓" },
  info: { label: "Info", tone: "neutral", icon: "i" },
  low: { label: "Low", tone: "warn", icon: "!" },
  medium: { label: "Medium", tone: "warn", icon: "!" },
  high: { label: "High", tone: "bad", icon: "✕" },
  critical: { label: "Critical", tone: "bad", icon: "✕" },
};

export function Findings({ findings }: { findings: Finding[] }) {
  const order: Severity[] = ["critical", "high", "medium", "low", "info", "pass"];
  const sorted = [...findings].sort((a, b) => order.indexOf(a.severity) - order.indexOf(b.severity));
  return (
    <ul className="findings">
      {sorted.map((f, i) => (
        <li key={i} className={`finding ${SEV_META[f.severity].tone}`}>
          <span className={`sev ${SEV_META[f.severity].tone}`}>
            <span aria-hidden="true">{SEV_META[f.severity].icon}</span> {SEV_META[f.severity].label}
          </span>
          <div>
            <strong>{f.check}</strong> <span className="muted">{f.detail}</span>
            {f.recommendation && <p className="small">{f.recommendation}</p>}
          </div>
        </li>
      ))}
    </ul>
  );
}

export function Grade({ grade, score }: { grade: string; score: number }) {
  return (
    <div className={`grade g-${grade}`} aria-label={`Grade ${grade}, score ${score} out of 100`}>
      <span>{grade}</span>
      <small>{score}/100</small>
    </div>
  );
}

export function Panel({ title, tier, children }: { title: string; tier?: string; children: ReactNode }) {
  return (
    <section className="card">
      <header className="panel-head">
        <h2>{title}</h2>
        {tier && <span className="tier">{tier}</span>}
      </header>
      {children}
    </section>
  );
}

/** Runs one tool and keeps its last result, error and loading state. */
export function useTool<T>(name: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const run = async (args: Record<string, unknown>) => {
    setLoading(true);
    setError(null);
    try {
      const r = await runTool<T>(name, args);
      if (r.ok && r.data) setData(r.data);
      else {
        setData(null);
        const d = r.error?.details?.[0];
        setError(d ? `${d.field}: ${d.problem}` : (r.error?.message ?? "Check failed."));
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not reach the server.");
    } finally {
      setLoading(false);
    }
  };
  return { data, error, loading, run };
}

export function ErrorLine({ error }: { error: string | null }) {
  return error ? (
    <p className="field-error" role="alert">
      {error}
    </p>
  ) : null;
}
