// Firebase Authentication for the workspace: email/password and Google sign-in.
//
// The Firebase SDK is imported lazily, so deployments without Firebase never download it.
// Sessions are live: `subscribe` is backed by onIdTokenChanged, which fires on sign-in,
// sign-out (including in other tabs of this browser) and on every hourly token refresh.

import type { FirebaseWebConfig } from "./api";

export interface AuthUser {
  uid: string;
  email: string | null;
  displayName: string | null;
  photoURL: string | null;
  emailVerified: boolean;
  /** "password", "google.com", ... */
  providers: string[];
}

export interface AuthClient {
  subscribe(listener: (user: AuthUser | null) => void): () => void;
  getIdToken(forceRefresh: boolean): Promise<string | null>;
  signInWithGoogle(): Promise<void>;
  signInWithEmail(email: string, password: string): Promise<void>;
  signUpWithEmail(name: string, email: string, password: string): Promise<void>;
  resetPassword(email: string): Promise<void>;
  resendVerification(): Promise<void>;
  /** Re-reads the account from Firebase (e.g. after the user clicks the verification link). */
  refreshUser(): Promise<AuthUser | null>;
  signOut(): Promise<void>;
  /** False when the server can't email a reset link (built-in accounts). Default true. */
  passwordReset?: boolean;
  /** Built-in accounts only: change the password, signing out every other session. */
  changePassword?(current: string, next: string): Promise<void>;
}

const MESSAGES: Record<string, string> = {
  "auth/invalid-credential": "That email and password don't match. Try again or reset your password.",
  "auth/wrong-password": "That email and password don't match. Try again or reset your password.",
  "auth/user-not-found": "That email and password don't match. Try again or reset your password.",
  "auth/invalid-email": "Enter a valid email address.",
  "auth/missing-password": "Enter your password.",
  "auth/email-already-in-use": "An account with this email already exists. Sign in instead.",
  "auth/weak-password": "Choose a stronger password: at least 8 characters.",
  "auth/password-does-not-meet-requirements": "That password doesn't meet this workspace's password rules.",
  "auth/too-many-requests": "Too many attempts. Wait a minute, then try again.",
  "auth/user-disabled": "This account has been disabled. Contact your administrator.",
  "auth/network-request-failed": "Can't reach the sign-in service. Check your connection.",
  "auth/popup-blocked": "Your browser blocked the Google sign-in window. Allow pop-ups and try again.",
  "auth/unauthorized-domain":
    "This website isn't on the Firebase project's list of authorized domains. Ask the administrator to add it.",
  "auth/operation-not-allowed": "This sign-in method isn't enabled for this workspace.",
  "auth/account-exists-with-different-credential":
    "This email is already registered with a different sign-in method. Use that method instead.",
  "auth/requires-recent-login": "Please sign in again to continue.",
  "auth/invalid-api-key": "Sign-in is misconfigured on the server (Firebase API key).",
};

/** Errors the user caused deliberately (closing the popup): show nothing. */
export function isSilentAuthError(e: unknown): boolean {
  const code = (e as { code?: string })?.code;
  return code === "auth/popup-closed-by-user" || code === "auth/cancelled-popup-request" ||
    code === "auth/user-cancelled";
}

export function authErrorMessage(e: unknown): string {
  const ready = (e as { userMessage?: string })?.userMessage;
  if (ready) return ready; // built-in accounts: the server's message is already user-facing
  const code = (e as { code?: string })?.code;
  return (code && MESSAGES[code]) || "Sign-in failed. Please try again.";
}

export async function loadFirebaseAuth(config: FirebaseWebConfig): Promise<AuthClient> {
  const [{ initializeApp, getApps }, fb] = await Promise.all([import("firebase/app"), import("firebase/auth")]);
  const app = getApps()[0] ?? initializeApp(config);
  const auth = fb.getAuth(app);
  auth.useDeviceLanguage(); // verification and reset emails in the user's language

  const toUser = (u: import("firebase/auth").User | null): AuthUser | null =>
    u && {
      uid: u.uid,
      email: u.email,
      displayName: u.displayName,
      photoURL: u.photoURL,
      emailVerified: u.emailVerified,
      providers: u.providerData.map((p) => p.providerId),
    };
  const continueUrl = () => ({ url: `${window.location.origin}/app` });

  // Completes a redirect-based Google sign-in (the popup fallback); errors surface later.
  fb.getRedirectResult(auth).catch(() => undefined);

  return {
    subscribe: (listener) => fb.onIdTokenChanged(auth, (u) => listener(toUser(u))),
    async getIdToken(forceRefresh) {
      await auth.authStateReady();
      return auth.currentUser ? auth.currentUser.getIdToken(forceRefresh) : null;
    },
    async signInWithGoogle() {
      const provider = new fb.GoogleAuthProvider();
      provider.setCustomParameters({ prompt: "select_account" });
      try {
        await fb.signInWithPopup(auth, provider);
      } catch (e) {
        if ((e as { code?: string }).code === "auth/popup-blocked") {
          await fb.signInWithRedirect(auth, provider);
          return;
        }
        throw e;
      }
    },
    async signInWithEmail(email, password) {
      await fb.signInWithEmailAndPassword(auth, email.trim(), password);
    },
    async signUpWithEmail(name, email, password) {
      const cred = await fb.createUserWithEmailAndPassword(auth, email.trim(), password);
      if (name.trim()) await fb.updateProfile(cred.user, { displayName: name.trim() });
      await fb.sendEmailVerification(cred.user, continueUrl());
    },
    async resetPassword(email) {
      await fb.sendPasswordResetEmail(auth, email.trim(), continueUrl());
    },
    async resendVerification() {
      if (auth.currentUser) await fb.sendEmailVerification(auth.currentUser, continueUrl());
    },
    async refreshUser() {
      if (!auth.currentUser) return null;
      await fb.reload(auth.currentUser);
      // A fresh token carries the new email_verified claim to the server.
      await auth.currentUser.getIdToken(true);
      return toUser(auth.currentUser);
    },
    signOut: () => fb.signOut(auth),
  };
}
