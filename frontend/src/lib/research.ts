import { parseCsv } from "./csv";

// Text-box parsers for the Research tab. Tool inputs are strict (extra keys are rejected),
// so every parser emits exactly the fields the backend schema declares.

/** Split a box on newlines, commas or semicolons; trims and drops blanks. */
export function parseList(text: string): string[] {
  return text
    .split(/[\n,;]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/** One item per line (commas allowed inside, e.g. "Notion (software), Inc."). */
export function parseLines(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean);
}

const PSM_COLS = ["too_cheap", "cheap", "expensive", "too_expensive", "buy_likelihood_cheap", "buy_likelihood_expensive"] as const;

export interface PsmRow {
  too_cheap: number;
  cheap: number;
  expensive: number;
  too_expensive: number;
  buy_likelihood_cheap?: number;
  buy_likelihood_expensive?: number;
}

/**
 * Van Westendorp CSV: too_cheap, cheap, expensive, too_expensive, then optionally the two
 * purchase likelihoods (0-100). A header row is optional; rows with a non-number are skipped.
 */
export function parsePsm(text: string): { rows: PsmRow[]; skipped: number } {
  const all = parseCsv(text.trim());
  let cols: string[] = [...PSM_COLS];
  if (all.length && all[0].some((c) => c.trim() !== "" && !Number.isFinite(Number(c)))) {
    cols = all.shift()!.map((h) => h.trim().toLowerCase().replace(/\s+/g, "_"));
  }
  const rows: PsmRow[] = [];
  let skipped = 0;
  for (const r of all) {
    const rec: Record<string, number> = {};
    let ok = true;
    cols.forEach((c, i) => {
      if (!(PSM_COLS as readonly string[]).includes(c)) return;
      const raw = (r[i] ?? "").trim();
      if (raw === "") return;
      const n = Number(raw);
      if (!Number.isFinite(n)) ok = false;
      else rec[c] = n;
    });
    if (ok && PSM_COLS.slice(0, 4).every((c) => c in rec)) rows.push(rec as unknown as PsmRow);
    else skipped++;
  }
  return { rows, skipped };
}

export interface InterviewNote {
  participant: string;
  segment?: string;
  text: string;
}

/**
 * Interviews separated by header lines: "## P1" or "## P1 | SMB". Text before the first
 * header becomes one interview called "Interview 1".
 */
export function parseInterviews(text: string): InterviewNote[] {
  const out: InterviewNote[] = [];
  let cur: InterviewNote | null = null;
  const body: string[] = [];
  const flush = () => {
    const t = body.join("\n").trim();
    if (t) out.push({ ...(cur ?? { participant: `Interview ${out.length + 1}` }), text: t });
    body.length = 0;
  };
  for (const line of text.split(/\r?\n/)) {
    const m = /^\s*##\s*(.+?)\s*$/.exec(line);
    if (m) {
      flush();
      const [p, seg] = m[1].split("|").map((s) => s.trim());
      cur = seg ? { participant: p.slice(0, 80), segment: seg.slice(0, 60), text: "" } : { participant: p.slice(0, 80), text: "" };
    } else body.push(line);
  }
  flush();
  return out.map(({ participant, segment, text: t }) => (segment ? { participant, segment, text: t } : { participant, text: t }));
}

export interface ProductRow {
  name: string;
  price: number;
  features: string[];
  rating?: number;
  is_you?: boolean;
}

/** CSV: name, price, rating, is_you, features (features separated by ";"). */
export function parseProducts(text: string): { products: ProductRow[]; errors: string[] } {
  const [header, ...rows] = parseCsv(text.trim());
  const errors: string[] = [];
  if (!header) return { products: [], errors: ["Paste a CSV with a header row."] };
  const idx = (k: string) => header.findIndex((h) => h.trim().toLowerCase() === k);
  const [iName, iPrice, iRating, iYou, iFeat] = ["name", "price", "rating", "is_you", "features"].map(idx);
  if (iName < 0 || iPrice < 0 || iFeat < 0) return { products: [], errors: ["The header needs name, price and features columns."] };
  const products: ProductRow[] = [];
  rows.forEach((r, n) => {
    const name = (r[iName] ?? "").trim();
    const price = Number((r[iPrice] ?? "").trim());
    const features = (r[iFeat] ?? "")
      .split(";")
      .map((f) => f.trim())
      .filter(Boolean);
    if (!name || !Number.isFinite(price) || !features.length) {
      errors.push(`Row ${n + 2}: needs a name, a numeric price and at least one feature.`);
      return;
    }
    const p: ProductRow = { name, price, features };
    const rating = iRating >= 0 ? (r[iRating] ?? "").trim() : "";
    if (rating !== "" && Number.isFinite(Number(rating))) p.rating = Number(rating);
    if (iYou >= 0 && /^(y|yes|true|1|x|me|you)$/i.test((r[iYou] ?? "").trim())) p.is_you = true;
    products.push(p);
  });
  return { products, errors };
}

/** Deterministic sample survey: 60 respondents around a ~$20/month product. */
export function samplePsmCsv(): string {
  const lines = ["too_cheap,cheap,expensive,too_expensive,buy_likelihood_cheap,buy_likelihood_expensive"];
  const r = (x: number) => Math.round(x);
  for (let i = 0; i < 60; i++) {
    const base = 12 + ((i * 7) % 17); // 12..28, evenly mixed
    const row = [base * (0.3 + (i % 5) * 0.06), base * (0.6 + (i % 4) * 0.06), base * (1.1 + (i % 3) * 0.12), base * (1.5 + (i % 4) * 0.15)];
    lines.push([...row.map(r), 60 + ((i * 11) % 35), 15 + ((i * 13) % 30)].join(","));
  }
  return lines.join("\n");
}
