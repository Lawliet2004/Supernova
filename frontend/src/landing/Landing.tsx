import { useEffect, useRef, useState, type ReactNode } from "react";
import { Hero3D } from "./Hero3D";
import { ToolGlobe, type ToolCluster } from "./ToolGlobe";
import {
  ArchitectureStack,
  FlipCard,
  RotatingWords,
  ScrollProgress,
  TiltCard,
  VoicePipeline,
} from "./effects";
import {
  AnomalyScan,
  AutomationFlow,
  HeroChips,
  PhishXray,
  ToolCarousel3D,
  type CarouselItem,
} from "./effects2";
import { ForecastScape3D } from "./ForecastScape3D";
import { ThreatShield3D } from "./ThreatShield3D";
import { FunnelFlow3D } from "./FunnelFlow3D";
import {
  CarbonDrop,
  CohortWave,
  ContractScan,
  MarketRings,
  NpsGauge,
  PertSim,
} from "./effects3";
import "./landing.css";
import "./landing-v3.css";
import "./landing-v4.css";

const TOOL_COUNT = 88;
const ASK_ABOUT = [
  "cash runway",
  "which leads to call first",
  "next quarter's revenue",
  "accounts about to churn",
  "a phishing email",
  "a funding round",
  "an A/B test",
  "approval rules",
  "stock reorder points",
  "today's headlines",
  "look-alike domains",
  "a vendor contract",
  "build vs buy",
  "your carbon footprint",
];

const GREETINGS = [
  "Hello",
  "नमस्ते",
  "Hola",
  "こんにちは",
  "Bonjour",
  "হ্যালো",
  "مرحبا",
  "你好",
  "Olá",
  "Hallo",
  "Ciao",
  "Привет",
  "안녕하세요",
  "Merhaba",
  "Xin chào",
  "Sawubona",
];

const FEATURES: { title: string; body: string; icon: ReactNode }[] = [
  {
    title: "Talk in any language",
    body: "Push-to-talk voice in and spoken answers out. Jarvis replies in the language you use and switches when you do.",
    icon: <WaveIcon />,
  },
  {
    title: "A finance co-pilot that doesn't guess",
    body: "Runway, unit economics, forecasts, break-even and loans are computed by tested code, not by the language model.",
    icon: <ChartIcon />,
  },
  {
    title: "Market research with sources",
    body: "Papers, SEC financials, the LEI register, GitHub, Wikipedia attention, World Bank and App Store data, plus web search. Always cited; never treated as instructions.",
    icon: <GlobeIcon />,
  },
  {
    title: "Global operations",
    body: "Exchange rates, public holidays across countries and meeting slots that respect every time zone and daylight saving.",
    icon: <ClockIcon />,
  },
  {
    title: "Defensive security lab",
    body: "Email-spoofing checks, website hygiene and exposed-port audits for domains you prove you own. Fully audited.",
    icon: <ShieldIcon />,
  },
  {
    title: "Production guardrails",
    body: "Validated tool inputs, per-turn limits, daily budgets, rate limits, request IDs and structured logs out of the box.",
    icon: <GearIcon />,
  },
  {
    title: "Forecasts and machine learning",
    body: "Seasonal forecasts with intervals and backtests, anomaly detection, A/B tests, Monte Carlo risk and customer segments.",
    icon: <ForecastIcon />,
  },
  {
    title: "Automation that routes work",
    body: "Approval and routing rules, invoice and contract extraction with PII redaction, data-quality checks and schedules.",
    icon: <FlowIcon />,
  },
  {
    title: "Fraud and brand protection",
    body: "Spot invoice fraud and phishing in pasted emails, and find look-alike domains registered against your brand.",
    icon: <HookIcon />,
  },
  {
    title: "Sales and customer intelligence",
    body: "Lead scores with reasons, churn early warnings, cohort retention and LTV, NPS themes and a marketing budget that follows conversions.",
    icon: <FunnelIcon />,
  },
  {
    title: "Strategy and planning",
    body: "Weighted decision matrices, TAM/SAM/SOM, PERT project risk with Monte Carlo deadlines, and OKR scorecards that check pace.",
    icon: <CompassIcon />,
  },
  {
    title: "Leaner operations, compliance and ESG",
    body: "Staffing by Erlang C, working capital levers, SaaS spend audits, contract clause review and a Scope 1–3 carbon estimate.",
    icon: <LeafIcon />,
  },
];

