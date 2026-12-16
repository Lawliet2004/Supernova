// Client-side password strength estimate. The password never leaves the browser.

export interface Strength {
  score: 0 | 1 | 2 | 3 | 4;
  label: "Very weak" | "Weak" | "Fair" | "Strong" | "Very strong";
  bits: number;
  crackTime: string;
  warnings: string[];
}

const COMMON = new Set([
  "password", "123456", "12345678", "123456789", "qwerty", "abc123", "111111", "letmein",
  "welcome", "monkey", "dragon", "iloveyou", "admin", "login", "princess", "sunshine",
  "football", "baseball", "master", "shadow", "passw0rd", "trustno1", "1234567890",
  "qwertyuiop", "starwars", "whatever", "superman", "hello", "freedom", "changeme",
]);
const SEQUENCES = ["abcdefghijklmnopqrstuvwxyz", "0123456789", "qwertyuiop", "asdfghjkl", "zxcvbnm"];

function hasSequence(pw: string, len = 4): boolean {
  const lower = pw.toLowerCase();
  for (const seq of SEQUENCES) {
    for (const s of [seq, [...seq].reverse().join("")]) {
      for (let i = 0; i + len <= s.length; i++) if (lower.includes(s.slice(i, i + len))) return true;
    }
  }
  return false;
}

function humanTime(seconds: number): string {
  if (seconds < 1) return "instantly";
  const units: [number, string][] = [
    [60, "seconds"], [60, "minutes"], [24, "hours"], [365, "days"], [100, "years"], [Infinity, "centuries"],
  ];
  let v = seconds;
  for (const [step, name] of units) {
    if (name === "centuries" && v >= 1000) return "effectively forever";
    if (v < step) return `${Math.round(v)} ${name}`;
    v /= step;
  }
  return "effectively forever";
}

/** Rough entropy estimate with penalties for well-known weak patterns. */
export function estimateStrength(pw: string): Strength {
  const warnings: string[] = [];
  let pool = 0;
  if (/[a-z]/.test(pw)) pool += 26;
  if (/[A-Z]/.test(pw)) pool += 26;
  if (/\d/.test(pw)) pool += 10;
  if (/[^A-Za-z0-9]/.test(pw)) pool += 33;
  if (/[^\x00-\x7F]/.test(pw)) pool += 100;
  let bits = pw.length && pool ? pw.length * Math.log2(pool) : 0;

  const base = pw.toLowerCase().replace(/[^a-z0-9]/g, "").replace(/\d+$/, "");
  if (COMMON.has(pw.toLowerCase()) || COMMON.has(base)) {
    bits = Math.min(bits, 10);
    warnings.push("This is one of the most common passwords.");
  }
  if (hasSequence(pw)) {
    bits *= 0.6;
    warnings.push("Avoid keyboard or alphabet sequences like 'abcd' or '1234'.");
  }
  if (/(.)\1{2,}/.test(pw)) {
    bits *= 0.75;
    warnings.push("Avoid repeated characters like 'aaa'.");
  }
  if (/(19|20)\d{2}/.test(pw)) {
    bits *= 0.85;
    warnings.push("Years and dates are easy to guess.");
  }
  if (pw.length > 0 && pw.length < 12) warnings.push("Use at least 12 characters; a passphrase of 4+ random words is best.");

  bits = Math.round(bits);
  const score = (bits < 28 ? 0 : bits < 36 ? 1 : bits < 60 ? 2 : bits < 80 ? 3 : 4) as Strength["score"];
  const labels = ["Very weak", "Weak", "Fair", "Strong", "Very strong"] as const;
  // Offline attack against a fast hash at ~10^10 guesses/second, average case.
  const seconds = Math.pow(2, bits) / 2 / 1e10;
  return { score, label: labels[score], bits, crackTime: humanTime(seconds), warnings };
}

/** SHA-1 hex (uppercase) via WebCrypto, used only for the k-anonymity breach lookup. */
export async function sha1Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-1", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("")
    .toUpperCase();
}
