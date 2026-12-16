import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { AuthClient, AuthUser } from "./lib/auth";
import { api, onAuthFailure, setTokenSource } from "./lib/api";

// ------------------------------------------------------------------ fake Firebase
let listeners: ((u: AuthUser | null) => void)[] = [];
const fakeClient = {
  subscribe: vi.fn((l: (u: AuthUser | null) => void) => {
    listeners.push(l);
    return () => (listeners = listeners.filter((x) => x !== l));
  }),
  getIdToken: vi.fn(async (force: boolean) => (force ? "fresh-token" : "old-token")),
  signInWithGoogle: vi.fn(async () => {}),
  signInWithEmail: vi.fn(async () => {}),
  signUpWithEmail: vi.fn(async () => {}),
  resetPassword: vi.fn(async () => {}),
  resendVerification: vi.fn(async () => {}),
  refreshUser: vi.fn(async () => null),
  signOut: vi.fn(async () => emit(null)),
} satisfies AuthClient;

function emit(u: AuthUser | null) {
  act(() => listeners.forEach((l) => l(u)));
}

vi.mock("./lib/auth", async (orig) => ({
  ...(await orig<typeof import("./lib/auth")>()),
  loadFirebaseAuth: vi.fn(async () => fakeClient),
}));

const { default: App } = await import("./App");

const ALICE: AuthUser = {
  uid: "alice",
  email: "alice@acme.com",
  displayName: "Alice Doe",
  photoURL: null,
  emailVerified: true,
  providers: ["google.com"],
};

const CONFIG = {
  auth_required: true,
  ai_configured: true,
  model: "gpt-x",
  agent_engine: "langgraph",
  max_message_chars: 4000,
  tools: [],
  auth: {
    provider: "firebase",
    firebase: { apiKey: "k", authDomain: "p.firebaseapp.com", projectId: "p" },
    methods: ["google", "password"],
    require_verified_email: true,
    can_revoke_sessions: true,
    session_check_s: 30,
  },
};

const ME = { ...ALICE, uid: "alice", name: "Alice Doe", provider: "google.com", picture: null, email_verified: true, usage_today: { tokens: 50_000, token_budget: 200_000 } };

type Route = { status?: number; body: unknown };
let routes: Record<string, Route>;
let calls: { url: string; auth: string | null }[];

function json(r: Route) {
  return new Response(JSON.stringify(r.body), { status: r.status ?? 200, headers: { "Content-Type": "application/json" } });
}

beforeEach(() => {
  listeners = [];
  calls = [];
  routes = { "/api/config": { body: CONFIG }, "/api/me": { body: ME }, "/api/conversations": { body: [] } };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const auth = (init.headers as Record<string, string> | undefined)?.Authorization ?? null;
      calls.push({ url, auth });
      const r = routes[url];
      return r ? json(r) : new Response("{}", { status: 404 });
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  setTokenSource(null);
});

describe("Firebase sign-in", () => {
  it("shows the sign-in screen and starts Google sign-in", async () => {
    render(<App />);
    await waitFor(() => expect(listeners.length).toBe(1));
    emit(null);
    expect(await screen.findByRole("heading", { name: "Sign in to Jarvis" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Continue with Google" }));
    expect(fakeClient.signInWithGoogle).toHaveBeenCalledOnce();
  });

  it("opens the workspace for a signed-in user and sends the ID token", async () => {
    render(<App />);
    await waitFor(() => expect(listeners.length).toBe(1));
    emit(ALICE);
    expect(await screen.findByText("Alice Doe")).toBeInTheDocument();
    expect(await screen.findByText("How can I help today?")).toBeInTheDocument();
    const me = calls.find((c) => c.url === "/api/me");
    expect(me?.auth).toBe("Bearer old-token");
    fireEvent.click(screen.getByRole("button", { name: /Alice Doe/ }));
    expect(screen.getByText(/25% used/)).toBeInTheDocument();
  });

  it("keeps password users on the verify screen until the email is confirmed", async () => {
    render(<App />);
    await waitFor(() => expect(listeners.length).toBe(1));
    emit({ ...ALICE, emailVerified: false, providers: ["password"] });
    expect(await screen.findByRole("heading", { name: "Confirm your email" })).toBeInTheDocument();
    expect(calls.some((c) => c.url === "/api/me")).toBe(false);
    emit(ALICE); // clicked the link: onIdTokenChanged fires with the verified user
    expect(await screen.findByText("How can I help today?")).toBeInTheDocument();
  });

  it("signs out at once when the server revokes the session", async () => {
    routes["/api/me"] = { status: 401, body: { detail: { code: "token_revoked", message: "You were signed out. Please sign in again." } } };
    render(<App />);
    await waitFor(() => expect(listeners.length).toBe(1));
    emit(ALICE);
    expect(await screen.findByRole("heading", { name: "Sign in to Jarvis" })).toBeInTheDocument();
    expect(screen.getByText("You were signed out. Please sign in again.")).toBeInTheDocument();
    expect(fakeClient.signOut).toHaveBeenCalled();
    // a revoked session is final: no retry with a refreshed token
    expect(calls.filter((c) => c.url === "/api/me")).toHaveLength(1);
  });

  it("shows the no-access screen for accounts outside the allowlist", async () => {
    routes["/api/me"] = { status: 403, body: { detail: { code: "account_not_allowed", message: "Ask the administrator for access." } } };
    render(<App />);
    await waitFor(() => expect(listeners.length).toBe(1));
    emit({ ...ALICE, email: "bob@gmail.com" });
    expect(await screen.findByRole("heading", { name: "No access to this workspace" })).toBeInTheDocument();
    expect(screen.getByText("Ask the administrator for access.")).toBeInTheDocument();
  });
});

describe("token refresh", () => {
  it("retries a 401 once with a freshly minted token", async () => {
    let n = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: RequestInit) => {
        n++;
        const auth = (init.headers as Record<string, string>).Authorization;
        return auth === "Bearer fresh-token"
          ? new Response('{"ok":true}', { status: 200 })
          : new Response('{"detail":{"code":"token_expired","message":"expired"}}', { status: 401 });
      }),
    );
    setTokenSource(fakeClient.getIdToken);
    const failures: string[] = [];
    const off = onAuthFailure((e) => failures.push(e.code));
    await expect(api("/api/me")).resolves.toEqual({ ok: true });
    expect(n).toBe(2);
    expect(failures).toEqual([]);
    off();
  });
});
