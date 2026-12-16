import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { AutomationView } from "./AutomationView";
import { InsightsView } from "./InsightsView";
import { PhishingPanel } from "./CyberPanels";

// Recharts measures its container; jsdom has no ResizeObserver.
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

describe("Automation tab", () => {
  it("sends parsed CSV records and JSON rules, then shows the routing", async () => {
    const calls = mockTool({
      rules_engine: {
        rule_hits: [],
        routing: [{ record: "EXP-101", rule: "Large spend", action: "CFO approval" }],
        unmatched: 0,
        action_counts: { "CFO approval": 1 },
      },
    });
    render(<AutomationView />);
    fireEvent.click(screen.getByRole("button", { name: "Run rules" }));
    expect(await screen.findByText("EXP-101")).toBeInTheDocument();
    const body = calls[0].body as { records: Record<string, unknown>[]; rules: unknown[]; id_field: string };
    expect(calls[0].tool).toBe("rules_engine");
    expect(body.id_field).toBe("id");
    expect(body.records[0]).toMatchObject({ id: "EXP-101", amount: 12500, country: "US" });
    expect(body.rules).toHaveLength(3);
  });

  it("refuses invalid rule JSON without calling the server", () => {
    const calls = mockTool({});
    render(<AutomationView />);
    fireEvent.change(screen.getByLabelText(/Rules \(JSON/), { target: { value: "{not json" } });
    fireEvent.click(screen.getByRole("button", { name: "Run rules" }));
    expect(screen.getByRole("alert")).toHaveTextContent("valid JSON");
    expect(calls).toHaveLength(0);
  });
});

describe("Forecasts & AI tab", () => {
  it("nests the growth range for the Monte Carlo tool", async () => {
    const calls = mockTool({
      monte_carlo_scenarios: {
        probability_cash_out_pct: 12.5,
        median_cash_out_month: 19,
        ending_cash_p10: -1,
        ending_cash_p50: 2,
        ending_cash_p90: 3,
        fan: [{ month: 1, p10: 1, p50: 2, p90: 3 }],
        summary: "Moderate risk",
      },
    });
    render(<InsightsView />);
    const buttons = screen.getAllByRole("button", { name: "Calculate" });
    // Card order: Forecast, (Anomaly has its own button), Monte Carlo, A/B, Inventory.
    fireEvent.click(buttons[1]);
    expect(await screen.findByText("Moderate risk")).toBeInTheDocument();
    expect(calls[0].tool).toBe("monte_carlo_scenarios");
    expect(calls[0].body.revenue_growth_pct).toEqual({ low: -1, likely: 4, high: 8 });
    expect(calls[0].body).not.toHaveProperty("g_low");
  });
});

describe("Phishing panel", () => {
  it("shows the verdict and recommended actions", async () => {
    mockTool({
      phishing_analyzer: {
        verdict: "likely phishing",
        risk_score: 88,
        from_address: "billing@acme-payments.co",
        reply_to: null,
        subject: "x",
        links: [],
        attachments: [],
        findings: [{ check: "SPF", severity: "high", detail: "SPF result: fail.", recommendation: "" }],
        recommended_actions: ["Do not click links, open attachments or reply."],
        note: "Analysed offline.",
      },
    });
    render(<PhishingPanel />);
    fireEvent.click(screen.getByRole("button", { name: "Load a sample" }));
    fireEvent.click(screen.getByRole("button", { name: "Analyse email" }));
    expect(await screen.findByText("likely phishing")).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Phishing risk score" })).toHaveAttribute("aria-valuenow", "88");
    expect(screen.getByText(/Do not click links/)).toBeInTheDocument();
  });
});
