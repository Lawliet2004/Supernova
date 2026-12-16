import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import {
  AccountMenu,
  AuthScreen,
  BlockedScreen,
  VerifyEmailScreen,
} from "./components/AuthScreens";
import { ChatView } from "./components/ChatView";
import { useAuthSession } from "./lib/useAuthSession";

// Charts are heavy; load them only when the Finance tab is opened.
const FinanceView = lazy(() =>
  import("./components/FinanceView").then((m) => ({ default: m.FinanceView })),
);
const SecurityView = lazy(() =>
  import("./components/SecurityView").then((m) => ({
    default: m.SecurityView,
  })),
);
const GrowthView = lazy(() =>
  import("./components/GrowthView").then((m) => ({ default: m.GrowthView })),
);
const TasksView = lazy(() =>
  import("./components/TasksView").then((m) => ({ default: m.TasksView })),
);
const InsightsView = lazy(() =>
  import("./components/InsightsView").then((m) => ({
    default: m.InsightsView,
  })),
);
const AutomationView = lazy(() =>
  import("./components/AutomationView").then((m) => ({
    default: m.AutomationView,
  })),
);
const SalesView = lazy(() =>
  import("./components/SalesView").then((m) => ({ default: m.SalesView })),
);
const ResearchView = lazy(() =>
  import("./components/ResearchView").then((m) => ({
    default: m.ResearchView,
  })),
);
const FinanceOpsView = lazy(() =>
  import("./components/FinanceOpsView").then((m) => ({
    default: m.FinanceOpsView,
  })),
);
const PeopleSupplyView = lazy(() =>
  import("./components/PeopleSupplyView").then((m) => ({
    default: m.PeopleSupplyView,
  })),
);
const GovernanceView = lazy(() =>
  import("./components/GovernanceView").then((m) => ({
    default: m.GovernanceView,
  })),
);
const PhoneView = lazy(() =>
  import("./components/PhoneView").then((m) => ({ default: m.PhoneView })),
);
const StrategyView = lazy(() =>
  import("./components/StrategyView").then((m) => ({
    default: m.StrategyView,
  })),
);
import {
  ApiError,
  api,
  getToken,
  setToken,
  type ClientConfig,
  type ConversationSummary,
} from "./lib/api";

type View =
  | "assistant"
  | "tasks"
  | "finance"
  | "growth"
  | "financeops"
  | "sales"
  | "strategy"
  | "people"
  | "governance"
  | "research"
  | "insights"
  | "automation"
  | "security"
  | "phone";
const VIEWS: { id: View; label: string }[] = [
  { id: "assistant", label: "Assistant" },
  { id: "tasks", label: "Tasks" },
  { id: "finance", label: "Finance" },
  { id: "growth", label: "Growth" },
  { id: "financeops", label: "Finance ops" },
  { id: "sales", label: "Sales & customers" },
  { id: "strategy", label: "Strategy & ops" },
  { id: "people", label: "People & supply chain" },
  { id: "governance", label: "Product & governance" },
  { id: "research", label: "Research" },
  { id: "insights", label: "Forecasts & AI" },
  { id: "automation", label: "Automation" },
  { id: "security", label: "Security lab" },
  { id: "phone", label: "Phone line" },
];
type Theme = "system" | "light" | "dark";

function readPref<T extends string>(key: string, fallback: T): T {
  try {
    return (localStorage.getItem(key) as T) || fallback;
  } catch {
    return fallback;
  }
}

function writePref(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* ignore */
  }
}

