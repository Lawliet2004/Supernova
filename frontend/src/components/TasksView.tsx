import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, api } from "../lib/api";

export interface TaskItem {
  id: string;
  title: string;
  notes: string;
  due_date: string | null;
  priority: "low" | "medium" | "high";
  status: "open" | "done";
  source: "user" | "assistant";
  overdue: boolean;
}

type Group = "Overdue" | "Today" | "Upcoming" | "No date";

/** Bucket open tasks for display. Exported for tests. */
// en-CA formats as YYYY-MM-DD in the *local* time zone (toISOString would use UTC).
export function groupTasks(tasks: TaskItem[], today = new Date().toLocaleDateString("en-CA")) {
  const groups: Record<Group, TaskItem[]> = { Overdue: [], Today: [], Upcoming: [], "No date": [] };
  for (const t of tasks) {
    if (!t.due_date) groups["No date"].push(t);
    else if (t.due_date < today) groups.Overdue.push(t);
    else if (t.due_date === today) groups.Today.push(t);
    else groups.Upcoming.push(t);
  }
  return groups;
}

export function TasksView({ onAuthError }: { onAuthError: () => void }) {
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [done, setDone] = useState<TaskItem[]>([]);
  const [title, setTitle] = useState("");
  const [due, setDue] = useState("");
  const [priority, setPriority] = useState<TaskItem["priority"]>("medium");
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(() => {
    Promise.all([api<TaskItem[]>("/api/tasks?status=open"), api<TaskItem[]>("/api/tasks?status=done&limit=20")])
      .then(([open, finished]) => {
        setTasks(open);
        setDone(finished);
        setLoaded(true);
      })
      .catch((e: unknown) => {
        if (e instanceof ApiError && e.status === 401) onAuthError();
        else setError("Could not load tasks.");
      });
  }, [onAuthError]);

  useEffect(load, [load]);

  const add = async () => {
    setError(null);
    try {
      await api("/api/tasks", {
        method: "POST",
        body: JSON.stringify({ title, priority, ...(due ? { due_date: due } : {}) }),
      });
      setTitle("");
      setDue("");
      load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not add the task.");
    }
  };
  const patch = async (id: string, body: object) => {
    await api(`/api/tasks/${id}`, { method: "PATCH", body: JSON.stringify(body) }).catch(() => undefined);
    load();
  };
  const remove = async (id: string) => {
    await api(`/api/tasks/${id}`, { method: "DELETE" }).catch(() => undefined);
    load();
  };

  const groups = useMemo(() => groupTasks(tasks), [tasks]);

  return (
    <section className="finance tasks" aria-label="Tasks">
      <header className="page-head">
        <h1>Tasks</h1>
        <p className="muted">
          Your to-do list. Ask Jarvis to "remind me to…" in any language and it lands here, marked as added by the
          assistant.
        </p>
      </header>
      <div className="card-grid">
        <section className="card">
          <form
            className="task-add"
            onSubmit={(e) => {
              e.preventDefault();
              if (title.trim()) void add();
            }}
          >
            <label className="sr-only" htmlFor="task-title">
              New task
            </label>
            <input id="task-title" placeholder="Add a task…" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
            <label className="sr-only" htmlFor="task-due">
              Due date
            </label>
            <input id="task-due" type="date" value={due} onChange={(e) => setDue(e.target.value)} />
            <label className="sr-only" htmlFor="task-priority">
              Priority
            </label>
            <select id="task-priority" value={priority} onChange={(e) => setPriority(e.target.value as TaskItem["priority"])}>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>
            <button className="btn primary" disabled={!title.trim()}>
              Add
            </button>
          </form>
          {error && (
            <p className="field-error" role="alert">
              {error}
            </p>
          )}
          {loaded && tasks.length === 0 && (
            <div className="empty-tasks">
              <div className="empty-check" aria-hidden="true" />
              <p>All clear. Try asking Jarvis: "Remind me to send the Q4 report next Friday."</p>
            </div>
          )}
          {(Object.keys(groups) as Group[]).map((g) =>
            groups[g].length ? (
              <div className="task-group" key={g}>
                <h2 className={`task-group-title ${g === "Overdue" ? "overdue" : ""}`}>
                  {g} <span className="muted">({groups[g].length})</span>
                </h2>
                <ul className="task-list">
                  {groups[g].map((t) => (
                    <li key={t.id} className={`task p-${t.priority}`}>
                      <input type="checkbox" aria-label={`Mark "${t.title}" done`} onChange={() => void patch(t.id, { status: "done" })} />
                      <div className="task-main">
                        <span className="task-title">{t.title}</span>
                        <span className="task-meta small muted">
                          {t.due_date && <span>{t.due_date}</span>}
                          <span className={`prio ${t.priority}`}>{t.priority}</span>
                          {t.source === "assistant" && <span className="by-ai">added by Jarvis</span>}
                        </span>
                        {t.notes && <span className="small muted">{t.notes}</span>}
                      </div>
                      <button className="icon-btn ghost" aria-label={`Delete "${t.title}"`} onClick={() => void remove(t.id)}>
                        ×
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null,
          )}
        </section>
        {done.length > 0 && (
          <section className="card">
            <h2>Recently completed</h2>
            <ul className="task-list done">
              {done.map((t) => (
                <li key={t.id} className="task">
                  <input type="checkbox" checked aria-label={`Reopen "${t.title}"`} onChange={() => void patch(t.id, { status: "open" })} />
                  <span className="task-title">{t.title}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </section>
  );
}
