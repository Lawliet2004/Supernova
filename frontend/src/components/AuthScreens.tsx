import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import type { Me } from "../lib/api";
import { authErrorMessage, isSilentAuthError, type AuthClient, type AuthUser } from "../lib/auth";
import { estimateStrength } from "../lib/password";

type Mode = "signin" | "signup" | "reset";
const MIN_PASSWORD = 8;

function AuthCard({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <div className="auth-page">
      <div className="auth-card">
        <a className="brand" href="/" title="Back to the home page">
          <span className="logo" aria-hidden="true" />
          <span>Jarvis</span>
        </a>
        <div>
          <h1 className="auth-title">{title}</h1>
          {subtitle && <p className="muted small">{subtitle}</p>}
        </div>
        {children}
      </div>
    </div>
  );
}

function GoogleMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  );
}

/** Sign in, create an account, or reset a password. */
export function AuthScreen({
  client,
  methods,
  notice,
  allowSignup = true,
  minPassword = MIN_PASSWORD,
}: {
  client: AuthClient;
  methods: ("google" | "password")[];
  notice: string | null;
  /** False when the server only lets administrators create accounts. */
  allowSignup?: boolean;
  minPassword?: number;
}) {
  const [mode, setMode] = useState<Mode>("signin");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState<"google" | "form" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(notice);
  const google = methods.includes("google");
  const passwordAuth = methods.includes("password");
  const strength = mode === "signup" && password ? estimateStrength(password) : null;

  useEffect(() => setInfo(notice), [notice]);

  const switchMode = (m: Mode) => {
    setMode(m);
    setError(null);
    setInfo(null);
  };

  const run = async (kind: "google" | "form", action: () => Promise<void>) => {
    setBusy(kind);
    setError(null);
    try {
      await action();
    } catch (e) {
      if (!isSilentAuthError(e)) setError(authErrorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (mode === "reset") {
      void run("form", async () => {
        await client.resetPassword(email);
        setInfo(`If an account exists for ${email.trim()}, a reset link is on its way. Check your inbox.`);
      });
    } else if (mode === "signup") {
      if (password.length < minPassword) {
        setError(`Use at least ${minPassword} characters for your password.`);
        return;
      }
      void run("form", () => client.signUpWithEmail(name, email, password));
    } else {
      void run("form", () => client.signInWithEmail(email, password));
    }
  };

  const title = mode === "signup" ? "Create your account" : mode === "reset" ? "Reset your password" : "Sign in to Jarvis";
  const subtitle =
    mode === "reset"
      ? "Enter your email and we'll send you a link to choose a new password."
      : "Your conversations, tasks and settings are private to your account.";

  return (
    <AuthCard title={title} subtitle={subtitle}>
      {info && (
        <p className="banner" role="status">
          {info}
        </p>
      )}
      {error && (
        <p className="banner error" role="alert">
          {error}
        </p>
      )}

      {google && mode !== "reset" && (
        <button
          type="button"
          className="btn block google-btn"
          onClick={() => void run("google", () => client.signInWithGoogle())}
          disabled={busy !== null}
        >
          {busy === "google" ? <span className="spinner" aria-hidden="true" /> : <GoogleMark />}
          Continue with Google
        </button>
      )}
      {google && passwordAuth && mode !== "reset" && (
        <div className="auth-divider" role="separator">
          <span>or</span>
        </div>
      )}

      {passwordAuth && (
        <form className="auth-form" onSubmit={submit} noValidate>
          {mode === "signup" && (
            <div className="field">
              <label htmlFor="auth-name">Name</label>
              <input id="auth-name" autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
          )}
          <div className="field">
            <label htmlFor="auth-email">Email</label>
            <input
              id="auth-email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          {mode !== "reset" && (
            <div className="field">
              <div className="field-row">
                <label htmlFor="auth-password">Password</label>
                {mode === "signin" && (
                  <button
                    type="button"
                    className="link-btn small"
                    onClick={() =>
                      client.passwordReset === false
                        ? (setError(null), setInfo("Ask your administrator to reset your password."))
                        : switchMode("reset")
                    }
                  >
                    Forgot password?
                  </button>
                )}
              </div>
              <input
                id="auth-password"
                type="password"
                autoComplete={mode === "signup" ? "new-password" : "current-password"}
                required
                minLength={mode === "signup" ? minPassword : undefined}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              {strength && (
                <p className={`small strength s${strength.score}`} aria-live="polite">
                  Strength: {strength.label}
                </p>
              )}
            </div>
          )}
          <button
            type="submit"
            className="btn primary block"
            disabled={busy !== null || !email.trim() || (mode !== "reset" && !password)}
          >
            {busy === "form" && <span className="spinner" aria-hidden="true" />}
            {mode === "signup" ? "Create account" : mode === "reset" ? "Send reset link" : "Sign in"}
          </button>
        </form>
      )}

      {passwordAuth && (allowSignup || mode !== "signin") && (
        <p className="small muted auth-switch">
          {mode === "signin" ? (
            <>
              New here?{" "}
              <button type="button" className="link-btn" onClick={() => switchMode("signup")}>
                Create an account
              </button>
            </>
          ) : (
            <>
              {mode === "signup" ? "Already have an account? " : "Remembered it? "}
              <button type="button" className="link-btn" onClick={() => switchMode("signin")}>
                Sign in
              </button>
            </>
          )}
        </p>
      )}
    </AuthCard>
  );
}

const VERIFY_POLL_MS = 5_000;

/** Shown to email/password users until they click the verification link. Polls Firebase so
 * the workspace opens by itself once the link is clicked (in any tab or on another device). */
