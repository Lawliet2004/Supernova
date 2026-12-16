# Authentication and accounts

Jarvis supports three modes, chosen by `JARVIS_AUTH_PROVIDER` (default `auto`):

| Mode | When `auto` picks it | Who can use it | Data |
|---|---|---|---|
| `firebase` | `FIREBASE_PROJECT_ID` is set | Anyone who signs in with **Google** or **email + password** (optionally limited to your domains) | Private to each account |
| `token` | `JARVIS_ACCESS_TOKEN` is set | Anyone holding the one shared token | Shared by everyone (`local` user) |
| `local` | neither is set | Anyone with a **built-in email + password account**. No external service. | Private to each account |
| `none` | never; set `JARVIS_AUTH_PROVIDER=none` | Anyone who can reach the server. **Development only**: production refuses to start. | Shared (`local` user) |

Both `firebase` and `local` give every user a private workspace. Use `local` to get going
with nothing to set up; use Firebase when you want Google sign-in, email verification and
password-reset emails. To pick one explicitly, set `JARVIS_AUTH_PROVIDER=local` or
`JARVIS_AUTH_PROVIDER=firebase`.

## Built-in accounts (`local`)

Open `/app` (or **Sign in** on the home page). The sign-in screen offers **Create an account**;
the first account you create is an ordinary account like any other.

- **Passwords** are stored only as scrypt hashes (N=2^16, r=8, p=1, random salt). At least 8
  characters (`JARVIS_AUTH_PASSWORD_MIN_LENGTH`); the most common passwords are refused.
- **Sessions** are random 256-bit tokens kept in the browser. The database stores only their
  SHA-256, so a copy of the database can't be used to sign in. A session lasts
  `JARVIS_AUTH_SESSION_DAYS` (30) days.
- **Real time.** Every API request checks its session in the database, so *Sign out*, *Sign out
  everywhere*, *Change password* (signs out every other device) and a disabled account take
  effect on the next request. Open workspaces check every 15 seconds and when the tab
  regains focus, and signing in or out in one tab updates every other tab of the browser
  immediately.
- **Brute force.** 20 sign-in attempts per minute per IP (`JARVIS_AUTH_RATE_LIMIT_PER_MINUTE`),
  and 10 failed passwords in 15 minutes lock that email address for the rest of the window.
  Wrong password and unknown email get the same answer and take the same time.
- **No emails are sent**, so there is no email verification and no "reset by email". A user
  who forgets their password asks an administrator, who runs `set-password` (below).
- `JARVIS_AUTH_ALLOWED_EMAIL_DOMAINS` / `JARVIS_AUTH_ALLOWED_EMAILS` limit which addresses can
  register, but addresses aren't verified. For an invite-only workspace, set
  `JARVIS_AUTH_SIGNUP_ENABLED=false` and create the accounts yourself.

Administration (run in `backend/`, with the same `.env` as the server):

```bash
python -m app.accounts list                              # accounts, live sessions, last seen
python -m app.accounts create you@example.com --name "Your Name"   # prompts for a password
python -m app.accounts set-password you@example.com      # also signs them out everywhere
python -m app.accounts disable you@example.com           # locks out at once
python -m app.accounts enable you@example.com
python -m app.accounts sign-out you@example.com          # every device
python -m app.accounts claim-local-data you@example.com  # adopt data from before sign-in
```

`claim-local-data` moves conversations, tasks, usage, Security Lab domains and audit entries
that were created while sign-in was off (owner `local`) to that account.

The rest of this guide covers Firebase.

## How it works

```
Browser (Firebase JS SDK)                    Jarvis API                         Firebase
  sign in: Google popup / email+password ──────────────────────────────────────► Auth
  ◄────────────────────────────── ID token (JWT, 1 h) + refresh token ───────────
  every API call: Authorization: Bearer <ID token> ──►
                                               1. verify RS256 signature with Google's
                                                  public certs (cached), aud, iss, exp,
                                                  iat, auth_time, sub
                                               2. policy: no anonymous accounts,
                                                  verified email, allowed domains
                                               3. account still active? ─ accounts:lookup ─►
                                                  (cached per user, 30 s by default)
                                               4. run the request as that user
```

**What "real time" means here**

- **Live auth state in the browser.** The UI subscribes to Firebase's `onIdTokenChanged`.
  Signing in or out in one tab updates every open tab; ID tokens refresh silently every hour.
- **Server-enforced lock-out.** With a service account configured, the server checks with
  Firebase whether the account was **disabled**, **deleted**, or had its **sessions revoked**.
  Any of those locks the user out within `JARVIS_AUTH_SESSION_CHECK_TTL_S` seconds (30 by
  default; `0` checks every request), instead of when the ID token expires (up to an hour).
  The browser signs out the moment the API answers 401.
- **Heartbeat.** An open workspace pings `/api/me` every minute while visible and whenever
  the tab regains focus, so idle tabs notice a revocation too.
- **Sign out everywhere.** The account menu's *Sign out everywhere* revokes every session on
  every device (`POST /api/auth/revoke`).
- **Email verification** opens the workspace automatically: the confirmation screen polls
  Firebase every 5 seconds, so clicking the link in the email (on any device) is enough.

**Per-user data.** Conversations, messages, tasks, usage, Security Lab domains and the
Security Lab audit log all belong to the signed-in account. Another account's ids answer
404. Each user proves domain ownership for themselves. Rate limits apply per account, and
each account has its own daily AI allowance (`JARVIS_USER_DAILY_TOKEN_BUDGET`, default
200,000 tokens) on top of the deployment-wide cap.

## Set up Firebase (about 10 minutes)

1. **Create a project** at <https://console.firebase.google.com> (Google Analytics is not
   needed).
