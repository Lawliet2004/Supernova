import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import Landing from "./Landing";
import { canUseWebGL } from "./Hero3D";

afterEach(cleanup);

describe("Landing", () => {
  it("renders the hero, CTA to the workspace and all sections", () => {
    render(<Landing />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/business co.pilot/i);
    const ctas = screen.getAllByRole("link", { name: /workspace/i });
    expect(ctas.length).toBeGreaterThanOrEqual(2);
    ctas.forEach((a) => expect(a).toHaveAttribute("href", "/app"));
    for (const id of ["features", "how", "architecture", "new", "sales", "strategy", "ai", "automation", "tools", "usecases", "cyber", "security", "faq"]) {
      expect(document.getElementById(id)).not.toBeNull();
    }
  });

  it("nav links point at sections that exist", () => {
    render(<Landing />);
    const nav = screen.getByRole("navigation", { name: "Sections" });
    for (const a of Array.from(nav.querySelectorAll("a"))) {
      const id = a.getAttribute("href")!.slice(1);
      expect(document.getElementById(id), id).not.toBeNull();
    }
  });

  it("advertises the right tool count, and the groups add up to it", () => {
    render(<Landing />);
    expect(screen.getByRole("heading", { name: "88 tools, one assistant" })).toBeInTheDocument();
    const listed = Array.from(document.querySelectorAll(".tool-group li")).length;
    expect(listed).toBe(88);
  });

  it("gives screen readers the 3D carousel as a plain list", () => {
    render(<Landing />);
    expect(screen.getByText(/Lead scoring: Fit × intent/)).toBeInTheDocument();
    expect(screen.getByText(/Carbon footprint: Scope 1–3/)).toBeInTheDocument();
    expect(screen.getByText(/Price sensitivity: Van Westendorp/)).toBeInTheDocument();
  });

  it("flip cards toggle with keyboard/tap and expose state", async () => {
    render(<Landing />);
    const card = screen.getByRole("button", { name: /Founders & CEOs/ });
    expect(card).toHaveAttribute("aria-pressed", "false");
    card.click();
    expect(await screen.findByRole("button", { name: /Founders & CEOs: show summary/ })).toHaveAttribute("aria-pressed", "true");
  });

  it("gives screen readers the full rotating-word list", () => {
    render(<Landing />);
    expect(screen.getByText(/cash runway, which leads to call first, next quarter's revenue/)).toBeInTheDocument();
  });

  it("falls back to 2D visuals when WebGL is unavailable", () => {
    expect(canUseWebGL()).toBe(false); // jsdom has no WebGL
    const { container } = render(<Landing />);
    expect(container.querySelector(".hero3d.fallback .orb-fallback")).not.toBeNull();
    expect(container.querySelector(".scape3d.fallback .scape-fallback")).not.toBeNull();
    expect(container.querySelector(".shield3d.fallback .shield-fallback")).not.toBeNull();
    expect(container.querySelector(".funnel3d.fallback .funnel-fallback")).not.toBeNull();
  });

  it("labels the illustrative animations for assistive tech", () => {
    render(<Landing />);
    expect(screen.getByRole("img", { name: /Automation flow/ })).toBeInTheDocument();
    expect(screen.getByLabelText(/suspicious email being scanned/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Anomaly detection illustration/)).toBeInTheDocument();
    for (const name of [/Cohort retention illustration/, /NPS illustration/, /Project risk illustration/, /Market sizing illustration/, /Carbon footprint illustration/, /Contract scanner illustration/]) {
      expect(screen.getByRole("img", { name })).toBeInTheDocument();
    }
  });
});
