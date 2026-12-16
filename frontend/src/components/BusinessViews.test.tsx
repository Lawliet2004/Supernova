import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { SalesView } from "./SalesView";
import { StrategyView, groupOkrs, parseDecision } from "./StrategyView";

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

describe("Sales tab", () => {
  it("sends typed lead records and shows grades with next steps", async () => {
    const calls = mockTool({
      lead_scoring: {
        leads: [{ id: "L-101", score: 91, fit: 90, intent: 92, grade: "A", is_mql: true, reasons: ["VP buyer"], next_action: "Book a call today" }],
        grade_counts: { A: 1 },
        mql_count: 1,
        average_score: 91,
        insights: [],
      },
    });
    render(<SalesView />);
    fireEvent.click(screen.getByRole("button", { name: "Score leads" }));
    expect(await screen.findByText("Book a call today")).toBeInTheDocument();
    const body = calls[0].body as { leads: Record<string, unknown>[]; target_industries: string[]; mql_threshold: number };
    expect(body.leads[0]).toMatchObject({ id: "L-101", company_size: 240, budget_confirmed: true, demo_requested: true });
    expect(body.leads[1]).toMatchObject({ budget_confirmed: false });
    expect(body.target_industries).toEqual(["software", "fintech", "healthcare"]);
    expect(body.mql_threshold).toBe(60);
  });

  it("refuses malformed commission tiers without calling the server", () => {
    const calls = mockTool({});
    render(<SalesView />);
    fireEvent.change(screen.getByLabelText(/Tiers/), { target: { value: "lots" } });
    fireEvent.click(screen.getByRole("button", { name: "Calculate payouts" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Tiers must look like");
    expect(calls).toHaveLength(0);
  });
});

describe("Strategy & ops tab", () => {
  it("parses the decision CSV into options and criteria", () => {
    const { options, criteria } = parseDecision("criterion,weight,direction,A,B\nCost,60,lower_better,10,20\nFit,40,,7,9");
    expect(options).toEqual(["A", "B"]);
    expect(criteria[0]).toEqual({ name: "Cost", weight: 60, direction: "lower_better", scores: [10, 20] });
    expect(criteria[1].direction).toBe("higher_better");
  });

  it("groups key-result rows under their objective", () => {
    const objs = groupOkrs("objective,owner,key_result,start,target,current\nGrow,CEO,ARR,1,2,1.5\nGrow,CEO,Logos,0,10,4\nShip,,Deploys,5,20,9");
    expect(objs).toHaveLength(2);
    expect(objs[0]).toMatchObject({ title: "Grow", owner: "CEO" });
    expect(objs[0].key_results).toHaveLength(2);
    expect(objs[1]).not.toHaveProperty("owner");
  });

  it("sends task dependencies as lists and shows the deadline odds", async () => {
    const calls = mockTool({
      project_estimator: {
        expected_duration_days: 30,
        std_dev_days: 3,
        p50_days: 30,
        p80_days: 33,
        p95_days: 36,
        critical_path: ["A", "B"],
        deadline_probability_pct: 87,
        pert_deadline_probability_pct: 90,
        finish_date_p50: null,
        finish_date_p80: null,
        tasks: [{ id: "A", name: "Discovery", expected_days: 5, early_start: 0, early_finish: 5, slack_days: 0, critical: true, criticality_pct: 100 }],
        insights: [],
      },
    });
    render(<StrategyView />);
    fireEvent.click(screen.getByRole("button", { name: "Simulate project" }));
    expect(await screen.findByText("87%")).toBeInTheDocument();
    const tasks = (calls[0].body.tasks as Record<string, unknown>[]);
    expect(tasks[0]).not.toHaveProperty("depends_on");
    expect(tasks[5]).toMatchObject({ id: "F", depends_on: ["D", "E"] });
    expect(calls[0].body.deadline_days).toBe(40);
  });
});
