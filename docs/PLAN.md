# Jarvis: architecture, decisions and roadmap

_Last updated 2026-12-10. This is a greenfield rebuild: the earlier v4 code was not available,
so nothing from the old build reports was carried over unverified._

## 1. Current status

| Area | State | Evidence |
|---|---|---|
| Typed config, `.env` secrets, production start-up guards | Done | `app/config.py`, `test_api.py::test_production_*` |
| Tool contract and registry (validation, timeouts, retries, error shaping) | Done | `app/tools/`, `test_tool_contract.py` |
| "No tool runs with missing args" regression guard (5 empty forms × every tool) | Done | `test_tool_never_runs_with_missing_args` |
| 43 tools: finance (7), growth (4), forecasts & AI (6), automation (4), operations (7), productivity (3), research (3 incl. web search), security (9); see README | Done | unit tests, plus live checks of weather, Wikipedia, currency, holidays and email security (google.com graded A) |
| Web search: OpenAI hosted search / Tavily / Brave, results marked untrusted, hidden when unconfigured | Done, **live search not yet run** (needs key) | `test_search.py` |
| Security Lab: tiers 0–2, DNS/file ownership proof, operator allowlist, confirmation, cooldowns, audit log, SSRF guard, UI-only tools | Done | `test_security_lab.py`; live: unverified checks refused, metadata IP refused |
| Landing page at `/`: three.js 3D hero (lazy, pauses off-screen, reduced-motion still frame, CSS fallback) and 2D CSS/SVG animations | Done | 2 vitest tests; screenshots desktop dark, mobile light |
| SPA routing (`/app/*` deep links) with immutable asset caching | Done | `test_spa_fallback_and_asset_caching` |
| Persistent tasks (migration 0003): agent can create/list/complete, never delete; Tasks tab; REST API | Done | `test_tasks.py` incl. chat → task end to end |
| Accounts (migration 0004): Firebase Google + email/password sign-in, email verification, password reset; RS256 token verification; real-time lock-out of disabled/deleted/revoked accounts; sign out everywhere; per-user data, budgets and rate limits | Done, **not yet run against a real Firebase project** (needs your config) | `test_auth.py` (30 tests), `Auth.test.tsx` |
| Growth tab (SaaS metrics, pricing, funding round, NPV, printable invoice) | Done | `test_growth_ops_tools.py`; screenshots |
| Landing v2: three.js tool constellation, CSS-3D architecture stack, tilt + flip cards, SVG voice pipeline, typewriter, scroll progress, dual marquee | Done | 5 landing tests; screenshots desktop + mobile |
| 14 new tools (43 total), 2026-11-28: Forecasts & AI (time-series forecast, anomaly detection, A/B test, Monte Carlo cash, inventory, RFM), Automation (rules engine, document extractor + PII redaction, data profiler, cron), Cyber (phishing/BEC analyzer, look-alike domains, posture assessment, cyber risk ROSI); prompt v4; Forecasts & AI and Automation tabs; 4 new Security-tab panels | Done | `test_forecasting_tools.py`, `test_automation_tools.py`, `test_cyber_tools.py`, contract tests; `NewViews.test.tsx`; card screenshots |
| 15 new tools (58 total), 2026-11-28: Sales & customers (lead scoring, churn risk, cohort retention & LTV, commissions, NPS analyzer, marketing budget optimiser), Strategy (decision matrix, market sizing, project risk estimator, OKR scorecard), Ops, compliance & ESG (Erlang C staffing, working capital, SaaS spend audit, contract risk scanner, carbon footprint); prompt v5; Sales & customers and Strategy & ops tabs (15 cards) | Done | `test_sales_tools.py`, `test_strategy_ops_tools.py`, contract tests; `BusinessViews.test.tsx`, `records.test.ts`; every card run against the live server in Chrome (desktop dark, 390 px light), no page errors |
| 10 research tools (68 total), 2026-12-02: live public data (scholarly_search via OpenAlex, company_financials via SEC EDGAR XBRL, legal_entity_lookup via GLEIF, open_source_traction via GitHub/npm/PyPI Stats, attention_trends via Wikimedia pageviews, country_indicators via World Bank, app_store_research via iTunes Search) and offline analysis (price_sensitivity_meter, interview_synthesizer, competitor_landscape); optional `GITHUB_TOKEN` / `OPENALEX_API_KEY`; prompt v6; Research tab (10 cards); palette slots 4-5 (validated light + dark); landing count and carousel | Done | `test_research_tools.py` (mocked APIs + pure functions), contract tests; `ResearchView.test.tsx`, `research.test.ts`; every live tool run against the real APIs; every card run in Chrome against the live server (light + dark) |
| 20 business-operations tools (88 total), 2026-12-10: Finance ops (financial_statements, cash_flow_13_week, ar_collections, budget_variance, transaction_analyzer, price_volume_mix), People (pay_equity, attrition_analyzer, recruiting_funnel, shift_scheduler), Supply chain (supplier_scorecard, abc_xyz_analysis, route_optimizer), Product & governance (feature_prioritizer, ticket_triage, deal_desk_quote, privacy_data_map, risk_register, process_mining, business_health_score); all offline and deterministic; prompt v8; Finance ops, People & supply chain, Product & governance tabs (20 cards); landing count 88; bar labels no longer cropped on short bars | Done | `test_business_ops_tools.py` (38 hand-computed tests), contract tests (715); `OpsViews.test.tsx`; every new card run in Chrome against the live server (1360 px dark, 390 px light), no page errors |
| Landing v4: three.js sales funnel (leads spiral down, drop-outs fall away, wins pool), SVG cohort-heatmap wave, NPS gauge, PERT + Monte Carlo schedule, TAM/SAM/SOM rings, carbon reduction bars, contract scan, 3 new animated icons | Done | `Landing.test.tsx` (funnel WebGL fallback, illustration labels, 58-tool count); screenshots desktop + 390 px with real WebGL |
| Landing v3: three.js forecast landscape and threat-shield scenes, CSS-3D tool carousel, SVG anomaly scanner, automation flow, phishing X-ray, floating hero chips, 3 new animated icons | Done | `Landing.test.tsx` (8 tests incl. WebGL fallbacks); screenshots desktop + 390 px |
| **LangGraph agent** (LangChain `create_agent` + `ChatOpenAI`), default engine | Done | `test_agent.py` (every test on both engines), `test_langgraph_engine.py`, `test_openai_http_contract.py`; real API reached with a fake key (auth error correctly mapped) |
| Agent guardrails: streaming, parallel tool calls, iteration cap with forced final answer, per-turn tool cap, duplicate-call refusal, malformed-JSON handling, provider error mapping, partial save on disconnect | Done | `test_agent.py` |
| Native loop engine (fallback, `JARVIS_AGENT_ENGINE=native`) | Done | same suite |
| Versioned prompts (version stored on every assistant message) | Done | `app/agent/prompts/` |
| Conversation memory (bounded by message count and characters), list and delete | Done | `test_history_*`, `test_chat_sse_end_to_end` |
| Token usage and cost estimates, daily token budget (HTTP 429) | Done | `test_usage_recorded_and_budget_enforced` |
| Voice: push-to-talk, transcription, TTS reply, barge-in interrupt | Built, mocked tests only | `test_voice_endpoints`; **live path not yet run** |
| Phone line (migration 0008), 2026-12-15: call Jarvis from a phone's dialpad through Vapi as a Custom LLM; `POST /phone/vapi/chat/completions` streams OpenAI chunks; per-account line key (SHA-256 stored, shown once), caller allowlist (E.164), on/off, last refused caller; each call is one conversation; "One moment." before slow tools; Phone line tab with setup steps; see `docs/PHONE.md` | Done, **not yet run with a real Vapi number** (needs a Vapi account and a public HTTPS address) | `test_phone.py`, `PhoneView.test.tsx`; local smoke test with the real OpenAI API: greeting, refusal, bad key, tool turn streamed in 6 s; screenshots 1280 px and 390 px |
| Bearer access token, per-IP rate limit, CSP and security headers, request IDs, JSON logs with redaction | Done | `test_api.py` |
| Alembic migrations (auto-run on start) | Done | `test_alembic_migrations_apply` |
| UI: chat, voice, history, finance dashboard, dark mode, mobile layout, empty/error/auth states | Done | 6 vitest tests; manual screenshots (light, dark, 390 px) |
| Dockerfile (multi-stage, non-root), compose, CI | Written, **not built** (no Docker on dev machine) | CI `docker` job will be the first real build |
| Oracle Cloud Always Free deployment, 2026-12-15: `deploy/oracle/` (PowerShell deploy script, idempotent server setup with firewall + Docker, Caddy HTTPS on an sslip.io hostname); fixed `PyJWT` and `cryptography` missing from `pyproject.toml` (the image would have crashed at start) | Written, **not yet run on a real server** | scripts parse (`bash -n`, PowerShell parser); upload bundle checked (0.5 MB, no secrets); all 66 Python dependencies have linux-aarch64 wheels; docs/DEPLOY_ORACLE.md |
| Real OpenAI calls | Run 2026-12-15 through the phone endpoint (LangGraph agent with a tool call, streamed) | `pytest -m live` not yet run |

