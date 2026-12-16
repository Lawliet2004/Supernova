import { describe, expect, it } from "vitest";
import { parseInterviews, parseLines, parseList, parseProducts, parsePsm, samplePsmCsv } from "./research";

describe("research parsers", () => {
  it("splits lists and lines", () => {
    expect(parseList(" IN, br;\nVN ,, ")).toEqual(["IN", "br", "VN"]);
    expect(parseLines("Notion (software), Inc.\n\n  Evernote ")).toEqual(["Notion (software), Inc.", "Evernote"]);
  });

  it("parses Van Westendorp CSV with or without a header", () => {
    const withHeader = parsePsm("Too Cheap,cheap,expensive,too_expensive\n5,10,20,30\n4,8,x,25\n");
    expect(withHeader.rows).toEqual([{ too_cheap: 5, cheap: 10, expensive: 20, too_expensive: 30 }]);
    expect(withHeader.skipped).toBe(1);
    const bare = parsePsm("5,10,20,30,80,20\n6,11,21,31");
    expect(bare.rows[0]).toEqual({ too_cheap: 5, cheap: 10, expensive: 20, too_expensive: 30, buy_likelihood_cheap: 80, buy_likelihood_expensive: 20 });
    expect(bare.rows[1]).toEqual({ too_cheap: 6, cheap: 11, expensive: 21, too_expensive: 31 });
    // Unknown columns never reach the strict tool schema.
    const extra = parsePsm("id,too_cheap,cheap,expensive,too_expensive\n7,1,2,3,4");
    expect(extra.rows).toEqual([{ too_cheap: 1, cheap: 2, expensive: 3, too_expensive: 4 }]);
    expect(parsePsm(samplePsmCsv()).rows).toHaveLength(60);
  });

  it("splits interviews on ## headers with optional segments", () => {
    const out = parseInterviews("loose intro\n## P1 | SMB\nfirst\nmore\n## P2\nsecond\n## Empty\n");
    expect(out).toEqual([
      { participant: "Interview 1", text: "loose intro" },
      { participant: "P1", segment: "SMB", text: "first\nmore" },
      { participant: "P2", text: "second" },
    ]);
  });

  it("parses product CSV and reports bad rows", () => {
    const { products, errors } = parseProducts('name,price,rating,is_you,features\nUs,29,,yes,"A;B"\nThem,49,4.5,,A;C\nBad,abc,,,A');
    expect(products).toEqual([
      { name: "Us", price: 29, features: ["A", "B"], is_you: true },
      { name: "Them", price: 49, features: ["A", "C"], rating: 4.5 },
    ]);
    expect(errors[0]).toMatch(/Row 4/);
    expect(parseProducts("name,price\nx,1").errors[0]).toMatch(/features/);
  });
});