2. **Enable sign-in methods**: *Build → Authentication → Get started → Sign-in method*.
   - Enable **Email/Password**.
   - Enable **Google**, and pick a support email.
3. **Authorized domains**: *Authentication → Settings → Authorized domains*. `localhost` is
   there already. Add your production domain (e.g. `jarvis.yourcompany.com`). Google sign-in
   fails with "unauthorized domain" until you do.
4. **Register a web app**: *Project settings (gear) → General → Your apps → Web (`</>`)*.
   Copy these values from the config snippet into `.env`:

   ```ini
   FIREBASE_PROJECT_ID=your-project-id          # projectId
   FIREBASE_WEB_API_KEY=AIza...                 # apiKey
   FIREBASE_AUTH_DOMAIN=your-project-id.firebaseapp.com   # authDomain
   FIREBASE_APP_ID=1:1234567890:web:abc123      # appId
   ```

   These are **public** identifiers: the server sends them to the browser. Access is enforced
   by Firebase and by the server's token checks, not by keeping them secret.
5. **Create a service account key** (secret, needed in production): *Project settings →
   Service accounts → Generate new private key*. Store the JSON file **outside the repo**,
   then either:

   ```ini
   FIREBASE_SERVICE_ACCOUNT_FILE=C:/secure/your-project-firebase-adminsdk.json
   ```

   or copy its `client_email` and `private_key` fields (best for Docker and PaaS):

   ```ini
   FIREBASE_CLIENT_EMAIL=firebase-adminsdk-abc12@your-project-id.iam.gserviceaccount.com
   FIREBASE_PRIVATE_KEY="-----BEGIN PRIVATE KEY-----\nMIIE...\n-----END PRIVATE KEY-----\n"
   ```

   Keep the private key on one line with literal `\n`, inside double quotes. Never commit the
   key. `.gitignore` already excludes `.env` and `*-firebase-adminsdk-*.json`.
6. **Restart the backend.** The startup log shows `"auth": "firebase"` and
   `"session_checks": true`. Open `/app`; you get the sign-in screen.

Optional:

```ini
# Only people with a verified address at these domains (or these exact addresses) get in.
JARVIS_AUTH_ALLOWED_EMAIL_DOMAINS=["yourcompany.com"]
JARVIS_AUTH_ALLOWED_EMAILS=["advisor@gmail.com"]
# Hide a sign-in method in the UI (also disable it in the Firebase console).
JARVIS_AUTH_EMAIL_PASSWORD_ENABLED=false
```

For **Docker**, put the variables in `.env` (compose passes it through `env_file`). Prefer
`FIREBASE_CLIENT_EMAIL` + `FIREBASE_PRIVATE_KEY`: the container is read-only and has no
mounted secrets directory.

## Production checklist

- [ ] Serve over **HTTPS**: every API request carries an ID token.
- [ ] Production domain added to Firebase **Authorized domains**.
- [ ] Service account configured. Production refuses to start without one unless you set
      `JARVIS_AUTH_CHECK_REVOKED=false`, which means revocations wait for token expiry (≤ 1 h).
- [ ] *Authentication → Settings → User actions*: turn off "Enable create (sign-up)" if only
      invited users should get accounts. Then create users yourself in the console.
- [ ] *Authentication → Settings → Password policy*: set a minimum length of 8 or more.
- [ ] Consider **email enumeration protection** (*Authentication → Settings*), which is on by
      default for new projects.
- [ ] Consider **App Check** for the Firebase project to limit abuse of the sign-up endpoint.
- [ ] Customise the email templates (*Authentication → Templates*): sender name, and an action
      URL on your own domain.
- [ ] Review `JARVIS_USER_DAILY_TOKEN_BUDGET` and `JARVIS_DAILY_TOKEN_BUDGET` for your pricing.

## Operating it

| Task | How |
|---|---|
| Lock someone out now | Firebase console → Authentication → Users → ⋮ → **Disable account**. Takes effect within the session-check TTL (30 s). |
| Remove an account | Delete it in the console. API access stops within the TTL. Their rows stay in the Jarvis database under their uid until you delete them. |
| Force a user to sign in again | Ask them to use *Sign out everywhere*, or disable then re-enable the account. |
| See who uses it | `users` table: uid, email, provider, `created_at`, `last_seen_at` (updated at most every 5 minutes). |
| Existing single-user data | Rows created before Firebase (token or no-auth mode) belong to the `local` user and are not visible to Firebase accounts. Reassign them with SQL, e.g. `UPDATE conversations SET user_id = '<uid>' WHERE user_id = 'local';` (likewise `tasks`, `usage_records`, `verified_domains`, `security_audit_log`). |

## Security notes

- Tokens are verified locally with PyJWT against Google's certificates (RS256 only, `kid`
  required, unknown keys trigger at most one refetch every 30 s). No Google SDK is involved.
- The service account obtains OAuth access tokens with the RFC 7523 JWT-bearer grant and only
  calls Identity Toolkit `accounts:lookup` and `accounts:update`.
- If Firebase is unreachable, a user checked in the last 10 minutes keeps access; anyone else
  gets 503 (fail closed).
- Anonymous Firebase accounts are always refused. Email/password accounts need a verified
  address unless `JARVIS_AUTH_REQUIRE_VERIFIED_EMAIL=false`. An allowed-domain rule only
  matches verified addresses.
- With Firebase enabled, the Content Security Policy additionally allows
  `apis.google.com` (script), your auth domain (frame), the two Google token endpoints
  (connect) and `*.googleusercontent.com` (profile photos). `Cross-Origin-Opener-Policy`
  becomes `same-origin-allow-popups` so the Google popup can report back.
- ID tokens are kept by the Firebase SDK in IndexedDB. As with any browser session, an XSS
  bug would expose them; the strict CSP is the main defence.
