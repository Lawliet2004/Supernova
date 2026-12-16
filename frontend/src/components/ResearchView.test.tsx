import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ResearchView } from "./ResearchView";

class RO {
  observe() {}
  unobserve() {}
  disconnect() {}
}

function mockTool(responses: Record<string, unknown>) {
  const calls: { tool: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal("ResizeObserver", RO);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const tool = decodeURIComponent(url.split("/")[3]);
      calls.push({ tool, body: JSON.parse(String(init?.body ?? "{}")) });
      const data = responses[tool];
      return new Response(JSON.stringify(data ? { tool, ok: true, data } : { tool, ok: false, error: { code: "x", message: "nope" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return calls;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Research tab", () => {
  it("renders all ten research cards", () => {
    mockTool({});
    render(<ResearchView />);
    for (const t of ["Scholarly research", "Public company financials", "Know your business (KYB)", "Open-source traction", "Attention trends", "Market-entry country scan", "App Store competitors", "Price sensitivity (Van Westendorp)", "Customer interview synthesis", "Competitor landscape"]) {
      expect(screen.getByRole("heading", { name: t })).toBeTruthy();
    }
  });

  it("sends parsed projects and shows repo health", async () => {
    const calls = mockTool({
      open_source_traction: {
        repos: [{ repo: "acme/fast", description: null, stars: 1200, stars_per_month: 40, forks: 3, license: null, archived: false, days_since_push: 2, commits_last_12w: 30, commit_momentum_pct: 20, active_weeks_of_52: 40, health_score: 81, url: "https://github.com/acme/fast" }],
        packages: [],
        errors: [],
        insights: ["acme/fast has the largest community."],
      },
    });
    render(<ResearchView />);
    fireEvent.click(screen.getByRole("button", { name: "Measure traction" }));
    expect(await screen.findByText("81/100")).toBeTruthy();
    expect(screen.getByText("no license")).toBeTruthy();
    expect(calls[0].body).toEqual({ projects: ["langchain-ai/langgraph", "run-llama/llama_index", "pypi:langgraph", "pypi:llama-index"] });
  });

  it("runs the pricing survey with optional prices and shows the range", async () => {
    const calls = mockTool({
      price_sensitivity_meter: {
        currency: "USD", respondents: 60, excluded_inconsistent: 0, point_of_marginal_cheapness: 12.5, optimal_price_point: 14, indifference_price_point: 17, point_of_marginal_expensiveness: 24.2,
        acceptable_range: [12.5, 24.2], current_price_position: "above the acceptable range",
        curves: [{ price: 5, too_cheap_pct: 100, cheap_pct: 100, expensive_pct: 0, too_expensive_pct: 0 }], nms: null, insights: ["Acceptable price range: USD 12.5 to USD 24.2."],
      },
    });
    render(<ResearchView />);
    fireEvent.click(screen.getByRole("button", { name: "Find price range" }));
    expect(await screen.findByText("USD 12.5–24.2")).toBeTruthy();
    expect(screen.getByText("above the acceptable range")).toBeTruthy();
    const args = calls[0].body;
    expect((args.responses as unknown[]).length).toBe(60);
    expect(args.current_price).toBe(29);
    expect(args.unit_cost).toBe(4);
  });

  it("shows the API error for a failed lookup", async () => {
    mockTool({});
    render(<ResearchView />);
    fireEvent.click(screen.getByRole("button", { name: "Verify entity" }));
    expect(await screen.findByText("nope")).toBeTruthy();
  });
});
