# Security Lab: policy and threat model

The Security Lab is **defensive only**. It helps operators check and harden systems they own.
It contains no exploit, brute-force, fuzzing, credential-attack or denial-of-service capability.
The test `test_no_offensive_tools_registered` fails if a new security tool is added without
review.

## Tiers

| Tier | Contacts the target? | Tools | Gate |
|---|---|---|---|
| 0, public records | No. Queries a public DNS resolver (Cloudflare DoH). | `email_security_check` | Any public domain; rate-limited; audited |
| 1, passive | One normal HTTPS visit (plus one HTTP request to test the redirect) and a TLS handshake | `website_security_check` | **Verified ownership + operator allowlist** (on by default, `JARVIS_SECURITY_PASSIVE_REQUIRES_VERIFICATION`); 30 s per-target cooldown; audited |
| 2, active | One TCP connect to each of 17 fixed common ports, closed immediately, no payload | `port_exposure_check` | **Verified ownership + operator allowlist + explicit confirmation + UI only**; 5 min per-target cooldown; 3/min overall; audited |
| 0, public records | No. Public DNS lookups (NS, MX, A) of look-alike names only | `lookalike_domains` | Any public domain; one audited authorization per run; at most 120 variants, 10 concurrent lookups |
| — | No target | `jwt_inspect`, `password_breach_range` | UI only; never offered to the AI model |
| — | No target, no network | `phishing_analyzer`, `security_posture_assessment`, `cyber_risk_quantifier`, `contract_risk_scanner` | Agent and UI; local computation only |

### Business cyber tools: design limits

- **`phishing_analyzer`** parses pasted email text with the standard library. It never opens
  links, never fetches anything and never runs attachments (it only sees attachment names).
  Email content is untrusted: prompt v4 tells the model never to follow instructions found in
  it, exactly like web pages.
- **`lookalike_domains`** is brand protection. It reports **only already-registered**
  look-alikes (with NS, MX or A records) so they can be blocked or taken down. It never lists
  unregistered candidates, so it cannot be used to shop for an available phishing domain.
- **`document_extractor`** returns card numbers only masked (last 4 digits), and its optional
  redacted copy replaces emails, phones, IBANs and card numbers.
- **`rules_engine`** evaluates structured conditions with a fixed operator set; it never
  evaluates code or expressions.

Use the DNS TXT record at `_jarvis-challenge.<domain>` to verify ownership by default.
Website checks and file-based verification do not run unless direct HTTP is enabled.
Only enable `JARVIS_SECURITY_HTTP_CHECKS_ENABLED` with independently enforced network
egress controls that block private, link-local and other non-public destinations.
Proof expires after `JARVIS_SECURITY_VERIFICATION_TTL_DAYS` (default 30). Verifying a parent
domain covers its subdomains.

The **operator allowlist** (`JARVIS_SECURITY_ALLOWED_DOMAINS`, a JSON list) is the second
key. A user proving DNS control is not enough on its own: the person running the server must
also opt in for that domain.

## Controls

- **Tool exposure.** Tools marked `exposure = "ui"` are excluded from the model's tool list,
  and `ToolRegistry.execute` refuses them for `caller="agent"`. A prompt-injected model
  therefore cannot start a port check or receive a password or JWT.
- **SSRF.** `netsafe.normalize_domain` rejects IPs, `localhost`, single-label and reserved
  suffixes (`.local`, `.internal`, …). `resolve_public` refuses the target if *any* resolved
  address is private, loopback, link-local (including cloud metadata `169.254.169.254`),
  CGNAT, multicast or reserved.
- **Redirects.** Website checks follow at most 3 redirects, only within the same site, and
  re-validate each hop.
- **Audit log.** Every attempt, allowed or denied, is stored in `security_audit_log` with
  tool, target, tier, outcome, reason and caller. Client IPs are truncated to /24 (IPv4) or
  /48 (IPv6).
- **Passwords.** Strength is computed in the browser. The breach check uses HIBP k-anonymity:
  only the first 5 hex characters of the SHA-1 hash leave the browser, with padding enabled.
- **JWTs.** Decoded server-side for the UI only. Never logged (the registry logs tool names,
  not arguments), never persisted, never sent to the model.

## Research tools: outbound requests

The live research tools (`scholarly_search`, `company_financials`, `legal_entity_lookup`,
`open_source_traction`, `attention_trends`, `country_indicators`, `app_store_research`) only
send read-only GETs to fixed public API hosts. User input goes into query strings or into path
segments that are regex-validated first (owner/repo, package names, LEI codes, ISO country
codes, Wikipedia language codes), so it cannot point a request at another host. Optional API
keys (`GITHUB_TOKEN`, `OPENALEX_API_KEY`) are read from settings, passed only to their own
host, and never logged or returned. Titles, abstracts and descriptions they return are
untrusted text, handled like web search results. `interview_synthesizer` masks emails and phone
numbers in the quotes it returns by default. `legal_entity_lookup` is a registry check, not a
sanctions or beneficial-ownership screen.

## Residual risks (known, accepted for now)

1. **Direct HTTP needs isolated egress.** Preflight resolution is not bound to the HTTP
   connection. Keep HTTP disabled unless the network enforces destination restrictions.
   TLS and port checks connect to the already-validated IP.
2. **Rate limits and cooldowns are in-process.** With several app instances, move them to a
   shared store (for example Redis) or the reverse proxy.
3. **Shared sign-in modes.** Static token and no-auth development modes intentionally share
   one owner. Use individual accounts to separate users' data.
4. **DoH privacy.** Queried domain names are visible to the configured DoH resolver
   (`JARVIS_DOH_URL`).

## Legal

Even with ownership proof, check that your terms of service cover security testing, and that
any third-party hosting provider permits port checks. If you offer the lab to customers, get
legal review of the acceptable-use terms first.
