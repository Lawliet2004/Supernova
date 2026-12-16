import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import App from "./App";

function mockFetch(routes: Record<string, unknown>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const body = routes[url];
      if (body === undefined) return new Response("{}", { status: 404 });
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("App", () => {
  it("shows the empty state and a missing-key warning", async () => {
    mockFetch({
      "/api/config": { auth_required: false, ai_configured: false, model: "gpt-x", agent_engine: "langgraph", max_message_chars: 4000, tools: [] },
      "/api/conversations": [],
    });
    render(<App />);
    expect(await screen.findByText("How can I help today?")).toBeInTheDocument();
    expect(screen.getByText(/no OpenAI API key/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("shows a retry screen when the server is down", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("network"); }));
    render(<App />);
    expect(await screen.findByText(/Can't reach the Jarvis server/)).toBeInTheDocument();
  });

  it("asks for an access token when the server requires one", async () => {
    mockFetch({
      "/api/config": { auth_required: true, ai_configured: true, model: "gpt-x", agent_engine: "native", max_message_chars: 4000, tools: [] },
    });
    render(<App />);
    expect(await screen.findByRole("dialog", { name: "Access token required" })).toBeInTheDocument();
  });
});