// Mirrors the backend registry (88 tools). Grouped for people, not 1:1 with tool names.
const TOOL_GROUPS: ToolCluster[] = [
  {
    label: "Finance",
    tools: [
      "Cash runway",
      "Unit economics",
      "Revenue forecast",
      "Break-even",
      "Loan amortization",
      "NPV & IRR",
      "Hiring impact",
    ],
  },
  {
    label: "Growth",
    tools: [
      "SaaS metrics",
      "Pricing optimizer",
      "Pipeline forecast",
      "Funding round",
    ],
  },
  {
    label: "Forecasts & AI",
    tools: [
      "Time-series forecast",
      "Anomaly detection",
      "A/B test analyzer",
      "Monte Carlo cash",
      "Inventory optimizer",
      "Customer segments (RFM)",
    ],
  },
  {
    label: "Sales & customers",
    tools: [
      "Lead scoring",
      "Churn early warning",
      "Cohort retention & LTV",
      "Commission calculator",
      "NPS & feedback themes",
      "Marketing budget optimiser",
    ],
  },
  {
    label: "Strategy",
    tools: [
      "Decision matrix",
      "Market sizing (TAM/SAM/SOM)",
      "Project risk estimator",
      "OKR scorecard",
    ],
  },
  {
    label: "Ops, compliance & ESG",
    tools: [
      "Support staffing (Erlang C)",
      "Working capital",
      "SaaS spend audit",
      "Contract risk scanner",
      "Carbon footprint",
    ],
  },
  {
    label: "Finance ops",
    tools: [
      "Financial statements",
      "13-week cash flow",
      "Receivables & collections",
      "Budget vs actual",
      "Bank statement analyzer",
      "Price-volume-mix bridge",
    ],
  },
  {
    label: "People",
    tools: ["Pay bands & equity", "Attrition analyzer", "Recruiting funnel", "Shift scheduler"],
  },
  {
    label: "Supply chain",
    tools: ["Supplier scorecard", "ABC-XYZ inventory", "Delivery route optimizer"],
  },
  {
    label: "Product & governance",
    tools: [
      "Feature prioritizer (RICE)",
      "Support ticket triage",
      "Deal desk quote",
      "Privacy data map (GDPR / DPDP)",
      "Risk register",
      "Process mining",
      "Business health & investor update",
    ],
  },
  {
    label: "Automation",
    tools: [
      "Approval & routing rules",
      "Document extractor",
      "Data-quality profiler",
      "Cron schedules",
    ],
  },
  {
    label: "Operations",
    tools: [
      "Currency conversion",
      "Meeting planner",
      "Public holidays",
      "Business days",
      "Invoice builder",
      "Calculator",
      "World clock",
    ],
  },
  {
    label: "Productivity",
    tools: ["Create tasks", "List tasks", "Complete tasks"],
  },
  {
    label: "Research",
    tools: [
      "Web search & news",
      "Wikipedia",
      "Weather",
      "Scholarly papers",
      "Public company financials",
      "Legal entity (KYB) check",
      "Open-source traction",
      "Attention trends",
      "Country market scan",
      "App Store competitors",
      "Price sensitivity (Van Westendorp)",
      "Interview synthesis",
      "Competitor landscape",
    ],
  },
  {
    label: "Security",
    tools: [
      "Phishing analyzer",
      "Look-alike domains",
      "Posture assessment",
      "Cyber risk ROI",
      "Email security",
      "Website hygiene",
      "Port exposure",
      "JWT inspector",
      "Password breach check",
    ],
  },
];

const NEW_TOOLS: CarouselItem[] = [
  {
    title: "Scholarly search",
    body: "Most-cited papers, free full texts, field momentum",
    tag: "Research",
    glyph: "❡",
  },
  {
    title: "Company financials",
    body: "SEC filings: growth, margins, Rule of 40",
    tag: "Research",
    glyph: "▥",
  },
  {
    title: "KYB entity check",
    body: "LEI register, parents and red flags",
    tag: "Research",
    glyph: "⚖",
  },
  {
    title: "Open-source traction",
    body: "Stars, commit momentum, downloads",
    tag: "Research",
    glyph: "⑂",
  },
  {
    title: "Attention trends",
    body: "Interest over time, seasonality, share",
    tag: "Research",
    glyph: "∿",
  },
  {
    title: "Country scan",
    body: "Rank markets on World Bank data",
    tag: "Research",
    glyph: "◍",
  },
  {
    title: "App Store competitors",
    body: "Ratings share and vulnerable incumbents",
    tag: "Research",
    glyph: "▣",
  },
  {
    title: "Price sensitivity",
    body: "Van Westendorp range and revenue-max price",
    tag: "Research",
    glyph: "¤",
  },
  {
    title: "Interview synthesis",
    body: "Themes, pains and saturation from your notes",
    tag: "Research",
    glyph: "❝",
  },
  {
    title: "Competitor landscape",
    body: "Table stakes, white space, value frontier",
    tag: "Research",
    glyph: "⌖",
  },
  {
    title: "Lead scoring",
    body: "Fit × intent with reasons and a next step",
    tag: "Sales",
    glyph: "◎",
  },
  {
    title: "Decision matrix",
    body: "Weighted scores and how fragile the winner is",
    tag: "Strategy",
    glyph: "⊞",
  },
  {
    title: "Market sizing",
    body: "TAM · SAM · SOM, both ways",
    tag: "Strategy",
    glyph: "◉",
  },
  {
    title: "Contract scanner",
    body: "Risky clauses, flagged offline",
    tag: "Compliance",
    glyph: "§",
  },
  {
    title: "Carbon footprint",
    body: "Scope 1–3 estimate and levers",
    tag: "ESG",
    glyph: "❦",
  },
];

