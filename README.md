# Jarvis

A multilingual voice and chat assistant for founders and small-business operators, with a
landing page at `/` and the workspace at `/app`.

**88 tools.** Each has a strict schema and tests proving it never runs on missing arguments.

| Group | Tools |
|---|---|
| Finance | cash runway, customer economics, revenue forecast, break-even, loan amortization, NPV/IRR, hiring impact on runway |
| Growth & fundraising | SaaS metrics (NRR, GRR, quick ratio), pricing optimizer, pipeline forecast, funding round (dilution, option pool shuffle) |
| Forecasts & AI | time-series forecast (Holt / Holt-Winters, prediction intervals, backtest MAPE), anomaly detection (rolling median + robust z-score), A/B test analyzer (p-value, CI, P(B beats A), sample size, sample-ratio mismatch), Monte Carlo cash simulator, inventory optimizer (EOQ, safety stock, reorder point), RFM customer segmentation |
| Sales & customers | lead scoring (fit × intent, with reasons and next step), churn early warning (ranked save list with playbooks), cohort retention & LTV (heatmap, size-weighted curve, projection), sales commissions (marginal tiers, accelerators, cap), NPS analyzer (95% CI by normal approximation, segments, comment themes), marketing budget optimiser (diminishing returns, equalised marginal CPA) |
| Strategy | decision matrix (weighted, dominance, weight-sensitivity flips), market sizing (TAM/SAM/SOM bottom-up and top-down, projection), project risk estimator (PERT, critical path, seeded Monte Carlo), OKR scorecard (lower-is-better targets, pace vs time elapsed) |
| Ops, compliance & ESG | support staffing (Erlang C, shrinkage, occupancy cap), working capital (DSO/DIO/DPO, cash conversion cycle, cash released), SaaS spend audit (unused seats, overlaps, annual billing, renewals), contract risk scanner (offline clause patterns, not legal advice), carbon footprint (Scope 1/2/3 estimate, location- and market-based Scope 2, levers) |
| Finance operations | financial statements (P&L, balance sheet with balance check, health-rated ratios), 13-week cash flow (recurring dated items, probability-weighted receipts, low point and funding gap), receivables & collections (ageing, provision-matrix credit loss, DSO, dunning stage per customer), budget vs actual (sign-aware variance, materiality, run-rate landing), bank statement analyzer (offline categorisation, subscriptions, duplicate payments, outliers), price-volume-mix revenue bridge |
| People | pay bands & equity (compa-ratios, raw vs level-adjusted gaps, cost to reach band minimum), attrition analyzer (annualised by team and type, tenure at exit, first-year retention, turnover cost), recruiting funnel planner (back-solved stage volumes, req open-by dates, interview load), shift scheduler (availability, skills, hour caps, rest rules, fair hours) |
| Supply chain | supplier scorecard (weighted OTIF/quality/cost/lead time, tiers, Kraljic, HHI concentration), ABC-XYZ inventory classes with stocking policies and dead stock, delivery route optimizer (sweep + nearest neighbour + 2-opt, capacity, Maps links) |
| Product & governance | feature prioritizer (RICE / WSJF, dependency-aware quarter plan), support ticket triage (category, priority, SLA risk, churn flag, suggested reply), deal desk quote (volume tiers, approval matrix, margin floor, multi-year TCV), privacy data map (GDPR / UK GDPR / India DPDP checklist, not legal advice), risk register (5×5 residual scoring, appetite, expected loss), process mining (variants, cycle time, bottleneck, rework), business health score with an investor-update draft |
| Automation | approval & routing rules engine (structured conditions, never `eval`), document extractor with PII redaction, CSV data-quality profiler, cron schedule explainer (DST-aware) |
| Operations | currency conversion (ECB rates), meeting planner (time zones and DST), public holidays, business days, invoice builder (prints to PDF), calculator, world clock |
| Productivity | tasks: create, list, complete. Stored in your database; the assistant cannot delete them. |
| Research & market intelligence | scholarly papers (OpenAlex: citations, free full texts, publishing momentum, topics), public company financials (SEC EDGAR XBRL: growth, margins, FCF, Rule of 40), legal entity / KYB check (GLEIF LEI register: status, parents, red flags), open-source traction (GitHub commit momentum and health score, npm and PyPI downloads), attention trends (Wikipedia pageviews: momentum, seasonality, share of attention), country market scan (World Bank, weighted digital / consumer / B2B score), App Store competitors (ratings share, update cadence, vulnerable incumbents), Van Westendorp price sensitivity with Newton-Miller-Smith, customer interview synthesis (themes, pains, workarounds, willingness to pay, saturation), competitor landscape (table stakes, white space, value frontier), plus web search and news (OpenAI, Tavily or Brave), Wikipedia and weather |
| Security lab (defensive) | phishing & invoice-fraud analyzer (offline), look-alike domain monitor (registered domains only), security posture assessment (CIS-mapped), cyber risk quantifier (ALE, ROSI), email spoofing check, website headers and TLS, port exposure, JWT inspector, password breach check |

