import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { PhoneView, customLlmUrl, isPrivateOrigin, tidyNumber, type PhoneLine } from "./PhoneView";

const EMPTY: PhoneLine = {
  configured: false,
  enabled: false,
  key_hint: null,
  allowed_callers: [],
  last_refused: null,
  last_refused_at: null,
  last_call_at: null,
};

function mockApi(handler: (method: string, url: string, body: unknown) => unknown) {
  const calls: { method: string; url: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method, url, body });
      const data = handler(method, url, body);
      return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
  return calls;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("phone helpers", () => {
  it("builds the Custom LLM base URL", () => {
    expect(customLlmUrl("https://jarvis.example.com/")).toBe("https://jarvis.example.com/phone/vapi");
  });
  it("flags addresses the voice platform cannot reach", () => {
    expect(isPrivateOrigin("http://localhost:5173")).toBe(true);
    expect(isPrivateOrigin("https://192.168.1.5")).toBe(true);
    expect(isPrivateOrigin("http://jarvis.example.com")).toBe(true);
    expect(isPrivateOrigin("https://abc.trycloudflare.com")).toBe(false);
  });
  it("tidies typed numbers", () => {
    expect(tidyNumber("+91 98765-43210")).toBe("+919876543210");
    expect(tidyNumber("0044 (20) 7946 0000")).toBe("+442079460000");
  });
});

describe("Phone line tab", () => {
  it("creates a key, shows it once, and allows a caller", async () => {
    let line: PhoneLine = { ...EMPTY };
    const calls = mockApi((method, url, body) => {
      if (method === "POST" && url === "/api/phone/key") {
        line = { ...line, configured: true, enabled: true, key_hint: "wxyz" };
        return { ...line, key: "jph_secretwxyz" };
      }
      if (method === "PATCH") {
        line = { ...line, ...(body as Partial<PhoneLine>) };
        return line;
      }
      return line;
    });
    render(<PhoneView onAuthError={() => undefined} />);

    fireEvent.click(await screen.findByRole("button", { name: "Create line key" }));
    expect(await screen.findByText("jph_secretwxyz")).toBeTruthy();
    expect(screen.getByText("jph_…wxyz")).toBeTruthy();

    fireEvent.change(screen.getByLabelText(/Phone number/), { target: { value: "+91 98765 43210" } });
    fireEvent.click(screen.getByRole("button", { name: "Allow" }));
    expect(await screen.findByText("+919876543210")).toBeTruthy();
    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ allowed_callers: ["+919876543210"] });
  });

  it("offers to allow the last refused caller", async () => {
    const calls = mockApi((method, _url, body) => ({
      ...EMPTY,
      configured: true,
      enabled: true,
      key_hint: "abcd",
      last_refused: "+14155550100",
      last_refused_at: "2026-12-15T10:00:00+00:00",
      ...(method === "PATCH" ? (body as object) : {}),
    }));
    render(<PhoneView onAuthError={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Allow this number" }));
    await screen.findAllByText("+14155550100");
    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ allowed_callers: ["+14155550100"] });
  });

  it("toggles the line off", async () => {
    const calls = mockApi((method, _url, body) => ({
      ...EMPTY,
      configured: true,
      enabled: true,
      key_hint: "abcd",
      ...(method === "PATCH" ? (body as object) : {}),
    }));
    render(<PhoneView onAuthError={() => undefined} />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Answer calls" }));
    expect(await screen.findByText("Off")).toBeTruthy();
    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ enabled: false });
  });
});
