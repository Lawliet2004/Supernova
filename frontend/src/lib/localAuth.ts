// Built-in email + password accounts (server provider "local").
//
// Same AuthClient interface as the Firebase client, so useAuthSession, the sign-in screen
// and the account menu work unchanged. The session token is kept in localStorage; a
// `storage` event fires in every other tab of this browser when it changes, so signing in
// or out in one tab updates all of them at once.

import type { AuthClient, AuthUser } from "./auth";

const SESSION_KEY = "jarvis.session";

interface StoredSession {
  token: string;
  expiresAt: number; // unix seconds
  user: AuthUser;
}

interface ServerUser {
  uid: string;
  email: string | null;
  name: string | null;
  email_verified: boolean;
  provider: string;
}

/** An error whose message is ready to show (authErrorMessage uses it as is). */
export class LocalAuthError extends Error {
  constructor(
    public code: string,
    public userMessage: string,
  ) {
    super(userMessage);
  }
}

function toUser(u: ServerUser): AuthUser {
  return {
    uid: u.uid,
    email: u.email,
    displayName: u.name,
    photoURL: null,
    emailVerified: u.email_verified,
    providers: ["password"],
  };
}

function read(): StoredSession | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const s = JSON.parse(raw) as StoredSession;
    if (!s.token || !s.user?.uid || (s.expiresAt && s.expiresAt * 1000 <= Date.now())) return null;
    return s;
  } catch {
    return null;
  }
}

async function post(path: string, body: unknown, token?: string): Promise<Response> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  try {
    return await fetch(path, { method: "POST", headers, body: JSON.stringify(body) });
  } catch {
    throw new LocalAuthError("network", "Can't reach the Jarvis server. Check your connection.");
  }
}

async function failure(res: Response): Promise<LocalAuthError> {
  try {
    const d = (await res.json()).detail ?? {};
    if (d.code === "invalid_request") return new LocalAuthError(d.code, "Check the email and password, then try again.");
    if (d.message) return new LocalAuthError(String(d.code ?? res.status), String(d.message));
  } catch {
    /* not JSON */
  }
  return new LocalAuthError(`http_${res.status}`, "Sign-in failed. Please try again.");
}

export function createLocalAuth(): AuthClient {
  let session = read();
  const listeners = new Set<(u: AuthUser | null) => void>();
  const emit = () => listeners.forEach((l) => l(session?.user ?? null));

  const save = (next: StoredSession | null) => {
    session = next;
    try {
      if (next) localStorage.setItem(SESSION_KEY, JSON.stringify(next));
      else localStorage.removeItem(SESSION_KEY);
    } catch {
      /* storage unavailable: the session lives for this page only */
    }
    emit();
  };

  // Another tab signed in, out, or as someone else.
  window.addEventListener("storage", (e) => {
    if (e.key !== SESSION_KEY && e.key !== null) return;
    const next = read();
    if (next?.token === session?.token) return;
    session = next;
    emit();
  });

  const start = async (res: Response) => {
    if (!res.ok) throw await failure(res);
    const body = (await res.json()) as { token: string; expires_at: number; user: ServerUser };
    save({ token: body.token, expiresAt: body.expires_at, user: toUser(body.user) });
  };

  return {
    passwordReset: false,
    subscribe(listener) {
      listeners.add(listener);
      // Like Firebase: report the current state right after subscribing.
      queueMicrotask(() => listeners.has(listener) && listener(session?.user ?? null));
      return () => listeners.delete(listener);
    },
    async getIdToken() {
      return session?.token ?? null;
    },
    async signInWithGoogle() {
      throw new LocalAuthError("unsupported", "Google sign-in isn't set up on this server.");
    },
    async signInWithEmail(email, password) {
      await start(await post("/api/auth/login", { email: email.trim(), password }));
    },
    async signUpWithEmail(name, email, password) {
      await start(await post("/api/auth/signup", { name: name.trim(), email: email.trim(), password }));
    },
    async resetPassword() {
      throw new LocalAuthError(
        "unsupported",
        "Password reset by email isn't available on this server. Ask your administrator to reset it.",
      );
    },
    async resendVerification() {
      /* built-in accounts don't verify email addresses */
    },
    async refreshUser() {
      if (!session) return null;
      const res = await fetch("/api/me", { headers: { Authorization: `Bearer ${session.token}` } });
      if (!res.ok) return session.user;
      const me = (await res.json()) as ServerUser;
      save({ ...session, user: toUser(me) });
      return session.user;
    },
    async changePassword(current, next) {
      if (!session) throw new LocalAuthError("not_signed_in", "Please sign in again.");
      const res = await post("/api/auth/password", { current_password: current, new_password: next }, session.token);
      if (!res.ok) throw await failure(res);
    },
    async signOut() {
      const token = session?.token;
      save(null);
      // Best effort: end the session on the server too. Plain fetch, so a 401 here (the
      // session was already revoked) doesn't loop back into the app's auth-failure handling.
      if (token) await post("/api/auth/logout", {}, token).catch(() => undefined);
    },
  };
}