All forecasting, sales, strategy, operations, finance-ops, people, supply-chain, product, governance, automation, market-research and cyber-scoring tools are pure, deterministic Python (no extra
dependencies; simulations take a seed), so they work without an OpenAI key and are fully
unit-tested.

**Accounts.** Email + password sign-in works out of the box (built-in accounts, nothing to
set up), or use Firebase Authentication for Google sign-in, email verification and password
reset. Either way: per-user private data, per-user AI allowances, and real-time sign-out of
revoked or disabled accounts. See [`docs/AUTH.md`](docs/AUTH.md).

Workspace tabs: Assistant · Tasks · Finance · Growth · Finance ops · Sales & customers · Strategy & ops · People & supply chain · Product & governance · Research · Forecasts & AI · Automation · Security lab · Phone line.

The seven live research tools use free public APIs and need no keys. Two optional keys raise
their limits: `GITHUB_TOKEN` (GitHub: 60 to 5,000 requests an hour) and `OPENALEX_API_KEY`
(OpenAlex: a dedicated daily budget instead of one shared per IP). See `.env.example`.

See [`docs/SECURITY.md`](docs/SECURITY.md) for the Security Lab policy: ownership
verification, operator allowlist, tiers, audit log and residual risks.

- **Backend**: FastAPI with a **LangGraph agent** (LangChain `create_agent` + `ChatOpenAI`,
  streamed to the browser over SSE), SQLAlchemy with Alembic, and SQLite by default. A
  dependency-light native loop is available as a fallback (`JARVIS_AGENT_ENGINE=native`).
- **Frontend**: React 19, Vite and TypeScript, with Recharts for charts. Light and dark themes.
- **Voice**: push-to-talk, then OpenAI speech-to-text, then the agent, then OpenAI
  text-to-speech. Talking interrupts playback.
- **Phone line**: call Jarvis from any phone's dialpad. A voice platform (Vapi) owns the
  number and the speech; Jarvis answers as its Custom LLM with a restricted set of read-only
  tools. Set up the line key and caller allowlist in the Phone line tab. See
  [`docs/PHONE.md`](docs/PHONE.md).

See [`docs/PLAN.md`](docs/PLAN.md) for the architecture, decisions, roadmap and open questions.

---

## 1. Add your OpenAI key

```powershell
copy .env.example .env
notepad .env        # set OPENAI_API_KEY=sk-...
```

`.env` is git-ignored. Never paste the key into code, commits, issues or chat. If a key has
ever been exposed, rotate it at https://platform.openai.com/api-keys.

The server reads the key once at startup, so restart the backend after you change it.
`GET /readyz` reports `"openai_configured": true` once the key has been loaded. The key's
value is never returned or logged.

## 1b. Sign-in

Sign-in is on by default: open `/app` (or **Sign in** on the home page) and choose **Create an
account**. Accounts are stored in Jarvis's own database. For Google sign-in and
verification/reset emails instead, fill in the `FIREBASE_*` values in `.env` and restart
(10-minute setup in [`docs/AUTH.md`](docs/AUTH.md)). Manage built-in accounts with
`python -m app.accounts` (in `backend/`).

## 2. Run locally (development)

Requirements: Python 3.12 and Node 24.

```powershell
# backend: terminal 1
cd backend
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\uvicorn app.main:app --reload --port 8000

# frontend: terminal 2
cd frontend
npm install
npm run dev          # http://localhost:5173 (proxies /api to :8000)
```

The database is created and migrated automatically at `data/jarvis.db` on first start.

**Single-port mode**: run `npm run build` in `frontend/`. The backend then serves the UI
itself at http://127.0.0.1:8000.

## 3. Tests

```powershell
cd backend
.venv\Scripts\pytest -q                 # 601 tests, OpenAI mocked, no network
.venv\Scripts\ruff check . ; .venv\Scripts\mypy app

# Live tests against the real OpenAI API (costs a fraction of a cent):
$env:JARVIS_LIVE_TESTS="1"; .venv\Scripts\pytest -m live -q

cd ..\frontend
npm run typecheck ; npm test ; npm run build
```

## Web search and the Security Lab

- **Web search** works as soon as `OPENAI_API_KEY` is set, using OpenAI's hosted web search
  (billed per search by OpenAI). To use Tavily or Brave instead, set `TAVILY_API_KEY` or
  `BRAVE_API_KEY`. With no provider configured, the tool is hidden from the model.
- **Security Lab** (the "Security lab" tab):
  1. Add your domain and publish the DNS TXT record it shows.
  2. Click *Check DNS*.
  3. Have the server operator add the domain to
     `JARVIS_SECURITY_ALLOWED_DOMAINS=["yourcompany.com"]` and restart.

  Ownership-gated port checks are then enabled for that domain. Email spoofing checks work for
  any domain, because they only read public DNS. Direct HTTP checks are off by default; see
  [the Security Lab policy](docs/SECURITY.md).

