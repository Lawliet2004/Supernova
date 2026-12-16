import type { ReactNode } from "react";
import { fmt } from "./toolkit";

// Shared bits for the Sales and Strategy & ops tabs: a CSV/text form, insight notes, bars, pills.

export function TextForm({
  id,
  label,
  value,
  onChange,
  onSubmit,
  action,
  busy,
  rows = 6,
  mono = true,
  children,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
  action: string;
  busy: boolean;
  rows?: number;
  mono?: boolean;
  children?: ReactNode;
}) {
  return (
    <form
      className="stack-form"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      <label className="small" htmlFor={id}>
        {label}
      </label>
      <textarea
        id={id}
        rows={rows}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        spellCheck={false}
        className={mono ? "mono" : undefined}
      />
      {children && <div className="inline-fields">{children}</div>}
      <div className="form-actions">
        <button className="btn primary" disabled={busy || !value.trim()}>
          {busy ? "Working…" : action}
        </button>
      </div>
    </form>
  );
}

/** Small labelled input used inside TextForm. */
export function MiniField({
  id,
  label,
  value,
  onChange,
  placeholder,
  options,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  options?: [string, string][];
}) {
  return (
    <label className="mini-field small" htmlFor={id}>
      <span>{label}</span>
      {options ? (
        <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
          {options.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      ) : (
        <input id={id} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
      )}
    </label>
  );
}

export function Insights({ items }: { items: string[] }) {
  if (!items.length) return null;
  return (
    <ul className="notes">
      {items.map((n) => (
        <li key={n}>{n}</li>
      ))}
    </ul>
  );
}

export type Tone = "good" | "warn" | "bad" | "neutral";

export function Pill({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`pill ${tone}`}>{children}</span>;
}

/** Horizontal bars, scaled to the largest value (or `max`). */
export function Bars({
  items,
  max,
  label,
}: {
  items: { label: ReactNode; value: number; display?: string; tone?: Tone; key?: string }[];
  max?: number;
  label: string;
}) {
  const top = max ?? Math.max(1e-9, ...items.map((i) => Math.abs(i.value)));
  return (
    <ul className="action-bars" aria-label={label}>
      {items.map((i, n) => (
        <li key={i.key ?? n}>
          <span className="small">{i.label}</span>
          <span className={`bar${i.tone ? ` t-${i.tone}` : ""}`} style={{ width: `${Math.max(4, (Math.abs(i.value) / top) * 100)}%` }}>
            {i.display ?? fmt(i.value)}
          </span>
        </li>
      ))}
    </ul>
  );
}

export const pct = (n: number | null | undefined, digits = 0) => (n == null ? "—" : `${fmt(n, digits)}%`);
