import { useCallback, useEffect, useRef, useState } from "react";
import { api, onAuthFailure, setTokenSource, type AuthConfig, type Me } from "./api";
import { loadFirebaseAuth, type AuthClient, type AuthUser } from "./auth";
import { createLocalAuth } from "./localAuth";

export type SessionStatus =
  | "disabled" // the server has no per-user sign-in
  | "loading"
  | "error" // the Firebase SDK failed to load
  | "signedOut"
  | "verify" // signed in with email/password, address not confirmed yet
  | "blocked" // signed in, but the server refuses this account
  | "ready";

export interface Session {
  status: SessionStatus;
  client: AuthClient | null;
  user: AuthUser | null;
  me: Me | null;
  /** Why the user was signed out (revoked elsewhere, disabled...), shown on the sign-in screen. */
  notice: string | null;
  blockedMessage: string | null;
  signOut(): Promise<void>;
  signOutEverywhere(): Promise<void>;
  refresh(): Promise<void>;
}

const HEARTBEAT_MS = 60_000;
// Built-in accounts: a session check is one indexed lookup, so idle tabs check more often.
const LOCAL_HEARTBEAT_MS = 15_000;

/**
 * Live session for the workspace (Firebase or built-in email + password accounts).
 * - onIdTokenChanged keeps `user` current: sign-in, sign-out in another tab, token refresh.
 * - Every API call carries the current ID token; a 401 from the server (account disabled,
 *   deleted, or sessions revoked from another device) signs this browser out immediately.
 * - A heartbeat (every minute while the tab is visible, and whenever it regains focus) asks
 *   the server, so an idle tab also notices a revoked session.
 */
export function useAuthSession(auth: AuthConfig | undefined): Session {
  const fbConfig = auth?.provider === "firebase" ? auth.firebase : undefined;
  const local = auth?.provider === "local";
  const enabled = !!fbConfig || local;
  const heartbeatMs = local ? LOCAL_HEARTBEAT_MS : HEARTBEAT_MS;
  const requireVerified = auth?.require_verified_email ?? true;
  const [client, setClient] = useState<AuthClient | null>(null);
  const [user, setUser] = useState<AuthUser | null | undefined>(undefined);
  const [me, setMe] = useState<Me | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [blocked, setBlocked] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [checked, setChecked] = useState(false); // first /api/me answered (or failed)
  const uidRef = useRef<string | null>(null);

  // 1. load the SDK and subscribe to auth state
  useEffect(() => {
    if (!fbConfig && !local) return;
    let cancelled = false;
    let unsubscribe = () => {};
    (fbConfig ? loadFirebaseAuth(fbConfig) : Promise.resolve(createLocalAuth()))
      .then((c) => {
        if (cancelled) return;
        setTokenSource((force) => c.getIdToken(force));
        setClient(c);
        unsubscribe = c.subscribe((u) => {
          if (u?.uid !== uidRef.current) {
            uidRef.current = u?.uid ?? null;
            setMe(null);
            setChecked(false);
            setBlocked(null);
          }
          if (u) setNotice(null);
          setUser(u);
        });
      })
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
      unsubscribe();
      setTokenSource(null);
    };
  }, [fbConfig, local]);

  // 2. the server is the authority: react to refused credentials anywhere in the app
  useEffect(() => {
    if (!client) return;
    return onAuthFailure((err) => {
      if (err.status === 401) {
        setNotice(err.message);
        void client.signOut();
      } else if (err.code === "account_not_allowed") {
        setBlocked(err.message);
      }
    });
  }, [client]);

  const verified = !!user && (user.emailVerified || !requireVerified);
  const uid = user?.uid;

  const loadMe = useCallback(async () => {
    try {
      setMe(await api<Me>("/api/me"));
    } catch {
      // 401/403 are handled by the onAuthFailure listener; anything else (network blip,
      // server error) is retried on the next beat without blocking the workspace.
    } finally {
      setChecked(true);
    }
  }, []);

  // 3. profile + heartbeat while signed in
  useEffect(() => {
    if (!uid || !verified) return;
    void loadMe();
    const beat = () => {
      if (document.visibilityState === "visible") void loadMe();
    };
    const timer = window.setInterval(beat, heartbeatMs);
    document.addEventListener("visibilitychange", beat);
    window.addEventListener("focus", beat);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", beat);
      window.removeEventListener("focus", beat);
    };
  }, [uid, verified, loadMe, heartbeatMs]);

  const signOut = useCallback(async () => {
    setNotice(null);
    await client?.signOut();
  }, [client]);

  const signOutEverywhere = useCallback(async () => {
    await api("/api/auth/revoke", { method: "POST" });
    setNotice("You signed out on every device.");
    await client?.signOut();
  }, [client]);

  const refresh = useCallback(async () => {
    const u = await client?.refreshUser();
    if (u) setUser(u);
  }, [client]);

  let status: SessionStatus;
  if (!enabled) status = "disabled";
  else if (failed) status = "error";
  else if (user === undefined) status = "loading";
  else if (user === null) status = "signedOut";
  else if (!verified) status = "verify";
  else if (blocked) status = "blocked";
  else if (!checked) status = "loading";
  else status = "ready";

  return { status, client, user: user ?? null, me, notice, blockedMessage: blocked, signOut, signOutEverywhere, refresh };
}