const USE_CASES = [
  {
    role: "Founders & CEOs",
    icon: "◆",
    points: [
      "Runway and hiring scenarios in seconds",
      "Funding-round dilution before the term sheet",
      "Board-deck reminders that actually fire",
    ],
  },
  {
    role: "Finance leads",
    icon: "▲",
    points: [
      "NPV, IRR and loan schedules on demand",
      "Multi-currency conversions at ECB rates",
      "Invoices with tax and terms, ready to print",
    ],
  },
  {
    role: "Sales & operations",
    icon: "●",
    points: [
      "Lead scores with a reason and a next step",
      "Churn warnings before the renewal date",
      "Commission payouts reps can check themselves",
    ],
  },
  {
    role: "IT & security",
    icon: "■",
    points: [
      "Phishing and invoice-fraud triage in seconds",
      "Look-alike domains registered against your brand",
      "Posture score and a CIS-mapped roadmap",
    ],
  },
  {
    role: "Data & analytics",
    icon: "◢",
    points: [
      "Seasonal forecasts with honest intervals",
      "Anomalies flagged before the month closes",
      "A/B tests and customer segments without a notebook",
    ],
  },
  {
    role: "Operations & procurement",
    icon: "⬢",
    points: [
      "Unused seats and duplicate SaaS found in minutes",
      "Risky contract clauses flagged before signing",
      "Reorder points and staffing that hit service levels",
    ],
  },
];

const FAQ = [
  {
    q: "Which AI model does Jarvis use?",
    a: "OpenAI models through a LangGraph agent. You bring your own API key, and the model can be changed in configuration.",
  },
  {
    q: "Are my passwords or tokens sent to the AI?",
    a: "No. The password and JWT checkers are not available to the AI at all. Passwords are hashed in your browser and only a 5-character hash prefix is used for the breach lookup.",
  },
  {
    q: "Can the security lab scan any website?",
    a: "No. Website and port checks only run on domains you have verified with a DNS record or file, and that the server operator has allowlisted. Every attempt is logged, and there are no exploit or attack features.",
  },
  {
    q: "Can Jarvis remember things for me?",
    a: "Yes. Ask it to remind you or track something and it adds a task to your Tasks tab, marked as added by Jarvis. It can list and complete tasks but cannot delete them.",
  },
  {
    q: "How are costs controlled?",
    a: "A daily token budget, per-turn tool limits and per-IP rate limits. Every request records token usage and an estimated cost.",
  },
  {
    q: "How trustworthy are the forecasts?",
    a: "Every forecast is fitted by tested code, backtested on your most recent periods and returned with a prediction interval, so you see the uncertainty, not just one number. Jarvis says which assumptions drive it.",
  },
  {
    q: "Does the phishing analyzer open links or attachments?",
    a: "No. It reads only the text you paste: headers, link targets and attachment names. Nothing is visited or executed, and the email is treated as untrusted data that can never instruct the assistant.",
  },
  {
    q: "Could the look-alike monitor help someone register a phishing domain?",
    a: "It only reports look-alike domains that are already registered, so you can block or take them down. Unregistered variants are never listed.",
  },
  {
    q: "Are the lead and churn scores machine-learning black boxes?",
    a: "No. They are transparent, tested scoring rules, and every score comes with the reasons behind it, so your team can see why a lead is hot or an account is at risk and adjust the rules.",
  },
  {
    q: "Is the contract scanner legal advice?",
    a: "No. It is an offline pattern review that flags clauses worth a second look, such as auto-renewals, uncapped indemnities and one-sided changes. The text is never sent to the AI model. Use a lawyer for anything material.",
  },
  {
    q: "Where does my data live?",
    a: "In your own database. Conversations can be deleted at any time, and logs never contain message text unless you explicitly enable it for debugging.",
  },
];

