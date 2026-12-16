import type { ReactNode } from "react";
import type { Tone } from "./bizKit";

// Shared bits for the Finance ops, People & supply chain and Product & governance tabs.

/** Date `offsetDays` from today as YYYY-MM-DD, so sample data never goes stale. */
export const isoDay = (offsetDays: number) => {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

/** Numbers, amounts, percentages and dashes stay right-aligned; text and badges go left. */
const isNumeric = (c: ReactNode) => typeof c === "number" || (typeof c === "string" && /^([−+-]?[\d.,\s]+(%|×| d| h| km| mo| pw)?|—)$/.test(c.trim()));

/** A plain, always-visible table. Cells may be text or elements. */
export function Table({ label, head, rows, tall }: { label: string; head: string[]; rows: ReactNode[][]; tall?: boolean }) {
  return (
    <div className={`table-scroll${tall ? " tall" : ""}`}>
      <table aria-label={label}>
        <thead>
          <tr>
            {head.map((h) => (
              <th scope="col" key={h}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {r.map((c, j) => (
                <td key={j} className={j === 0 || !isNumeric(c) ? "cell-left" : undefined}>
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export const statusTone = (s: string | null | undefined): Tone =>
  s === "good" || s === "on track" || s === "low" || s === "Strategic partner"
    ? "good"
    : s === "watch" || s === "at risk" || s === "open now" || s === "medium" || s === "Approved" || s === "Improvement plan" || s === "high"
      ? "warn"
      : s === "risk" || s === "breached" || s === "late" || s === "critical" || s === "At risk"
        ? "bad"
        : "neutral";

export const signTone = (n: number): Tone => (n > 0 ? "good" : n < 0 ? "bad" : "neutral");

export const signed = (n: number, digits = 0) =>
  `${n > 0 ? "+" : n < 0 ? "−" : ""}${Math.abs(n).toLocaleString(undefined, { maximumFractionDigits: digits })}`;

/** "a;b" / "a|b" lists inside one CSV cell → numbers. */
export const numberList = (v: unknown): number[] =>
  String(v ?? "")
    .split(/[;|\s]+/)
    .filter(Boolean)
    .map(Number);

/** Two labelled textareas in one form, for tools that need two tables (shifts + staff). */
export function TwoTableForm({
  idA,
  labelA,
  valueA,
  onChangeA,
  idB,
  labelB,
  valueB,
  onChangeB,
  onSubmit,
  action,
  busy,
  children,
}: {
  idA: string;
  labelA: string;
  valueA: string;
  onChangeA: (v: string) => void;
  idB: string;
  labelB: string;
  valueB: string;
  onChangeB: (v: string) => void;
  onSubmit: () => void;
  action: string;
  busy: boolean;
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
      <label className="small" htmlFor={idA}>
        {labelA}
      </label>
      <textarea id={idA} rows={5} value={valueA} onChange={(e) => onChangeA(e.target.value)} spellCheck={false} className="mono" />
      <label className="small" htmlFor={idB}>
        {labelB}
      </label>
      <textarea id={idB} rows={4} value={valueB} onChange={(e) => onChangeB(e.target.value)} spellCheck={false} className="mono" />
      {children && <div className="inline-fields">{children}</div>}
      <div className="form-actions">
        <button className="btn primary" disabled={busy || !valueA.trim() || !valueB.trim()}>
          {busy ? "Working…" : action}
        </button>
      </div>
    </form>
  );
}