Totals (2026-12-15): 1119 backend tests, 69 frontend tests, ruff clean, mypy `--strict` clean, `tsc` clean.

## 2. Assumed requirements (please confirm or correct)

The Phase 0 questions are still open, so I built for the defaults below. Each row says what
changes if the assumption is wrong.

| # | Assumption | If wrong |
|---|---|---|
| A1 | ~~Single tenant~~ **Answered 2026-12-03: multi-user business app.** Firebase Auth (Google + email/password), `user_id` on every row, per-user budgets and rate limits. Shared-token mode kept for single teams. | See docs/AUTH.md |
| A2 | **Light load**: fewer than 20 concurrent users, a few hundred chats a day | Above roughly 50 concurrent users: Postgres, 2+ instances, shared rate limiter |
| A3 | **Moderately sensitive data**: business figures, possibly personal data typed into chat | Regulated data (health, payments, children) needs a compliance review before launch |
| A4 | **Languages**: whatever the OpenAI models handle. Tested with English, Spanish and Hindi strings. | A language that must be supported formally needs its own eval set and possibly a different speech model |
| A5 | **Latency**: first token under 2 s and first audio under 4 s is acceptable | Under 1 s voice needs the OpenAI Realtime API (WebSocket/WebRTC). That is a separate voice path, about 2 weeks. |
| A6 | **Budget**: $5–25 a month hosting, OpenAI spend capped by `JARVIS_DAILY_TOKEN_BUDGET` | — |
| A7 | **No billing and no third-party integrations** yet | Each integration is a tool plugin, with no core changes |