export default function App() {
  const [config, setConfig] = useState<ClientConfig | null>(null);
  const [configError, setConfigError] = useState(false);
  const [view, setView] = useState<View>(() => {
    const saved = readPref<View>("jarvis.view", "assistant");
    return VIEWS.some((v) => v.id === saved) ? saved : "assistant";
  });
  const [theme, setTheme] = useState<Theme>(() =>
    readPref<Theme>("jarvis.theme", "system"),
  );
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [needToken, setNeedToken] = useState(false);
  const [navOpen, setNavOpen] = useState(false);
  const authProvider =
    config?.auth?.provider ?? (config?.auth_required ? "token" : "none");
  const session = useAuthSession(config?.auth);
  const uid = session.user?.uid ?? null;
  // In Firebase mode the workspace opens only for a signed-in, allowed account.
  const workspaceReady =
    !!config && (session.status === "disabled" || session.status === "ready");

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", theme);
    writePref("jarvis.theme", theme);
  }, [theme]);

  useEffect(() => writePref("jarvis.view", view), [view]);

  const loadConfig = useCallback(() => {
    setConfigError(false);
    api<ClientConfig>("/api/config")
      .then((c) => {
        setConfig(c);
        const provider =
          c.auth?.provider ?? (c.auth_required ? "token" : "none");
        if (provider === "token" && !getToken()) setNeedToken(true);
      })
      .catch(() => setConfigError(true));
  }, []);

  useEffect(loadConfig, [loadConfig]);

  const refreshConversations = useCallback(() => {
    api<ConversationSummary[]>("/api/conversations")
      .then(setConversations)
      .catch((e: unknown) => {
        if (e instanceof ApiError && e.status === 401) setNeedToken(true);
      });
  }, []);

  // A different account (or none) means none of the previous account's data may linger.
  useEffect(() => {
    setConversations([]);
    setConversationId(null);
  }, [uid]);

  useEffect(() => {
    if (workspaceReady && !needToken) refreshConversations();
  }, [workspaceReady, needToken, refreshConversations, uid]);

  // Token mode: ask for the shared token. Firebase mode: useAuthSession signs out instead.
  const onAuthError = useCallback(() => {
    if (authProvider === "token") setNeedToken(true);
  }, [authProvider]);

  const deleteConversation = async (id: string) => {
    if (!window.confirm("Delete this conversation permanently?")) return;
    try {
      await api(`/api/conversations/${id}`, { method: "DELETE" });
    } catch {
      /* already gone */
    }
    if (id === conversationId) setConversationId(null);
    refreshConversations();
  };

  if (configError) {
    return (
      <div className="fullscreen-state">
        <h1>Can't reach the Jarvis server</h1>
        <p className="muted">
          Make sure the backend is running on port 8000, then try again.
        </p>
        <button className="btn primary" onClick={loadConfig}>
          Retry
        </button>
      </div>
    );
  }
  if (session.status === "error") {
    return (
      <div className="fullscreen-state">
        <h1>Sign-in couldn't load</h1>
        <p className="muted">
          Check your connection (and any ad or script blocker), then reload the
          page.
        </p>
        <button
          className="btn primary"
          onClick={() => window.location.reload()}
        >
          Reload
        </button>
      </div>
    );
  }
  if (session.status === "signedOut" && session.client) {
    return (
      <AuthScreen
        client={session.client}
        methods={config?.auth?.methods ?? ["google", "password"]}
        notice={session.notice}
        allowSignup={config?.auth?.signup_enabled ?? true}
        minPassword={config?.auth?.password_min_length}
      />
    );
  }
  if (session.status === "verify" && session.client && session.user) {
    return (
      <VerifyEmailScreen
        user={session.user}
        client={session.client}
        onRefresh={session.refresh}
        onSignOut={() => void session.signOut()}
      />
    );
  }
  if (session.status === "blocked") {
    return (
      <BlockedScreen
        message={
          session.blockedMessage ?? "This account can't use this workspace."
        }
        email={session.user?.email ?? null}
        onSignOut={() => void session.signOut()}
      />
    );
  }
  if (!config || !workspaceReady) {
    return (
      <div className="fullscreen-state" aria-busy="true">
        <span className="spinner large" aria-label="Loading" />
      </div>
    );
  }

  return (
    // Keyed by account: switching users remounts every view, dropping cached state.
    <div key={uid ?? "local"} className={`shell ${navOpen ? "nav-open" : ""}`}>
      <aside className="sidebar" aria-label="Navigation">
        <a className="brand" href="/" title="Back to the home page">
          <span className="logo" aria-hidden="true" />
          <span>Jarvis</span>
        </a>
        <nav className="nav">
          {VIEWS.map((v) => (
            <button
              key={v.id}
              className={view === v.id ? "active" : ""}
              aria-current={view === v.id ? "page" : undefined}
              onClick={() => {
                setView(v.id);
                setNavOpen(false);
              }}
            >
              {v.label}
            </button>
          ))}
        </nav>

        {view === "assistant" && (
          <div className="history">
            <button
              className="btn block"
              onClick={() => {
                setConversationId(null);
                setNavOpen(false);
              }}
            >
              + New conversation
            </button>
            <h2 className="history-title">Recent</h2>
            {conversations.length === 0 ? (
              <p className="muted small">No conversations yet.</p>
            ) : (
              <ul>
                {conversations.map((c) => (
                  <li
                    key={c.id}
                    className={c.id === conversationId ? "active" : ""}
                  >
                    <button
                      className="history-item"
                      onClick={() => {
                        setConversationId(c.id);
                        setNavOpen(false);
                      }}
                      title={c.title}
                    >
                      {c.title}
                    </button>
                    <button
                      className="icon-btn ghost"
                      aria-label={`Delete conversation: ${c.title}`}
                      onClick={() => void deleteConversation(c.id)}
                    >
                      ×
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        <div className="sidebar-foot">
          <label className="small muted" htmlFor="theme">
            Theme
          </label>
          <select
            id="theme"
            value={theme}
            onChange={(e) => setTheme(e.target.value as Theme)}
          >
            <option value="system">System</option>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
          {authProvider === "token" && (
            <button
              className="link-btn small"
              onClick={() => setNeedToken(true)}
            >
              Access token
            </button>
          )}
          {session.status === "ready" && session.user && (
            <AccountMenu
              user={session.user}
              me={session.me}
              canRevoke={!!config.auth?.can_revoke_sessions}
              onSignOut={() => void session.signOut()}
              onSignOutEverywhere={session.signOutEverywhere}
              onChangePassword={session.client?.changePassword}
              minPassword={config.auth?.password_min_length}
            />
          )}
          <span className="small muted">
            {config.model} ·{" "}
            {config.agent_engine === "langgraph" ? "LangGraph" : "native"} agent
          </span>
        </div>
      </aside>

      <main className="main">
        <button
          className="icon-btn nav-toggle"
          aria-label="Open navigation"
          aria-expanded={navOpen}
          onClick={() => setNavOpen((o) => !o)}
        >
          ☰
        </button>
        {view === "assistant" ? (
          <ChatView
            conversationId={conversationId}
            onConversationChange={setConversationId}
            onActivity={refreshConversations}
            onAuthError={onAuthError}
            maxChars={config.max_message_chars}
            aiConfigured={config.ai_configured}
          />
        ) : (
          <Suspense
            fallback={
              <div className="fullscreen-state">
                <span className="spinner large" aria-label="Loading" />
              </div>
            }
          >
            {view === "finance" ? (
              <FinanceView />
            ) : view === "growth" ? (
              <GrowthView />
            ) : view === "financeops" ? (
              <FinanceOpsView />
            ) : view === "people" ? (
              <PeopleSupplyView />
            ) : view === "governance" ? (
              <GovernanceView />
            ) : view === "sales" ? (
              <SalesView />
            ) : view === "strategy" ? (
              <StrategyView />
            ) : view === "research" ? (
              <ResearchView />
            ) : view === "insights" ? (
              <InsightsView />
            ) : view === "automation" ? (
              <AutomationView />
            ) : view === "phone" ? (
              <PhoneView onAuthError={onAuthError} />
            ) : view === "tasks" ? (
              <TasksView onAuthError={onAuthError} />
            ) : (
              <SecurityView />
            )}
          </Suspense>
        )}
      </main>

      {needToken && (
        <TokenDialog
          onSave={(t) => {
            setToken(t);
            setNeedToken(false);
            refreshConversations();
          }}
          onCancel={() => setNeedToken(false)}
        />
      )}
    </div>
  );
}

function TokenDialog({
  onSave,
  onCancel,
}: {
  onSave: (t: string) => void;
  onCancel: () => void;
}) {
  const [value, setValue] = useState(getToken());
  return (
    <div className="dialog-backdrop" role="presentation">
      <div
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="token-title"
      >
        <h2 id="token-title">Access token required</h2>
        <p className="muted small">
          This Jarvis server is protected. Paste the access token from the
          server's <code>JARVIS_ACCESS_TOKEN</code> setting. It is stored only
          in this browser.
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            onSave(value.trim());
          }}
        >
          <label className="sr-only" htmlFor="token-input">
            Access token
          </label>
          <input
            id="token-input"
            type="password"
            autoComplete="off"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            autoFocus
          />
          <div className="dialog-actions">
            <button type="button" className="btn" onClick={onCancel}>
              Cancel
            </button>
            <button
              type="submit"
              className="btn primary"
              disabled={!value.trim()}
            >
              Save
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