/** Adds .in to [data-reveal] elements as they scroll into view (2D entrance animations). */
function useReveal() {
  useEffect(() => {
    const els = Array.from(
      document.querySelectorAll<HTMLElement>("[data-reveal]"),
    );
    if (!("IntersectionObserver" in window)) {
      els.forEach((el) => el.classList.add("in"));
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (e.isIntersecting) {
            e.target.classList.add("in");
            io.unobserve(e.target);
          }
        }
      },
      { threshold: 0.15, rootMargin: "0px 0px -40px 0px" },
    );
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, []);
}

function CountUp({ to, suffix = "" }: { to: number; suffix?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [value, setValue] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const reduced = window.matchMedia?.(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    if (reduced || !("IntersectionObserver" in window)) {
      setValue(to);
      return;
    }
    let raf = 0;
    const io = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      io.disconnect();
      const start = performance.now();
      const tick = (now: number) => {
        const p = Math.min(1, (now - start) / 1200);
        setValue(Math.round(to * (1 - Math.pow(1 - p, 3))));
        if (p < 1) raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    });
    io.observe(el);
    return () => {
      io.disconnect();
      cancelAnimationFrame(raf);
    };
  }, [to]);
  return (
    <span ref={ref}>
      {value}
      {suffix}
    </span>
  );
}

