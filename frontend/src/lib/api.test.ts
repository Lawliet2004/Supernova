import { describe, expect, it } from "vitest";
import { createSseParser } from "./api";
import { fromStored } from "../components/ChatView";

describe("createSseParser", () => {
  it("parses events split across arbitrary chunk boundaries", () => {
    const parse = createSseParser();
    const wire =
      'event: meta\ndata: {"conversation_id":"abc","model":"m","prompt_version":"v1"}\n\n' +
      'event: token\ndata: {"text":"Hel"}\n\nevent: token\ndata: {"text":"lo"}\n\n' +
      'event: done\ndata: {"usage":{"input_tokens":1,"output_tokens":2}}\n\n';
    const events = [];
    for (let i = 0; i < wire.length; i += 7) events.push(...parse(wire.slice(i, i + 7)));
    expect(events.map((e) => e.type)).toEqual(["meta", "token", "token", "done"]);
    const text = events.flatMap((e) => (e.type === "token" ? [e.data.text] : [])).join("");
    expect(text).toBe("Hello");
  });

  it("handles CRLF and ignores malformed data", () => {
    const parse = createSseParser();
    expect(parse('event: token\r\ndata: {"text":"a"}\r\n\r\nevent: x\ndata: {bad\n\n')).toEqual([
      { type: "token", data: { text: "a" } },
    ]);
  });
});

describe("fromStored", () => {
  it("attaches tool rows to the following assistant message", () => {
    const ui = fromStored([
      { id: 1, role: "user", content: "q", tool: null, ok: null },
      { id: 2, role: "tool", content: "", tool: "calculator", ok: true },
      { id: 3, role: "assistant", content: "a", tool: null, ok: null },
    ]);
    expect(ui.map((m) => m.role)).toEqual(["user", "assistant"]);
    expect(ui[1].tools).toEqual([{ id: "2", name: "calculator", status: "ok" }]);
  });
});
