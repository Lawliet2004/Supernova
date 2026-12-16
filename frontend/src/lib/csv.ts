/** Minimal RFC 4180 CSV parser: quoted fields, escaped quotes ("") and CRLF. Drops blank lines. */
export function parseCsv(text: string, delimiter = ","): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') {
        field += '"';
        i++;
      } else if (ch === '"') quoted = false;
      else field += ch;
    } else if (ch === '"' && field === "") quoted = true;
    else if (ch === delimiter) {
      row.push(field);
      field = "";
    } else if (ch === "\n" || ch === "\r") {
      if (ch === "\r" && text[i + 1] === "\n") i++;
      row.push(field);
      if (row.some((c) => c.trim() !== "")) rows.push(row);
      row = [];
      field = "";
    } else field += ch;
  }
  row.push(field);
  if (row.some((c) => c.trim() !== "")) rows.push(row);
  return rows;
}

/** CSV with a header row → objects. Numeric-looking cells become numbers. */
export function csvToRecords(text: string): Record<string, string | number>[] {
  const [header, ...rows] = parseCsv(text.trim());
  if (!header) return [];
  const keys = header.map((h) => h.trim());
  return rows.map((r) =>
    Object.fromEntries(
      keys.map((k, i) => {
        const raw = (r[i] ?? "").trim();
        const n = Number(raw);
        return [k, raw !== "" && Number.isFinite(n) ? n : raw];
      }),
    ),
  );
}

/** Pull every number out of free text ("12, 15; 18\n20" → [12, 15, 18, 20]). */
export function parseNumbers(text: string): number[] {
  return text
    .split(/[\s,;]+/)
    .filter(Boolean)
    .map(Number)
    .filter((n) => Number.isFinite(n));
}
