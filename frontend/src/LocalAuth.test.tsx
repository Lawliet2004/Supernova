import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createLocalAuth } from "./lib/localAuth";
import { authErrorMessage } from "./lib/auth";

const { default: App } = await import("./App");

const CONFIG = {
  auth_required: true,
  ai_configured: true,
  model: "gpt-x",
  agent_engine: "langgraph",
  max_message_chars: 4000,
  tools: [],
  auth: {
    provider: "local",
    methods: ["password"],
    require_verified_email: false,
    can_revoke_sessions: true,
    signup_enabled: true,
    password_min_length: 8,
    session_check_s: 0,
  },
};
const USER = { uid: "u1", email: "alice@acme.com", name: "Alice", email_verified: false, provider: "password" };
const ME = { ...USER, picture: null, usage_today: { tokens: 0, token_budget: 200_000 } };

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>;
let routes: Record<string, Handler>;
let calls: { path: string; init?: RequestInit }[];

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

beforeEach(() => {
  localStorage.clear();
  calls = [];
  routes = {
    "GET /api/config": () => json(CONFIG),
    "GET /api/me": () => json(ME),
    "GET /api/conversations": () => json([]),
    "POST /api/auth/login": () => json({ token: "jls_abc", expires_at: Date.now() / 1000 + 3600, user: USER }),
    "POST /api/auth/signup": () => json({ token: "jls_new", expires_at: Date.now() / 1000 + 3600, user: USER }, 201),
    "POST /api/auth/logout": () => new Response(null, { status: 204 }),
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init?: RequestInit) => {
      calls.push({ path, init });
      const h = routes[`${init?.method ?? "GET"} ${path.split("?")[0]}`];
      return h ? h(init) : json({ detail: { code: "not_found", message: "nope" } }, 404);
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const authHeader = (i?: RequestInit) => (i?.headers as Record<string, string> | undefined)?.Authorization;

describe("built-in accounts", () => {
  it("shows the sign-in screen and opens the workspace after signing in", async () => {
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Sign in to Jarvis" })).toBeTruthy();
    expect(screen.queryByText(/Continue with Google/)).toBeNull();

    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "alice@acme.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Alice")).toBeTruthy(); // account menu in the sidebar
    const login = calls.find((c) => c.path === "/api/auth/login");
    expect(JSON.parse(String(login?.init?.body))).toEqual({ email: "alice@acme.com", password: "correct horse" });
    await waitFor(() => expect(authHeader(calls.find((c) => c.path === "/api/conversations")?.init)).toBe("Bearer jls_abc"));
  });

  it("shows the server's message when sign-in fails", async () => {
    routes["POST /api/auth/login"] = () =>
      json({ detail: { code: "invalid_credentials", message: "That email and password don't match." } }, 401);
    render(<App />);
    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "a@b.co" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toContain("don't match");
  });

  it("hides account creation when sign-up is off, and explains password reset", async () => {
    routes["GET /api/config"] = () => json({ ...CONFIG, auth: { ...CONFIG.auth, signup_enabled: false } });
    render(<App />);
    await screen.findByRole("heading", { name: "Sign in to Jarvis" });
    expect(screen.queryByText("Create an account")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Forgot password?" }));
    expect((await screen.findByRole("status")).textContent).toContain("administrator");
  });

  it("signs out when the server revokes the session", async () => {
    localStorage.setItem(
      "jarvis.session",
      JSON.stringify({ token: "jls_old", expiresAt: Date.now() / 1000 + 3600, user: { uid: "u1", email: "alice@acme.com", displayName: "Alice", photoURL: null, emailVerified: false, providers: ["password"] } }),
    );
    routes["GET /api/me"] = () => json({ detail: { code: "token_revoked", message: "You were signed out. Please sign in again." } }, 401);
    render(<App />);
    expect(await screen.findByText("You were signed out. Please sign in again.")).toBeTruthy();
    expect(localStorage.getItem("jarvis.session")).toBeNull();
  });
});

describe("createLocalAuth", () => {
  it("syncs sign-in and sign-out from other tabs", async () => {
    const client = createLocalAuth();
    const seen: (string | null)[] = [];
    client.subscribe((u) => seen.push(u?.uid ?? null));
    await Promise.resolve();
    expect(seen).toEqual([null]);

    const stored = { token: "jls_x", expiresAt: Date.now() / 1000 + 60, user: { uid: "u9", email: null, displayName: null, photoURL: null, emailVerified: false, providers: ["password"] } };
    localStorage.setItem("jarvis.session", JSON.stringify(stored));
    window.dispatchEvent(new StorageEvent("storage", { key: "jarvis.session" }));
    expect(seen).toEqual([null, "u9"]);
    expect(await client.getIdToken(false)).toBe("jls_x");

    localStorage.removeItem("jarvis.session");
    window.dispatchEvent(new StorageEvent("storage", { key: "jarvis.session" }));
    expect(seen).toEqual([null, "u9", null]);
  });

  it("ignores an expired stored session and maps errors to messages", async () => {
    localStorage.setItem("jarvis.session", JSON.stringify({ token: "jls_x", expiresAt: 1, user: { uid: "u" } }));
    const client = createLocalAuth();
    expect(await client.getIdToken(false)).toBeNull();
    const err = await client.resetPassword("a@b.co").catch((e: unknown) => e);
    expect(authErrorMessage(err)).toContain("administrator");
  });

  it("signs up and changes the password with the session token", async () => {
    routes["POST /api/auth/password"] = () => new Response(null, { status: 204 });
    const client = createLocalAuth();
    await client.signUpWithEmail(" Bob ", "bob@acme.com", "long enough pw");
    expect(JSON.parse(String(calls.at(-1)?.init?.body))).toEqual({ name: "Bob", email: "bob@acme.com", password: "long enough pw" });
    await client.changePassword?.("long enough pw", "an even longer one");
    expect(authHeader(calls.at(-1)?.init)).toBe("Bearer jls_new");
    await client.signOut();
    expect(calls.at(-1)?.path).toBe("/api/auth/logout");
    expect(await client.getIdToken(false)).toBeNull();
  });
});