## 3. Architecture

```
Browser (React)
  │  HTTPS, Bearer token
  ▼
FastAPI (single process, stateless apart from the DB)
  ├── SecurityHeaders / CORS / request-id middleware
  ├── /api/chat ──► AgentRunner ──► LLMClient (OpenAI Chat Completions, streamed)
  │                    │  tool calls
  │                    ▼
  │                ToolRegistry ── validate ─► Tool.run (timeout, retry) ─► validate output
  ├── /api/tools/{name}/run (dashboard, same registry path)
  ├── /api/voice/transcribe | speak ──► OpenAI STT / TTS
  └── SQLAlchemy ──► SQLite (default) | Postgres (by changing the URL)
```

### Key decisions

- **LangGraph as the agent runtime (your decision, 2026-11-27).** LangChain 1.x
  `create_agent` compiles to a LangGraph `model ⇄ tools` graph. Jarvis guardrails are a single
  `AgentMiddleware`:
  - `awrap_model_call` strips tools from the last allowed model call, so a turn always ends
    with an answer.
  - `awrap_tool_call` routes every call through `TurnGuard` and then `ToolRegistry`. LangChain
    only sees JSON schemas and never validates or runs tool code itself.
  - `aafter_model` converts malformed tool calls so they are answered, not silently dropped.

  Persistence, budgets and the SSE contract stay in `AgentRunner`, so the engine can be
  swapped without touching them. The native loop remains as a fallback.
  - **Memory:** conversation memory stays in our database, not in a LangGraph checkpointer.
    Deletion and retention controls then live in one place.
  - **Checkpointer:** add one (`langgraph-checkpoint-sqlite` or `-postgres`) when a feature
    needs to pause and resume a graph, for example human approval before a sensitive tool runs.
  - **Next LangGraph features:** multi-step workflows (report generation), a
    human-in-the-loop step for risky tools, and multi-agent routing.
- **OpenAI SDK 3.x uses `httpx2`** (not `httpx`). HTTP-level tests inject an `httpx2`
  mock transport, and test settings point at an unresolvable base URL, so a test can never
  call the real API.
- **Chat Completions instead of the Responses API.** It is stable and the Responses API's
  hosted tools are not needed yet. `ChatOpenAI(use_responses_api=True)` switches the
  LangGraph engine over when wanted.
