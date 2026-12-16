import { csvToRecords } from "./csv";

export interface RecordShape {
  /** Columns that must stay text even when they look numeric (ids, names, labels). */
  text?: string[];
  /** Yes/no columns: yes, y, true, 1 → true; anything else → false. */
  bool?: string[];
  /** Columns holding a list of ids/words separated by ; or | (e.g. "A;B"). */
  list?: string[];
}

const TRUE = new Set(["yes", "y", "true", "1", "x"]);

/**
 * CSV → tool records. Empty cells are dropped so the tool's defaults apply, and text, boolean
 * and list columns are converted, because tool inputs are strict (no int → str coercion).
 */
export function csvToToolRecords(csv: string, shape: RecordShape = {}): Record<string, unknown>[] {
  return csvToRecords(csv).map((row) => {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(row)) {
      if (v === "") continue;
      if (shape.bool?.includes(k)) out[k] = TRUE.has(String(v).toLowerCase());
      else if (shape.list?.includes(k))
        out[k] = String(v)
          .split(/[;|]/)
          .map((s) => s.trim())
          .filter(Boolean);
      else if (shape.text?.includes(k)) out[k] = String(v);
      else out[k] = v;
    }
    return out;
  });
}

/** "a, b; c" → ["a", "b", "c"] */
export function splitList(text: string): string[] {
  return text
    .split(/[,;\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
}
