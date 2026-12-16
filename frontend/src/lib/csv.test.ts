import { describe, expect, it } from "vitest";
import { csvToRecords, parseCsv, parseNumbers } from "./csv";

describe("csv", () => {
  it("parses quotes, escaped quotes, CRLF and skips blank lines", () => {
    expect(parseCsv('a,b\r\n"x, y","he said ""hi"""\n\n1,2')).toEqual([
      ["a", "b"],
      ["x, y", 'he said "hi"'],
      ["1", "2"],
    ]);
  });

  it("turns rows into records with numbers", () => {
    expect(csvToRecords("id,amount,country\nE1,1200.5,DE\nE2,,US")).toEqual([
      { id: "E1", amount: 1200.5, country: "DE" },
      { id: "E2", amount: "", country: "US" },
    ]);
  });

  it("extracts numbers from free text", () => {
    expect(parseNumbers("12, 15; 18\n20 abc -3.5")).toEqual([12, 15, 18, 20, -3.5]);
  });
});