- **Optional tracing.** LangSmith (a hosted, paid tier above the free plan) can trace every
  graph run by setting `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` in the process
  environment. It is not enabled. It sends prompts, tool inputs and outputs to a third party,
  so decide this with the privacy review (§7).
- **Models are configurable.** Defaults: `gpt-4.1-mini` (fast tool calls, no reasoning
  latency), `gpt-4o-mini-transcribe` and `gpt-4o-mini-tts`. Compare `gpt-5.x-mini` against a
  small eval set before switching. It may be smarter but slower for voice.
- **Tools are pure and validated.** The model never reaches a tool's `run` with unvalidated
  input. Finance maths is deterministic code, never LLM arithmetic.
- **Memory replays only user and assistant text.** Tool traces are stored but not replayed.
  This keeps token cost bounded and avoids orphaned tool-call messages.
- **System trust store (`truststore`).** Your machine re-signs HTTPS traffic (probably
  antivirus), which broke Python's TLS verification. Using the OS trust store fixed it for
  the tools and the OpenAI SDK.

### Infrastructure: simplest option first, and when to upgrade

| Need | Chosen now | Upgrade when |
|---|---|---|
| Persistence | SQLite file on a volume | More than 1 app instance, or write contention: move to managed Postgres (only `JARVIS_DATABASE_URL` and the `asyncpg` driver change) |
| Rate limiting | In-process sliding window | More than 1 instance: enforce at the proxy (Caddy, nginx, Cloudflare) or in Redis |
| Cache / queue | **None** | Long-running tools (report generation, exports) need a job queue (arq or RQ with Redis). Not before. |
| Container orchestration | **None**. One container (UI and API) | Need for zero-downtime deploys across hosts, or more than 3 instances: Fly Machines or a managed container platform. Kubernetes is not justified at this scale. |
| Hosting | To decide (see Q6). Candidates: a **Hetzner/DigitalOcean VPS with Caddy** (about $5–7/mo, most control) or **Fly.io / Render** (about $5–25/mo, less ops) | — |
| TLS | Reverse proxy (Caddy auto-TLS) or the platform's own | — |

## 4. Not carried over from the old reports (deliberately)

| Feature | Status | Why |
|---|---|---|
| Web search, news headlines | **Built** (2026-11-27) | Uses OpenAI hosted search by default (no new vendor); Tavily or Brave are optional |
| Security Lab | **Built** (2026-11-27), defensive only | Policy in `docs/SECURITY.md` |
| Landing page | **Built** (2026-11-27) | `/` with 3D and 2D animations |
| API-key management UI | Not built | With a single tenant the key lives in server env, which is safer. A per-user key UI only makes sense with multi-user (A1). |

## 5. Roadmap

Effort estimates assume one developer working with me. ✅ = done in this pass.

### Phase 1: Foundations ✅ (except live verification)
- [ ] **You**: add your key, run `pytest -m live`, and try voice in Chrome or Edge. _0.5 day_
- [ ] Add a small eval set (about 20 prompts: tool choice, argument extraction, refusal to
      guess, language matching) that runs in live mode. _1 day_

### Phase 2: Product (scope depends on answers)
- [ ] Streaming TTS (sentence-chunked) so speech starts before the full reply. _1–2 days_
- [ ] Markdown rendering for assistant replies, using a sanitising renderer. _0.5 day_
- [ ] Export: CSV/XLSX for finance results; conversation export. _1–2 days_
- [ ] Landing page and onboarding. _2–3 days_
- [x] Multi-user auth (2026-12-03): Firebase, Google + email/password, real-time session checks, per-user data (migration 0004). See docs/AUTH.md.
- [ ] Account deletion / data export endpoint (GDPR, DPDP data-subject rights). _1 day_
- [ ] Roles (admin vs member) via Firebase custom claims, admin view of users and usage. _2–3 days_
- [ ] Realtime voice, **only if A5 is wrong**. _about 2 weeks_

### Product next steps (candidates, ask before building)
- [ ] Save invoices and number them sequentially per seller (needs a table + migration). _1 day_
- [ ] Recurring tasks and email/push reminders for due tasks (needs a scheduler and a mail
      provider, which is a paid service decision). _2–3 days_
