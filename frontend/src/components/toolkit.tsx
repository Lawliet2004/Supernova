import { useState, type ReactNode } from "react";
import { ApiError, runTool, type ToolRunResult } from "../lib/api";

// Shared form + display kit for tool-backed calculator cards (Finance, Growth).

// ------------------------------------------------------------------ formatting
export const money = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
export const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
export const fmt = (n: number | null | undefined, digits = 0) =>
  n == null ? "—" : n.toLocaleString(undefined, { maximumFractionDigits: digits });

// ------------------------------------------------------------------ form kit
export interface FieldDef {
  name: string;
  label: string;
  initial: number | string;
  kind?: "number" | "numbers" | "text";
  step?: number;
  suffix?: string;
  hint?: string;
  wide?: boolean;
  /** Leave the argument out when the box is empty. */
  optional?: boolean;
  /** Render a dropdown with these values instead of a text box. */
  options?: string[];
}

export function useToolForm<T>(
  tool: string,
  fields: FieldDef[],
  transform?: (args: Record<string, unknown>) => Record<string, unknown>,
) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map((f) => [f.name, String(f.initial)])),
  );
  const [result, setResult] = useState<T | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const submit = async () => {
    const args: Record<string, unknown> = {};
    const local: Record<string, string> = {};
    for (const f of fields) {
      const raw = values[f.name].trim();
      if (f.optional && raw === "") continue;
      if (f.kind === "text" || f.options) {
        if (raw) args[f.name] = raw;
      } else if (f.kind === "numbers") {
        const nums = raw.split(/[,;\s]+/).filter(Boolean).map(Number);
        if (!nums.length || nums.some((n) => !Number.isFinite(n))) local[f.name] = "Enter numbers separated by commas";
        else args[f.name] = nums;
      } else {
        const n = Number(raw);
        if (raw === "" || !Number.isFinite(n)) local[f.name] = "Enter a number";
        else args[f.name] = n;
      }
    }
    setErrors(local);
    setFormError(null);
    if (Object.keys(local).length) return;
    setLoading(true);
    try {
      const res: ToolRunResult<T> = await runTool<T>(tool, transform ? transform(args) : args);
      if (res.ok && res.data) {
        setResult(res.data);
      } else {
        // Errors on a visible field show under it; others (e.g. "(root)" cross-field rules) go in the form line.
        const fe: Record<string, string> = {};
        const other: string[] = [];
        for (const d of res.error?.details ?? []) {
          if (fields.some((f) => f.name === d.field)) fe[d.field] = d.problem;
          else other.push(d.problem.replace(/^Value error, /, ""));
        }
        setErrors(fe);
        setFormError(other.length ? other.join(" ") : Object.keys(fe).length ? null : (res.error?.message ?? "Calculation failed."));
      }
    } catch (e) {
      setFormError(e instanceof ApiError ? e.message : "Could not reach the server.");
    } finally {
      setLoading(false);
    }
  };

  const form = (
    <form
      className="tool-form"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
      noValidate
    >
      {fields.map((f) => {
        const id = `${tool}-${f.name}`;
        const err = errors[f.name];
        return (
          <div className={`field${f.wide ? " wide" : ""}`} key={f.name}>
            <label htmlFor={id}>{f.label}</label>
            <div className="input-wrap">
              {f.options ? (
                <select id={id} value={values[f.name]} onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))}>
                  {f.options.map((o) => (
                    <option key={o} value={o}>
                      {o}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  id={id}
                  inputMode={f.kind === "text" ? "text" : "decimal"}
                  value={values[f.name]}
                  step={f.step}
                  placeholder={f.optional ? "optional" : undefined}
                  aria-invalid={!!err}
                  aria-describedby={err ? `${id}-err` : undefined}
                  onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))}
                />
              )}
              {f.suffix && <span className="suffix">{f.suffix}</span>}
            </div>
            {err && (
              <span className="field-error" id={`${id}-err`}>
                {err}
              </span>
            )}
          </div>
        );
      })}
      <div className="form-actions">
        <button className="btn primary" type="submit" disabled={loading}>
          {loading ? "Calculating…" : "Calculate"}
        </button>
        {formError && (
          <span className="field-error" role="alert">
            {formError}
          </span>
        )}
      </div>
    </form>
  );
  return { form, result };
}

export function Card({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  return (
    <section className="card">
      <header>
        <h2>{title}</h2>
        <p className="muted small">{subtitle}</p>
      </header>
      <div className="card-body">{children}</div>
    </section>
  );
}

export function Stat({ label, value, tone }: { label: string; value: string; tone?: "good" | "warn" | "bad" }) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {tone && (
        <span className={`status ${tone}`}>
          <span className="status-icon" aria-hidden="true">
            {tone === "good" ? "✓" : tone === "warn" ? "!" : "✕"}
          </span>
          {tone === "good" ? "Healthy" : tone === "warn" ? "Watch" : "At risk"}
        </span>
      )}
    </div>
  );
}

export function DataTable({ columns, rows }: { columns: string[]; rows: (string | number)[][] }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="table-toggle">
      <button className="link-btn" type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {open ? "Hide table" : "Show as table"}
      </button>
      {open && (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                {columns.map((c) => (
                  <th key={c} scope="col">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  {r.map((c, j) => (
                    <td key={j}>{typeof c === "number" ? money.format(c) : c}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export const axisProps = {
  stroke: "var(--border)",
  tick: { fill: "var(--text-muted)", fontSize: 12 },
  tickLine: false,
};
export const tooltipProps = {
  contentStyle: {
    background: "var(--surface-raised)",
    border: "1px solid var(--border)",
    borderRadius: 8,
    color: "var(--text)",
    fontSize: 13,
  },
  labelStyle: { color: "var(--text-muted)" },
  formatter: (v: unknown) => money.format(Number(v)),
};