## 4. Run as in production (Docker)

**Free hosting:** to put Jarvis online on Oracle Cloud's Always Free server with HTTPS (one
command from this PC after a one-time console setup), see
[`docs/DEPLOY_ORACLE.md`](docs/DEPLOY_ORACLE.md).

Locally:

```powershell
# Sign-in uses built-in accounts unless you configure Firebase (docs/AUTH.md), or, for a
# single trusted team, set JARVIS_ACCESS_TOKEN to a long random value:
python -c "import secrets; print(secrets.token_urlsafe(32))"
docker compose up --build          # http://127.0.0.1:8000
```

With `JARVIS_ENV=production`, the app refuses to start without an OpenAI key or with
sign-in turned off (`JARVIS_AUTH_PROVIDER=none`). Firebase additionally needs its service
account, and an access token must be at least 24 characters.

## 5. Add a tool

1. Create a class in `backend/app/tools/builtin/` (or in any installed package):

   ```python
   class MyInput(ToolInput):
       city: str = Field(min_length=2, description="City name")

   class MyOutput(ToolOutput):
       answer: str

   class MyTool(Tool[MyInput, MyOutput]):
       name = "my_tool"
       description = "One clear sentence telling the model when to use this."
       input_model = MyInput
       output_model = MyOutput
       timeout_s = 10
       max_retries = 1          # retries only on TransientToolError

       async def run(self, args: MyInput, ctx: ToolContext) -> MyOutput: ...
   ```

2. Register it. A built-in tool goes in the `BUILTIN_TOOLS` list in
   `app/tools/builtin/__init__.py`. An external package instead declares an entry point in
   the `jarvis.tools` group, with no core changes.
3. Run `pytest`. The contract tests check the new tool automatically: the schema must match
   the validator, every field needs a description, unknown arguments are rejected, and the
   tool never runs when required arguments are missing.

## Agent engines

| | `langgraph` (default) | `native` |
|---|---|---|
| Loop | LangChain `create_agent` graph: `model ⇄ tools` | ~60-line async loop |
| Model client | `langchain_openai.ChatOpenAI` | OpenAI SDK directly |
| Guardrails | `JarvisGuardrails` middleware → `TurnGuard` → `ToolRegistry` | `TurnGuard` → `ToolRegistry` |
| Overhead | ~8 ms/turn, ~2.5 s import (done at startup) | ~2.5 ms/turn |

Both engines enforce the same validation, timeouts, retries, per-turn tool cap,
duplicate-call refusal, forced final answer and budgets. `tests/test_agent.py` runs every
behavioural test against both engines, and `tests/test_openai_http_contract.py` drives both
production clients against a mocked OpenAI HTTP API.

LangChain never validates or executes tool code itself. Tools are given to it as JSON schemas,
and `JarvisGuardrails.awrap_tool_call` routes every call through the Jarvis registry.

## Layout

```
backend/
  app/
    config.py          typed settings (env / .env), production guards
    main.py            app factory, middleware, static UI, migrations on start
    api.py             HTTP routes
    auth.py            Firebase ID-token verification, session checks, auth dependency
    accounts.py        built-in email + password accounts, sessions, admin CLI
    users.py           signed-in account profiles
    security.py        rate limiting, security headers (CSP), request IDs
    agent/             runner (persistence, budget, SSE contract), TurnGuard, prompts
      engines/         langgraph_engine.py (default), native.py (fallback)
      lc_adapter.py    exposes any LLMClient as a LangChain chat model
    tools/             tool contract, registry (validation/timeout/retry), built-ins
      netsafe.py       domain normalisation + SSRF guard
      search.py        web search providers + web_search tool
      builtin/         finance, business, security, utility, web tools
    security_lab.py    ownership verification, allowlist, tiers, rate limits, audit log
    tasks.py           task store shared by the agent tools and /api/tasks
    voice.py           speech-to-text / text-to-speech
    phone.py           phone line: hashed line keys, caller allowlist, Vapi request parsing
    phone_api.py       /phone/vapi/chat/completions (voice platform) and /api/phone settings
    db.py              models: conversations, messages, usage_records
  alembic/             migrations
  tests/
frontend/src/
  main.tsx             routes "/" -> landing, "/app" -> workspace (both lazy-loaded)
  landing/             Landing.tsx, Hero3D.tsx + ToolGlobe.tsx (three.js, lazy),
                       effects.tsx (tilt/flip cards, CSS-3D architecture stack, SVG pipeline,
                       typewriter, scroll progress), landing.css
  App.tsx, components/ChatView.tsx, TasksView.tsx, FinanceView.tsx, GrowthView.tsx,
  SecurityView.tsx, toolkit.tsx (shared calculator-card kit)
  lib/api.ts, lib/password.ts (client-side strength + k-anonymity hashing), styles.css
```