- [ ] CSV import for pipeline deals and the MRR bridge. _1 day_
- [x] Per-user data (2026-12-03): conversations, tasks, usage, Security Lab domains and audit.

### Phase 3: Security and privacy
- [ ] Dependency scanning (pip-audit, npm audit, Dependabot) and secret scanning
      (gitleaks) in CI. _0.5 day_
- [ ] Data retention job: delete conversations after N days (configurable). _0.5 day_
- [x] Prompt-injection baseline for web content: results are labelled untrusted, size-capped,
      and the v2 prompt forbids following embedded instructions. Side-effecting and secret-
      handling tools are UI-only, so an injected instruction cannot reach them.
- [ ] Prompt-injection red-team eval set (about 20 adversarial pages) in live mode. _1 day_
- [ ] Pin validated IPs in HTTP fetches to close the DNS-rebinding window (docs/SECURITY.md
      residual risk 1). _0.5 day_
- [ ] Security Lab, **if you choose to keep it**: password-strength and JWT-decode tools that
      run purely locally; a localhost-only port check. Any public-target check additionally
      needs DNS/file ownership proof, an operator allowlist, explicit confirmation per run,
      rate limits and an audit log. No exploit, brute-force or DoS features. _3–5 days_
- [ ] OWASP ASVS L1 self-review. _1 day_

### Phase 4: Quality
- [ ] Playwright E2E (chat with a mocked LLM, finance, auth) in CI. _1–2 days_
- [ ] Coverage gate (`pytest-cov`, target 85% for `app/`). _0.5 day_
- [ ] Load test (k6 or Locust) against a mocked LLM to size the instance. _1 day_
- [ ] ESLint for the frontend. _0.5 day_

### Phase 5: Deployment and operations
- [ ] First real Docker build and container smoke test (CI job exists). _0.5 day_
- [ ] Staging and production on the chosen host, deployed on tag, with rollback to the
      previous image. _1–2 days_
- [ ] Backups: nightly SQLite `.backup` (or Postgres PITR) to object storage, plus a
      **monthly restore test**. _1 day_
- [ ] Observability: uptime check on `/readyz`, error alerting (Sentry free tier), a cost
      dashboard from `usage_records`, and an alert at 80% of the daily budget. _1–2 days_

### Phase 6: Launch readiness
- [ ] Runbooks (key rotation, budget exceeded, provider outage, restore), admin
      usage page, launch checklist. _2 days_

## 6. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Leaked URL burns OpenAI credit | High without the token | Production refuses to start without an access token; daily token budget; rate limit |
| Model guesses missing financial inputs | Medium | Prompt rule, plus validation that rejects missing args, plus the error returned to the model. An eval set (Phase 1) will measure it. |
| Model or price changes break defaults | Medium | Models and prices are config. The live test suite catches breakage. |
| Voice latency feels slow | Medium | Measure first. Then sentence-chunked TTS. Realtime API only if needed. |
| SQLite on an ephemeral disk loses data | Medium on PaaS | Use a persistent volume; backups with restore tests |
| Prompt injection through fetched web content | Low now (only Wikipedia) | Must be addressed before adding web search |

## 7. Where you need legal or compliance review (this document is not that)

- **Privacy policy and terms** before any external user touches it. Transcripts and finance
  figures are personal and/or commercially sensitive.
- **GDPR/UK GDPR** if any EU/UK users (lawful basis, DPA with OpenAI, data subject rights).
  **India DPDP Act 2023** if serving Indian users.
- **OpenAI data use**: confirm your org's API data-retention settings and whether you need
  Zero Data Retention.
- **Financial outputs**: a "not financial advice" disclaimer is in the prompt and UI. If you
  market it for investment or lending decisions, get advice on regulatory scope.
- **Security Lab**: scanning infrastructure you don't own is illegal in many jurisdictions
  even with "ownership proof" UIs. Get legal sign-off on the terms before offering it to
  third parties.

## 8. Open questions

1. Who are the users: just you, an internal team, or the public? (A1)
2. Expected concurrent users and daily sessions in 6 months? (A2)
3. What data will users enter, and from which countries? (A3)
4. Which languages must work well? (A4)
5. Voice latency target? (A5)
6. Hosting budget and preference (VPS vs PaaS)? (A6)
7. Billing or integrations needed in the next 3 months? (A7)
8. Which web search / news provider, if any (paid)?
9. Security Lab: keep (for whom?) or drop?
10. How long should conversations be kept?