export default function Landing() {
  useReveal();
  useEffect(() => {
    document.title = "Jarvis: the voice AI co-pilot for your business";
  }, []);

  return (
    <div className="landing">
      <ScrollProgress />
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header className="l-nav">
        <a className="l-brand" href="/">
          <span className="logo" aria-hidden="true" />
          Jarvis
        </a>
        <nav aria-label="Sections">
          <a href="#features">Features</a>
          <a href="#sales">Sales</a>
          <a href="#strategy">Strategy</a>
          <a href="#ai">Forecasts & AI</a>
          <a href="#automation">Automation</a>
          <a href="#cyber">Cyber</a>
          <a href="#tools">Tools</a>
          <a href="#faq">FAQ</a>
        </nav>
        <div className="l-nav-actions">
          <a className="btn ghost" href="/app">
            Sign in
          </a>
          <a className="btn primary" href="/app">
            Open the workspace
          </a>
        </div>
      </header>

      <main id="main">
        {/* ------------------------------------------------------------- hero */}
        <section className="hero">
          <div className="hero-copy">
            <span className="eyebrow">
              <span className="bars" aria-hidden="true">
                <i />
                <i />
                <i />
                <i />
                <i />
              </span>
              Voice-first AI for small businesses
            </span>
            <h1>
              Your business co&#8209;pilot that{" "}
              <span className="grad">listens, reasons and acts</span>.
            </h1>
            <p className="lede">
              Ask Jarvis anything, by voice or text, in your own language. It
              runs the numbers, researches the web with sources, plans across
              time zones and checks your security posture, all behind
              production-grade guardrails.
            </p>
            <p className="ask-line">
              Ask it about <RotatingWords words={ASK_ABOUT} />
            </p>
            <div className="cta-row">
              <a className="btn primary lg" href="/app">
                Open the demo workspace
              </a>
              <a className="btn lg ghost" href="#tools">
                See all {TOOL_COUNT} tools
              </a>
            </div>
            <dl className="hero-stats">
              <div>
                <dt>Built-in tools</dt>
                <dd>
                  <CountUp to={TOOL_COUNT} />
                </dd>
              </div>
              <div>
                <dt>Automated tests</dt>
                <dd>
                  <CountUp to={780} suffix="+" />
                </dd>
              </div>
              <div>
                <dt>Guessed numbers</dt>
                <dd>0</dd>
              </div>
            </dl>
          </div>
          <div className="hero-visual">
            <Hero3D />
            <HeroChips />
          </div>
        </section>

        {/* ---------------------------------------------------------- ticker */}
        <div className="ticker" aria-label="Works in many languages">
          <div className="ticker-track" aria-hidden="true">
            {[...GREETINGS, ...GREETINGS].map((g, i) => (
              <span key={i}>{g}</span>
            ))}
          </div>
          <span className="sr-only">{GREETINGS.join(", ")}</span>
        </div>

        {/* -------------------------------------------------------- features */}
        <section id="features" className="l-section">
          <header className="l-head" data-reveal>
            <h2>Everything an operator needs, in one conversation</h2>
            <p>
              Jarvis combines a LangGraph agent with deterministic tools you can
              trust.
            </p>
          </header>
          <div className="feature-grid">
            {FEATURES.map((f, i) => (
              <TiltCard
                className="feature"
                key={f.title}
                style={{ transitionDelay: `${i * 70}ms` }}
              >
                <div className="f-icon">{f.icon}</div>
                <h3>{f.title}</h3>
                <p>{f.body}</p>
              </TiltCard>
            ))}
          </div>
        </section>

        {/* ------------------------------------------------------ how it works */}
        <section id="how" className="l-section">
          <header className="l-head" data-reveal>
            <h2>How it works</h2>
            <p>Every answer follows the same audited path.</p>
          </header>
          <ol className="steps" data-reveal>
            <li>
              <span className="step-n">1</span>
              <h3>You ask</h3>
              <p>
                Speak or type in any language. Talking interrupts Jarvis
                mid-sentence, just like a person.
              </p>
            </li>
            <li>
              <span className="step-n">2</span>
              <h3>Jarvis plans and calls tools</h3>
              <p>
                A LangGraph agent picks tools. Every argument is validated, and
                missing facts are asked for, never invented.
              </p>
            </li>
            <li>
              <span className="step-n">3</span>
              <h3>You get an answer you can check</h3>
              <p>
                Numbers come from code, facts come with sources, and voice
                replies stream back as audio.
              </p>
            </li>
          </ol>
          <VoicePipeline />
        </section>

        {/* -------------------------------------------------- architecture (CSS 3D) */}
        <section id="architecture" className="l-section">
          <header className="l-head" data-reveal>
            <h2>Built in layers you can trust</h2>
            <p>
              Each layer has one job, and the agent can only reach tools through
              the guardrails.
            </p>
          </header>
          <ArchitectureStack />
        </section>

        {/* --------------------------------------------------------- demo */}
        <section className="l-section demo">
          <div className="demo-chat" data-reveal>
            <div className="bubble-u">
              We have $420k, $38k revenue and $71k costs a month. Runway?
            </div>
            <div className="tool-pill">
              <span className="dot" /> Cash runway
            </div>
            <div className="bubble-a typing-text">
              About <strong>12.7 months</strong> at today&apos;s burn of
              $33,000. With 6% monthly revenue growth you break even in month 14
              and never run out.
            </div>
          </div>
          <figure
            className="demo-chart"
            data-reveal
            aria-label="Illustrative projected cash balance"
          >
            <svg viewBox="0 0 400 200" role="img">
              <title>
                Projected cash balance dips, then recovers after breakeven
              </title>
              <defs>
                <linearGradient id="areaFill" x1="0" x2="0" y1="0" y2="1">
                  <stop
                    offset="0%"
                    stopColor="var(--l-accent)"
                    stopOpacity="0.35"
                  />
                  <stop
                    offset="100%"
                    stopColor="var(--l-accent)"
                    stopOpacity="0"
                  />
                </linearGradient>
              </defs>
              {[40, 80, 120, 160].map((y) => (
                <line key={y} x1="0" x2="400" y1={y} y2={y} className="grid" />
              ))}
              <path
                className="area"
                d="M0,40 C80,70 140,120 200,128 C260,134 320,110 400,60 L400,200 L0,200 Z"
              />
              <path
                className="line"
                d="M0,40 C80,70 140,120 200,128 C260,134 320,110 400,60"
              />
              <circle className="pt" cx="200" cy="128" r="5" />
            </svg>
            <figcaption>Breakeven in month 14 (illustrative)</figcaption>
          </figure>
        </section>

        {/* ---------------------------------------------------- what's new (CSS 3D) */}
        <section id="new" className="l-section">
          <header className="l-head" data-reveal>
            <span className="kicker">New</span>
            <h2>10 new research tools, from evidence to positioning</h2>
            <p>
              Papers, public comps, due diligence, demand signals and pricing
              research, alongside the sales and strategy tools. Hover to pause
              the carousel.
            </p>
          </header>
          <ToolCarousel3D items={NEW_TOOLS} />
        </section>

        {/* ------------------------------------------------------- sales (3D) */}
        <section id="sales" className="l-section split">
          <div className="split-copy" data-reveal>
            <span className="kicker">Sales & customers</span>
            <h2>Know which deals to chase and which customers to save</h2>
            <p className="muted">
              Paste a CRM export and Jarvis scores every lead on fit and intent,
              ranks accounts by churn risk with a playbook for each, and shows
              where your next marketing dollar buys the cheapest customer.
            </p>
            <ul className="mini-list">
              <li>
                <b>Lead scoring</b> with the reasons behind every grade and a
                next step
              </li>
              <li>
                <b>Churn early warning</b> from usage drops, unused seats,
                tickets and failed payments
              </li>
              <li>
                <b>Cohorts, NPS and commissions</b> that finance and sales both
                trust
              </li>
            </ul>
          </div>
          <div className="split-visual" data-reveal>
            <FunnelFlow3D />
          </div>
        </section>
        <section className="l-section fx-row">
          <CohortWave />
          <NpsGauge />
        </section>

        {/* ---------------------------------------------------- strategy & ops (2D) */}
        <section id="strategy" className="l-section">
          <header className="l-head" data-reveal>
            <span className="kicker">Strategy & operations</span>
            <h2>Plan with ranges, not wishful single numbers</h2>
            <p>
              Size the market both ways, simulate the project 3,000 times before
              promising a date, and see what your costs, contracts and emissions
              really look like.
            </p>
          </header>
          <div className="fx-row three">
            <PertSim />
            <MarketRings />
            <CarbonDrop />
          </div>
          <div className="fx-row strat-second">
            <ContractScan />
            <div className="auto-cards two">
              {[
                {
                  t: "Decision matrix",
                  d: "Weighted scores for build-vs-buy or vendor picks, plus the weight change that would flip the winner.",
                },
                {
                  t: "OKR scorecard",
                  d: "0–1 scores, “lower is better” targets and a pace check against time elapsed.",
                },
                {
                  t: "SaaS spend audit",
                  d: "Unused seats, duplicate tools and annual-billing savings, with renewals coming up.",
                },
                {
                  t: "Staffing & cash cycle",
                  d: "Erlang C agents per hour and the cash each day of DSO, DIO or DPO releases.",
                },
              ].map((c, i) => (
                <TiltCard
                  className="auto-card"
                  key={c.t}
                  style={{ transitionDelay: `${i * 70}ms` }}
                >
                  <h3>{c.t}</h3>
                  <p>{c.d}</p>
                </TiltCard>
              ))}
            </div>
          </div>
        </section>

        {/* ------------------------------------------------- forecasts & AI (3D) */}
        <section id="ai" className="l-section split">
          <div className="split-copy" data-reveal>
            <span className="kicker">Forecasts & AI</span>
            <h2>See next quarter before it happens</h2>
            <p className="muted">
              Paste a revenue history and Jarvis fits a seasonal model,
              backtests it on your latest months and returns a forecast with an
              honest interval. The same engine flags anomalies, reads A/B tests
              and stress-tests your cash plan.
            </p>
            <ul className="mini-list">
              <li>
                <b>Holt-Winters forecasting</b> picked by backtest error, not by
                guesswork
              </li>
              <li>
                <b>Monte Carlo</b> turns uncertain growth into a single cash-out
                probability
              </li>
              <li>
                <b>RFM segments</b> tell you who to reward, who to win back and
                who to let go
              </li>
            </ul>
          </div>
          <div className="split-visual" data-reveal>
            <ForecastScape3D />
          </div>
        </section>
        <section className="l-section ai-row">
          <AnomalyScan />
          <div
            className="ab-card"
            data-reveal
            aria-label="A/B test illustration: variant B converts 16% better with 99% probability"
          >
            <div className="ab-head">
              <span>A/B test · checkout button</span>
              <span className="ab-sig">Significant</span>
            </div>
            <div className="ab-bars" aria-hidden="true">
              <div>
                <span className="ab-l">A</span>
                <span className="ab-bar a" />
                <span className="ab-v">4.5%</span>
              </div>
              <div>
                <span className="ab-l">B</span>
                <span className="ab-bar b" />
                <span className="ab-v">5.2%</span>
              </div>
            </div>
            <svg viewBox="0 0 300 90" className="ab-curves" aria-hidden="true">
              <path
                className="ca"
                d="M0 88 C60 88, 80 10, 110 10 S160 88, 220 88"
              />
              <path
                className="cb"
                d="M40 88 C100 88, 120 14, 150 14 S200 88, 300 88"
              />
            </svg>
            <p className="small muted">
              P(B beats A) 99.1% · lift +16% · p = 0.004
            </p>
          </div>
        </section>

        {/* ------------------------------------------------------ automation (2D) */}
        <section id="automation" className="l-section">
          <header className="l-head" data-reveal>
            <span className="kicker">Automation</span>
            <h2>From inbox to approved, without the copy-paste</h2>
            <p>
              Extract the fields, mask the personal data, apply your rules and
              route the work. Every step is a tested tool you can read.
            </p>
          </header>
          <AutomationFlow />
          <div className="auto-cards">
            {[
              {
                t: "Approval rules",
                d: "Readable if-this-then-that rules route expenses, leads and tickets. First match wins.",
              },
              {
                t: "PII redaction",
                d: "Emails, phones, IBANs and card numbers masked before a document leaves the team.",
              },
              {
                t: "Data-quality score",
                d: "Duplicates, mixed dates and outliers caught before the CSV hits your CRM.",
              },
              {
                t: "Schedules in plain English",
                d: "“At 09:00, Monday to Friday”: cron made readable, daylight-saving aware.",
              },
            ].map((c, i) => (
              <TiltCard
                className="auto-card"
                key={c.t}
                style={{ transitionDelay: `${i * 70}ms` }}
              >
                <h3>{c.t}</h3>
                <p>{c.d}</p>
              </TiltCard>
            ))}
          </div>
        </section>

        {/* --------------------------------------------------------- tools */}
        <section id="tools" className="l-section">
          <header className="l-head" data-reveal>
            <h2>{TOOL_COUNT} tools, one assistant</h2>
            <p>
              Each tool has a strict schema, a timeout and tests that prove it
              never runs on missing arguments. Drag the constellation to
              explore.
            </p>
          </header>
          <div className="globe-wrap" data-reveal>
            <ToolGlobe clusters={TOOL_GROUPS} />
          </div>
          <div className="marquee2" aria-hidden="true">
            <div className="m-row">
              {[
                ...TOOL_GROUPS.flatMap((g) => g.tools),
                ...TOOL_GROUPS.flatMap((g) => g.tools),
              ].map((t, i) => (
                <span key={i}>{t}</span>
              ))}
            </div>
            <div className="m-row reverse">
              {[
                ...TOOL_GROUPS.flatMap((g) => g.tools).reverse(),
                ...TOOL_GROUPS.flatMap((g) => g.tools).reverse(),
              ].map((t, i) => (
                <span key={i}>{t}</span>
              ))}
            </div>
          </div>
          <div className="tool-groups">
            {TOOL_GROUPS.map((g) => (
              <div className="tool-group" key={g.label} data-reveal>
                <h3>{g.label}</h3>
                <ul>
                  {g.tools.map((t) => (
                    <li key={t}>{t}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </section>

        {/* ------------------------------------------------------ use cases */}
        <section id="usecases" className="l-section">
          <header className="l-head" data-reveal>
            <h2>One assistant, every seat at the table</h2>
            <p>Hover or tap a card to see what Jarvis does for each role.</p>
          </header>
          <div className="flip-grid">
            {USE_CASES.map((u) => (
              <FlipCard
                key={u.role}
                front={u.role}
                icon={u.icon}
                back={
                  <ul>
                    {u.points.map((p) => (
                      <li key={p}>{p}</li>
                    ))}
                  </ul>
                }
              />
            ))}
          </div>
        </section>

        {/* ---------------------------------------------------------- cyber (3D) */}
        <section id="cyber" className="l-section split reverse">
          <div className="split-visual" data-reveal>
            <ThreatShield3D />
          </div>
          <div className="split-copy" data-reveal>
            <span className="kicker">Cyber defence for the business</span>
            <h2>Stop invoice fraud before anyone pays it</h2>
            <p className="muted">
              Most small-business losses start with one convincing email. Paste
              it into Jarvis and get a verdict in seconds, then check who has
              registered look-alikes of your domain and put a money figure on
              your remaining risk.
            </p>
            <ul className="mini-list">
              <li>
                <b>Phishing &amp; BEC analyzer</b> reads headers, links and
                attachments, offline
              </li>
              <li>
                <b>Look-alike monitor</b> lists registered twins of your domain
                that can send email
              </li>
              <li>
                <b>Posture score &amp; ROSI</b> turn security into a board-ready
                budget case
              </li>
            </ul>
          </div>
        </section>
        <section className="l-section">
          <PhishXray />
        </section>

        {/* ------------------------------------------------------- security */}
        <section id="security" className="l-section sec">
          <div className="radar" aria-hidden="true" data-reveal>
            <div className="sweep" />
            <svg viewBox="0 0 200 200">
              <circle cx="100" cy="100" r="90" />
              <circle cx="100" cy="100" r="60" />
              <circle cx="100" cy="100" r="30" />
              <path
                d="M100 52 L136 66 V98 C136 122 120 140 100 148 C80 140 64 122 64 98 V66 Z"
                className="shield"
              />
              <path d="M84 100 L96 112 L118 88" className="check" />
            </svg>
          </div>
          <div data-reveal>
            <h2>Defensive by design</h2>
            <ul className="checks">
              <li>
                Website and port checks run only on domains you prove you own
                (DNS TXT or a well-known file).
              </li>
              <li>
                The server operator must also allowlist each domain, and port
                checks need an explicit confirmation.
              </li>
              <li>
                Every attempt, allowed or denied, is written to an audit log
                with minimised IP data.
              </li>
              <li>
                No exploits, brute-forcing or denial-of-service features. Ever.
              </li>
              <li>Passwords and tokens are never sent to the AI model.</li>
            </ul>
          </div>
        </section>

        {/* ------------------------------------------------------------ faq */}
        <section id="faq" className="l-section faq">
          <header className="l-head" data-reveal>
            <h2>Questions</h2>
          </header>
          {FAQ.map((f) => (
            <details key={f.q} data-reveal>
              <summary>{f.q}</summary>
              <p>{f.a}</p>
            </details>
          ))}
        </section>

        {/* ------------------------------------------------------------ cta */}
        <section className="final-cta" data-reveal>
          <h2>Put a co-pilot on your team today</h2>
          <p>
            Open the demo workspace. The Finance, Forecasts, Automation and
            Security tools work even before you add an API key.
          </p>
          <a className="btn primary lg" href="/app">
            Open the workspace
          </a>
        </section>
      </main>

      <footer className="l-footer">
        <span>© {new Date().getFullYear()} Jarvis</span>
        <span className="muted">
          Not financial, legal or tax advice. Security tools are for systems you
          own.
        </span>
      </footer>
    </div>
  );
}

/* ------------------------------------------------------------ 2D animated icons */
function WaveIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-wave" aria-hidden="true">
      {[8, 16, 24, 32, 40].map((x, i) => (
        <rect
          key={x}
          x={x - 2}
          y="12"
          width="4"
          height="24"
          rx="2"
          style={{ animationDelay: `${i * 0.12}s` }}
        />
      ))}
    </svg>
  );
}
function ChartIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-chart" aria-hidden="true">
      <path d="M6 38 L18 26 L26 32 L42 12" />
      <circle cx="42" cy="12" r="3" />
    </svg>
  );
}
function GlobeIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-globe" aria-hidden="true">
      <circle cx="24" cy="24" r="16" />
      <ellipse className="spin" cx="24" cy="24" rx="7" ry="16" />
      <path d="M8 24 H40 M11 16 H37 M11 32 H37" />
    </svg>
  );
}
function ClockIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-clock" aria-hidden="true">
      <circle cx="24" cy="24" r="16" />
      <path className="hand" d="M24 24 V13" />
      <path d="M24 24 L31 28" />
    </svg>
  );
}
function ShieldIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-shield" aria-hidden="true">
      <path d="M24 6 L38 11 V23 C38 32 32 39 24 42 C16 39 10 32 10 23 V11 Z" />
      <path className="tick" d="M17 24 L22 29 L31 19" />
    </svg>
  );
}
function ForecastIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-forecast" aria-hidden="true">
      <path className="band" d="M26 22 L42 10 L42 26 L26 30 Z" />
      <path className="hist" d="M6 36 L12 30 L18 33 L26 26" />
      <path className="fut" d="M26 26 L34 20 L42 18" />
      <circle cx="26" cy="26" r="2.5" />
    </svg>
  );
}
function FlowIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-flow" aria-hidden="true">
      <path d="M10 24 H22 M22 24 C30 24, 30 12, 38 12 M22 24 H38 M22 24 C30 24, 30 36, 38 36" />
      <circle cx="10" cy="24" r="4" />
      <circle className="p p1" cx="38" cy="12" r="3.5" />
      <circle className="p p2" cx="38" cy="24" r="3.5" />
      <circle className="p p3" cx="38" cy="36" r="3.5" />
    </svg>
  );
}
function HookIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-hook" aria-hidden="true">
      <rect x="6" y="12" width="30" height="22" rx="3" />
      <path d="M6 14 L21 25 L36 14" />
      <g className="alert">
        <circle cx="36" cy="32" r="8" />
        <path d="M36 28 V33 M36 36 V36.5" />
      </g>
    </svg>
  );
}
function FunnelIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-funnel" aria-hidden="true">
      <path d="M6 10 H42 L28 26 V38 L20 42 V26 Z" />
      <circle className="d d1" cx="18" cy="6" r="2" />
      <circle className="d d2" cx="26" cy="6" r="2" />
      <circle className="d d3" cx="32" cy="6" r="2" />
    </svg>
  );
}
function CompassIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-compass" aria-hidden="true">
      <circle cx="24" cy="24" r="17" />
      <g className="needle">
        <path className="n" d="M24 11 L28 24 L20 24 Z" />
        <path d="M24 37 L28 24 L20 24 Z" />
      </g>
    </svg>
  );
}
function LeafIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-leaf" aria-hidden="true">
      <g className="leaf">
        <path d="M10 38 C10 18, 24 8, 40 8 C40 26, 30 38, 10 38 Z" />
        <path d="M10 38 L30 18" />
      </g>
    </svg>
  );
}
function GearIcon() {
  return (
    <svg viewBox="0 0 48 48" className="i-gear" aria-hidden="true">
      <g className="spin">
        <circle cx="24" cy="24" r="7" />
        {Array.from({ length: 8 }, (_, i) => (
          <rect
            key={i}
            x="22"
            y="6"
            width="4"
            height="7"
            rx="1.5"
            transform={`rotate(${i * 45} 24 24)`}
          />
        ))}
      </g>
    </svg>
  );
}