export function VerifyEmailScreen({
  user,
  client,
  onRefresh,
  onSignOut,
}: {
  user: AuthUser;
  client: AuthClient;
  onRefresh: () => Promise<void>;
  onSignOut: () => void;
}) {
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const refreshRef = useRef(onRefresh);
  refreshRef.current = onRefresh;

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void refreshRef.current().catch(() => undefined);
    }, VERIFY_POLL_MS);
    return () => window.clearInterval(timer);
  }, []);

  const resend = async () => {
    setBusy(true);
    try {
      await client.resendVerification();
      setMessage("Sent. Check your inbox (and the spam folder).");
    } catch (e) {
      setMessage(authErrorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthCard
      title="Confirm your email"
      subtitle={`We sent a confirmation link to ${user.email ?? "your email address"}. Open it to finish setting up your account. This page continues automatically.`}
    >
      {message && (
        <p className="banner" role="status">
          {message}
        </p>
      )}
      <div className="auth-actions">
        <button className="btn primary" onClick={() => void onRefresh()}>
          I've confirmed it
        </button>
        <button className="btn" onClick={() => void resend()} disabled={busy}>
          Resend email
        </button>
      </div>
      <button className="link-btn small" onClick={onSignOut}>
        Use a different account
      </button>
    </AuthCard>
  );
}

export function BlockedScreen({ message, email, onSignOut }: { message: string; email: string | null; onSignOut: () => void }) {
  return (
    <AuthCard title="No access to this workspace" subtitle={email ? `Signed in as ${email}` : undefined}>
      <p className="banner warn" role="alert">
        {message}
      </p>
      <button className="btn primary" onClick={onSignOut}>
        Sign in with another account
      </button>
    </AuthCard>
  );
}

function initials(user: AuthUser): string {
  const source = user.displayName || user.email || "?";
  return source
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]!.toUpperCase())
    .join("");
}

/** Sidebar account panel: who is signed in, today's AI allowance, sign out. */
export function AccountMenu({
  user,
  me,
  canRevoke,
  onSignOut,
  onSignOutEverywhere,
  onChangePassword,
  minPassword = MIN_PASSWORD,
}: {
  user: AuthUser;
  me: Me | null;
  canRevoke: boolean;
  onSignOut: () => void;
  onSignOutEverywhere: () => Promise<void>;
  /** Built-in accounts only. */
  onChangePassword?: (current: string, next: string) => Promise<void>;
  minPassword?: number;
}) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [changing, setChanging] = useState(false);
  const usage = me?.usage_today;
  const pct = usage && usage.token_budget ? Math.min(100, Math.round((usage.tokens / usage.token_budget) * 100)) : null;

  return (
    <div className="account">
      <button
        className="account-trigger"
        aria-expanded={open}
        aria-controls="account-panel"
        onClick={() => setOpen((o) => !o)}
      >
        {user.photoURL ? (
          <img className="avatar" src={user.photoURL} alt="" referrerPolicy="no-referrer" />
        ) : (
          <span className="avatar" aria-hidden="true">
            {initials(user)}
          </span>
        )}
        <span className="account-name">
          <strong>{user.displayName || user.email}</strong>
          {user.displayName && <span className="small muted">{user.email}</span>}
        </span>
      </button>
      {open && (
        <div id="account-panel" className="account-panel">
          {pct !== null && usage && (
            <div className="small">
              <div className="muted">Today's AI allowance: {pct}% used</div>
              <div className="usage-meter" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label="AI allowance used today">
                <span style={{ width: `${pct}%` }} />
              </div>
            </div>
          )}
          {error && (
            <p className="small field-error" role="alert">
              {error}
            </p>
          )}
          {onChangePassword && changing && (
            <ChangePasswordForm
              minPassword={minPassword}
              onSubmit={onChangePassword}
              onDone={() => setChanging(false)}
            />
          )}
          {onChangePassword && !changing && (
            <button className="link-btn small" onClick={() => setChanging(true)}>
              Change password
            </button>
          )}
          <button className="btn block" onClick={onSignOut}>
            Sign out
          </button>
          {canRevoke && (
            <button
              className="link-btn small"
              onClick={() => {
                if (!window.confirm("Sign out of Jarvis on every device and browser, including this one?")) return;
                onSignOutEverywhere().catch(() => setError("Couldn't sign out other devices. Try again."));
              }}
            >
              Sign out everywhere
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** Current + new password. On success every other session of the account is signed out. */
function ChangePasswordForm({
  minPassword,
  onSubmit,
  onDone,
}: {
  minPassword: number;
  onSubmit: (current: string, next: string) => Promise<void>;
  onDone: () => void;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (next.length < minPassword) {
      setError(`Use at least ${minPassword} characters for your new password.`);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onSubmit(current, next);
      setSaved(true);
      setCurrent("");
      setNext("");
    } catch (err) {
      setError(authErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  if (saved) {
    return (
      <div className="small">
        <p role="status">Password changed. Your other devices were signed out.</p>
        <button className="link-btn small" onClick={onDone}>
          Close
        </button>
      </div>
    );
  }
  return (
    <form className="auth-form small" onSubmit={(e) => void submit(e)}>
      <div className="field">
        <label htmlFor="pw-current">Current password</label>
        <input
          id="pw-current"
          type="password"
          autoComplete="current-password"
          value={current}
          onChange={(e) => setCurrent(e.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="pw-new">New password</label>
        <input
          id="pw-new"
          type="password"
          autoComplete="new-password"
          minLength={minPassword}
          value={next}
          onChange={(e) => setNext(e.target.value)}
        />
      </div>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      <div className="auth-actions">
        <button type="submit" className="btn primary" disabled={busy || !current || !next}>
          {busy && <span className="spinner" aria-hidden="true" />}
          Save
        </button>
        <button type="button" className="btn" onClick={onDone}>
          Cancel
        </button>
      </div>
    </form>
  );
}
