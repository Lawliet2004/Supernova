import { describe, expect, it } from "vitest";
import { csvToToolRecords, splitList } from "./records";

describe("csvToToolRecords", () => {
  it("keeps ids as text, converts yes/no and lists, and drops empty cells", () => {
    const rows = csvToToolRecords("id,size,demo,deps,note\n1001,40,yes,A;B,\n1002,,no,,hi", {
      text: ["id", "note"],
      bool: ["demo"],
      list: ["deps"],
    });
    expect(rows[0]).toEqual({ id: "1001", size: 40, demo: true, deps: ["A", "B"] });
    expect(rows[1]).toEqual({ id: "1002", demo: false, note: "hi" });
  });

  it("splits lists on commas, semicolons and new lines", () => {
    expect(splitList("software, fintech;\nhealthcare,,")).toEqual(["software", "fintech", "healthcare"]);
  });
});
