import { describe, expect, it } from "vitest";
import { estimateStrength } from "./password";
import { isAppPath } from "./routes";

describe("estimateStrength", () => {
  it("rates common passwords as very weak", () => {
    for (const pw of ["password", "Password1", "qwerty", "123456"]) {
      expect(estimateStrength(pw).score).toBe(0);
    }
  });
  it("penalises sequences and repeats", () => {
    const s = estimateStrength("abcd1234");
    expect(s.score).toBeLessThanOrEqual(1);
    expect(s.warnings.join(" ")).toMatch(/sequences/);
  });
  it("rates long random passphrases as strong", () => {
    const s = estimateStrength("violet-Harbor-73-quietly-ROCKET");
    expect(s.score).toBeGreaterThanOrEqual(3);
    expect(s.crackTime).not.toBe("instantly");
    expect(s.crackTime).not.toMatch(/e\+/); // never scientific notation
    expect(estimateStrength("x".repeat(3) + "Q9!vL#2mZ@7kT$4wR&8pN*1").crackTime).toBe("effectively forever");
  });
  it("handles empty input", () => {
    expect(estimateStrength("").bits).toBe(0);
  });
});

describe("isAppPath", () => {
  it("routes /app and below to the workspace, everything else to the landing page", () => {
    expect(isAppPath("/app")).toBe(true);
    expect(isAppPath("/app/security")).toBe(true);
    expect(isAppPath("/")).toBe(false);
    expect(isAppPath("/apple")).toBe(false);
  });
});
