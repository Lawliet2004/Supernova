import { describe, expect, it } from "vitest";
import { groupTasks, type TaskItem } from "./TasksView";

const t = (id: string, due: string | null): TaskItem => ({
  id, title: id, notes: "", due_date: due, priority: "medium", status: "open", source: "user", overdue: false,
});

describe("groupTasks", () => {
  it("buckets by due date relative to today", () => {
    const g = groupTasks([t("a", "2026-01-01"), t("b", "2026-06-01"), t("c", "2026-12-31"), t("d", null)], "2026-06-01");
    expect(g.Overdue.map((x) => x.id)).toEqual(["a"]);
    expect(g.Today.map((x) => x.id)).toEqual(["b"]);
    expect(g.Upcoming.map((x) => x.id)).toEqual(["c"]);
    expect(g["No date"].map((x) => x.id)).toEqual(["d"]);
  });
});
