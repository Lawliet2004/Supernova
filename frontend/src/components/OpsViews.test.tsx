import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { FinanceOpsView } from "./FinanceOpsView";
import { PeopleSupplyView, parseMarketRates, parseSkus } from "./PeopleSupplyView";
import { GovernanceView } from "./GovernanceView";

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

describe("Finance ops tab", () => {
  it("renders all six cards", () => {
    mockTool({});
    render(<FinanceOpsView />);
    for (const name of ["Financial statements", "13-week cash flow", "Receivables & collections", "Budget vs actual", "Bank statement analyzer", "Price-volume-mix bridge"])
      expect(screen.getByRole("heading", { name })).toBeInTheDocument();
  });

  it("sends typed accounts and shows ratios with a status", async () => {
    const calls = mockTool({
      financial_statements: {
        income_statement: [{ section: "income", label: "Net income", amount: 184, pct_of_revenue: 18.4 }],
        balance_sheet: [],
        revenue: 1000,
        gross_profit: 600,
        ebitda: 300,
        net_income: 184,
        gross_margin_pct: 60,
        net_margin_pct: 18.4,
        balance_check: 0,
        balances: true,
        ratios: [{ name: "Current ratio", value: 5.33, unit: "x", status: "good", benchmark: "1.5-3x" }],
        insights: ["Looks healthy."],
      },
    });
    render(<FinanceOpsView />);
    fireEvent.click(screen.getByRole("button", { name: "Build statements" }));
    expect(await screen.findByText("Current ratio")).toBeInTheDocument();
    expect(screen.getByText("Balance sheet balances")).toBeInTheDocument();
    const body = calls[0].body as { accounts: Record<string, unknown>[]; period_months: number };
    expect(body.accounts[0]).toEqual({ name: "Product sales", type: "revenue", amount: 1250000 });
    expect(body.period_months).toBe(12);
  });

  it("keeps invoice ids as text and passes annual revenue", async () => {
    const calls = mockTool({});
    render(<FinanceOpsView />);
    fireEvent.click(screen.getByRole("button", { name: "Age receivables" }));
    await screen.findByRole("alert");
    const body = calls[0].body as { invoices: Record<string, unknown>[]; annual_revenue: number };
    expect(body.invoices[0]).toMatchObject({ customer: "Northwind", invoice_id: "INV-1042", amount_due: 18500 });
    expect(typeof body.invoices[0].due_date).toBe("string");
    expect(body.annual_revenue).toBe(1200000);
  });
});

describe("People & supply chain tab", () => {
  it("parses demand lists and market rates", () => {
    expect(parseSkus("sku,unit_value,demand\nA-1,2.5,1;2;3")).toEqual([{ sku: "A-1", unit_value: 2.5, demand: [1, 2, 3] }]);
    expect(parseMarketRates("L1=100; L2 = 200\nbad")).toEqual([
      { level: "L1", midpoint: 100 },
      { level: "L2", midpoint: 200 },
    ]);
  });

  it("sends staff availability and skills as lists, and shows gaps", async () => {
    const calls = mockTool({
      shift_scheduler: {
        assignments: [{ shift_id: "MON-PM", day: "Mon", start: "16:00", end: "23:00", hours: 7, required: 1, assigned: [], unfilled: 1, reason: "nobody else with skill 'keyholder'" }],
        staff: [{ name: "Asha", shifts: 0, hours: 0, max_hours: 24, utilisation_pct: 0, cost: null }],
        coverage_pct: 0,
        unfilled_slots: 1,
        total_hours: 0,
        total_cost: null,
        hours_spread: 0,
        insights: [],
      },
    });
    render(<PeopleSupplyView />);
    fireEvent.click(screen.getByRole("button", { name: "Build rota" }));
    expect(await screen.findByText(/1 short: nobody else with skill/)).toBeInTheDocument();
    const body = calls[0].body as { shifts: Record<string, unknown>[]; staff: Record<string, unknown>[] };
    expect(body.staff[0]).toEqual({ name: "Asha", max_hours: 24, available_days: ["Mon", "Tue", "Sat"], skills: ["keyholder"], hourly_rate: 22 });
    expect(body.staff[1]).toEqual({ name: "Ben", max_hours: 16, hourly_rate: 18 });
    expect(body.shifts[0]).toEqual({ id: "MON-AM", day: "Mon", start: "08:00", end: "16:00", required: 2 });
  });

  it("refuses a malformed depot without calling the server", () => {
    const calls = mockTool({});
    render(<PeopleSupplyView />);
    fireEvent.change(screen.getByLabelText("Depot (name, lat, lon)"), { target: { value: "Depot only" } });
    fireEvent.click(screen.getByRole("button", { name: "Optimise routes" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Depot must be");
    expect(calls).toHaveLength(0);
  });
});

describe("Product & governance tab", () => {
  it("converts privacy lists and yes/no columns", async () => {
    const calls = mockTool({
      privacy_data_map: {
        score: 52,
        grade: "D",
        findings: [{ check: "Health questionnaire: Special-category data", severity: "high", detail: "health data", recommendation: "Get explicit consent." }],
        activities: [{ name: "Health questionnaire", risk: "high", sensitive: true, findings: 1 }],
        processors: [],
        countries: [],
        dpia_recommended: ["Health questionnaire"],
        insights: [],
      },
    });
    render(<GovernanceView />);
    fireEvent.click(screen.getByRole("button", { name: "Review privacy" }));
    expect(await screen.findByText("Health questionnaire: Special-category data")).toBeInTheDocument();
    const body = calls[0].body as { jurisdiction: string; activities: Record<string, unknown>[] };
    expect(body.jurisdiction).toBe("eu_gdpr");
    expect(body.activities[0]).toMatchObject({ data_categories: ["name", "email", "phone"], processors: ["AWS", "Stripe"], processor_agreements: true, encrypted: true, records: 40000 });
    expect(body.activities[1]).not.toHaveProperty("retention_days");
    expect(body.activities[1]).toMatchObject({ processor_agreements: false });
  });

  it("sends only the health metrics that were filled in", async () => {
    const calls = mockTool({
      business_health_score: {
        score: 71,
        grade: "B",
        metrics: [{ metric: "runway_months", label: "Runway", dimension: "Resilience", value: 14, score: 56, status: "watch", benchmark: "" }],
        dimensions: [{ dimension: "Resilience", score: 56 }],
        strengths: [],
        red_flags: [],
        actions: ["Runway is short."],
        investor_update: "# Acme Analytics: investor update",
        insights: [],
      },
    });
    render(<GovernanceView />);
    const card = screen.getByRole("heading", { name: "Business health score & investor update" }).closest("section")!;
    fireEvent.change(within(card).getByLabelText("CAC payback"), { target: { value: "" } });
    fireEvent.click(within(card).getByRole("button", { name: "Calculate" }));
    expect(await screen.findByText("Investor update draft (Markdown)")).toBeInTheDocument();
    const body = calls[0].body;
    expect(body).not.toHaveProperty("cac_payback_months");
    expect(body).toMatchObject({ stage: "series_a", company_name: "Acme Analytics", runway_months: 14 });
  });
});
