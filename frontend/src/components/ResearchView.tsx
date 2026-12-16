import { useState, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";
import { parseInterviews, parseLines, parseList, parseProducts, parsePsm, samplePsmCsv } from "../lib/research";
import { Card, DataTable, Stat, axisProps, compact, fmt, tooltipProps } from "./toolkit";
import { ErrorLine, Findings, useTool, type Finding } from "./securityKit";
import { Bars, Insights, MiniField, Pill, TextForm, pct, type Tone } from "./bizKit";

// Research tab: seven live public-data tools and three offline research analysers.

const SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)"];
const countFmt = { ...tooltipProps, formatter: (v: unknown) => fmt(Number(v)) };
const pctFmt = { ...tooltipProps, formatter: (v: unknown) => `${fmt(Number(v), 1)}%` };

function Source({ children }: { children: ReactNode }) {
  return <p className="small muted research-source">{children}</p>;
}

function ExtLink({ href, children }: { href: string | null | undefined; children: ReactNode }) {
  if (!href || !/^https:\/\//.test(href)) return <>{children}</>;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer nofollow">
      {children}
    </a>
  );
}

/** Compact row of labelled inputs plus a submit button. */
function QueryForm({ onSubmit, busy, action, children }: { onSubmit: () => void; busy: boolean; action: string; children: ReactNode }) {
  return (
    <form
      className="stack-form"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      <div className="inline-fields">{children}</div>
      <div className="form-actions">
        <button className="btn primary" disabled={busy}>
          {busy ? "Researching…" : action}
        </button>
      </div>
    </form>
  );
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const signed = (n: number | null | undefined, digits = 0) => (n == null ? "—" : `${n > 0 ? "+" : ""}${fmt(n, digits)}%`);

// ================================================================== scholarly search
interface ScholarlyResult {
  total_results: number;
  papers: { title: string; year: number | null; authors: string[]; more_authors: number; venue: string | null; citations: number; url: string | null; open_access: boolean; topic: string | null; abstract_snippet: string | null }[];
  trend: { year: number; works: number; partial: boolean }[];
  five_year_cagr_pct: number | null;
  momentum: string;
  top_topics: { topic: string; works: number }[];
  open_access_share_pct: number | null;
  insights: string[];
}

function ScholarlyCard() {
  const [query, setQuery] = useState("retrieval augmented generation evaluation");
  const [sort, setSort] = useState("most_cited");
  const [from, setFrom] = useState("");
  const [oa, setOa] = useState("no");
  const { data, error, loading, run } = useTool<ScholarlyResult>("scholarly_search");
  return (
    <Card title="Scholarly research" subtitle="250M+ papers via OpenAlex: most-cited work, free full texts, publishing momentum and the main research topics.">
      <div>
        <QueryForm
          busy={loading}
          action="Search papers"
          onSubmit={() => {
            const args: Record<string, unknown> = { query, sort, open_access_only: oa === "yes", limit: 8 };
            if (from.trim()) args.year_from = Number(from);
            void run(args);
          }}
        >
          <MiniField id="sch-q" label="Topic or question" value={query} onChange={setQuery} />
          <MiniField id="sch-sort" label="Sort" value={sort} onChange={setSort} options={[["relevance", "Relevance"], ["most_cited", "Most cited"], ["newest", "Newest"]]} />
          <MiniField id="sch-from" label="From year" value={from} onChange={setFrom} placeholder="any" />
          <MiniField id="sch-oa" label="Free full text only" value={oa} onChange={setOa} options={[["no", "No"], ["yes", "Yes"]]} />
        </QueryForm>
        <ErrorLine error={error} />
      </div>
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Matching works" value={compact.format(data.total_results)} />
            <Stat label="5-year growth / yr" value={signed(data.five_year_cagr_pct, 1)} />
            <Stat label="Momentum" value={data.momentum} />
            <Stat label="Free full text (shown)" value={pct(data.open_access_share_pct)} />
          </div>
          {data.trend.length > 1 && (
            <figure className="chart">
              <figcaption className="small muted">Works published per year (current year is partial)</figcaption>
              <ResponsiveContainer width="100%" height={180}>
                <BarChart data={data.trend} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
                  <CartesianGrid vertical={false} stroke="var(--grid)" />
                  <XAxis dataKey="year" {...axisProps} />
                  <YAxis {...axisProps} width={54} tickFormatter={(v: number) => compact.format(v)} />
                  <Tooltip {...countFmt} cursor={{ fill: "var(--surface-sunken)" }} />
                  <Bar dataKey="works" name="Works" fill="var(--series-1)" radius={[4, 4, 0, 0]}>
                    {data.trend.map((t) => (
                      <Cell key={t.year} fillOpacity={t.partial ? 0.45 : 1} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
              <DataTable columns={["Year", "Works"]} rows={data.trend.map((t) => [`${t.year}${t.partial ? " (partial)" : ""}`, t.works])} />
            </figure>
          )}
          {data.top_topics.length > 0 && (
            <div className="chip-row">
              {data.top_topics.slice(0, 6).map((t) => (
                <Pill key={t.topic} tone="neutral">
                  {t.topic} · {compact.format(t.works)}
                </Pill>
              ))}
            </div>
          )}
          <ol className="paper-list">
            {data.papers.map((p, i) => (
              <li key={i}>
                <ExtLink href={p.url}>
                  <strong>{p.title}</strong>
                </ExtLink>
                <span className="small muted">
                  {" "}
                  {p.authors.join(", ")}
                  {p.more_authors > 0 && ` +${p.more_authors}`} · {p.venue ?? "—"} · {p.year ?? "—"}
                </span>
                <span className="small">
                  {fmt(p.citations)} citations {p.open_access && <Pill tone="good">free full text</Pill>}
                </span>
                {p.abstract_snippet && <span className="small muted abstract">{p.abstract_snippet}</span>}
              </li>
            ))}
          </ol>
          <Insights items={data.insights} />
          <Source>Source: OpenAlex. Titles and abstracts are third-party text.</Source>
        </div>
      )}
    </Card>
  );
}

// ================================================================= company financials
interface FinancialsResult {
  company: string;
  ticker: string | null;
  currency: string;
  fiscal_years: { fiscal_year: number; period_end: string; revenue: number | null; net_income: number | null; free_cash_flow: number | null; revenue_growth_pct: number | null; gross_margin_pct: number | null; operating_margin_pct: number | null; net_margin_pct: number | null; fcf_margin_pct: number | null; rnd_pct_of_revenue: number | null }[];
  revenue_cagr_pct: number | null;
  rule_of_40: number | null;
  alternatives: string[];
  insights: string[];
  filings_url: string;
}

function FinancialsCard() {
  const [company, setCompany] = useState("MSFT");
  const [years, setYears] = useState("5");
  const { data, error, loading, run } = useTool<FinancialsResult>("company_financials");
  const last = data?.fiscal_years[data.fiscal_years.length - 1];
  return (
    <Card title="Public company financials" subtitle="Benchmark any SEC-filing company from its annual XBRL filings: growth, margins, cash flow and Rule of 40.">
      <div>
        <QueryForm busy={loading} action="Get financials" onSubmit={() => void run({ company, years: Number(years) || 5 })}>
          <MiniField id="fin-co" label="Ticker or company" value={company} onChange={setCompany} />
          <MiniField id="fin-yrs" label="Years" value={years} onChange={setYears} options={[["3", "3"], ["5", "5"], ["8", "8"], ["10", "10"]]} />
        </QueryForm>
        <ErrorLine error={error} />
      </div>
      {data && last && (
        <div className="result">
          <h3 className="result-title">
            {data.company} {data.ticker && <span className="muted">({data.ticker})</span>}
          </h3>
          <div className="stats">
            <Stat label={`FY${last.fiscal_year} revenue`} value={last.revenue == null ? "—" : `${data.currency} ${compact.format(last.revenue)}`} />
            <Stat label="Revenue growth" value={signed(last.revenue_growth_pct, 1)} />
            <Stat label="Revenue CAGR" value={signed(data.revenue_cagr_pct, 1)} />
            <Stat label="Operating margin" value={pct(last.operating_margin_pct, 1)} />
            <Stat label="Rule of 40" value={data.rule_of_40 == null ? "—" : fmt(data.rule_of_40, 1)} tone={data.rule_of_40 == null ? undefined : data.rule_of_40 >= 40 ? "good" : "warn"} />
          </div>
          <figure className="chart">
            <figcaption className="small muted">Revenue by fiscal year ({data.currency})</figcaption>
            <ResponsiveContainer width="100%" height={190}>
              <BarChart data={data.fiscal_years} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--grid)" />
                <XAxis dataKey="fiscal_year" {...axisProps} tickFormatter={(y: number) => `FY${y}`} />
                <YAxis {...axisProps} width={60} tickFormatter={(v: number) => compact.format(v)} />
                <Tooltip {...countFmt} cursor={{ fill: "var(--surface-sunken)" }} />
                <Bar dataKey="revenue" name="Revenue" fill="var(--series-1)" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </figure>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  {["FY", "Growth", "Gross", "Operating", "Net", "FCF", "R&D"].map((h) => (
                    <th key={h} scope="col">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.fiscal_years.map((y) => (
                  <tr key={y.period_end}>
                    <td>FY{y.fiscal_year}</td>
                    <td>{signed(y.revenue_growth_pct, 1)}</td>
                    <td>{pct(y.gross_margin_pct, 1)}</td>
                    <td>{pct(y.operating_margin_pct, 1)}</td>
                    <td>{pct(y.net_margin_pct, 1)}</td>
                    <td>{pct(y.fcf_margin_pct, 1)}</td>
                    <td>{pct(y.rnd_pct_of_revenue, 1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Insights items={data.insights} />
          {data.alternatives.length > 0 && <p className="small muted">Did you mean: {data.alternatives.join("; ")}?</p>}
          <Source>
            Source: SEC EDGAR XBRL (margins as % of revenue). <ExtLink href={data.filings_url}>Annual filings</ExtLink>. Not investment advice.
          </Source>
        </div>
      )}
    </Card>
  );
}

// ================================================================ legal entity lookup
interface EntityResult {
  matches: { lei: string; legal_name: string; entity_status: string; registration_status: string; legal_form: string | null; legal_address: string; headquarters_address: string; created: string | null; next_renewal: string | null; match_score: number; gleif_url: string; jurisdiction: string | null }[];
  parents: { relation: string; lei: string | null; legal_name: string | null; country: string | null; exception_reason: string | null }[];
  checks: { check: string; status: "pass" | "info" | "warn" | "fail"; detail: string }[];
  risk_level: "low" | "medium" | "high";
}

const CHECK_SEV = { pass: "pass", info: "info", warn: "medium", fail: "high" } as const;

function EntityCard() {
  const [query, setQuery] = useState("Siemens AG");
  const [country, setCountry] = useState("DE");
  const { data, error, loading, run } = useTool<EntityResult>("legal_entity_lookup");
  const top = data?.matches[0];
  const findings: Finding[] = (data?.checks ?? []).map((c) => ({ check: c.check, severity: CHECK_SEV[c.status], detail: c.detail, recommendation: "" }));
  return (
    <Card title="Know your business (KYB)" subtitle="Verify a supplier, customer or partner in the global LEI register: legal status, addresses, parents and red flags.">
      <div>
        <QueryForm
          busy={loading}
          action="Verify entity"
          onSubmit={() => void run(country.trim() ? { query, country: country.trim(), limit: 3 } : { query, limit: 3 })}
        >
          <MiniField id="kyb-q" label="Legal name or LEI" value={query} onChange={setQuery} />
          <MiniField id="kyb-c" label="Country (ISO-2)" value={country} onChange={setCountry} placeholder="any" />
        </QueryForm>
        <ErrorLine error={error} />
      </div>
      {data && top && (
        <div className="result">
          <div className="verdict-row">
            <div className={`big-number ${data.risk_level === "low" ? "good" : data.risk_level === "medium" ? "warn" : "bad"}`}>
              <span>{top.legal_name}</span>
              <small>
                <Pill tone={data.risk_level === "low" ? "good" : data.risk_level === "medium" ? "warn" : "bad"}>{data.risk_level} risk</Pill> · LEI{" "}
                <ExtLink href={top.gleif_url}>
                  <code>{top.lei}</code>
                </ExtLink>
              </small>
            </div>
          </div>
          <dl className="kv">
            <div>
              <dt>Status</dt>
              <dd>
                {top.entity_status.toLowerCase()} · LEI {top.registration_status.toLowerCase()}
              </dd>
            </div>
            <div>
              <dt>Legal form</dt>
              <dd>{top.legal_form ?? "—"}</dd>
            </div>
            <div>
              <dt>Registered address</dt>
              <dd>{top.legal_address || "—"}</dd>
            </div>
            <div>
              <dt>Head office</dt>
              <dd>{top.headquarters_address || "—"}</dd>
            </div>
            <div>
              <dt>Incorporated</dt>
              <dd>{top.created ?? "—"}</dd>
            </div>
            {data.parents.map((p) => (
              <div key={p.relation}>
                <dt>{p.relation === "direct" ? "Direct parent" : "Ultimate parent"}</dt>
                <dd>{p.legal_name ? `${p.legal_name} (${p.country ?? "?"})` : `none reported: ${(p.exception_reason ?? "").replace(/_/g, " ").toLowerCase()}`}</dd>
              </div>
            ))}
          </dl>
          <Findings findings={findings} />
          {data.matches.length > 1 && (
            <p className="small muted">
              Other matches: {data.matches.slice(1).map((m) => `${m.legal_name} (${m.jurisdiction ?? "?"})`).join("; ")}
            </p>
          )}
          <Source>Source: GLEIF. Does not cover sanctions lists, adverse media or individual beneficial owners.</Source>
        </div>
      )}
    </Card>
  );
}

// =============================================================== open-source traction
interface TractionResult {
  repos: { repo: string; description: string | null; stars: number; stars_per_month: number; forks: number; license: string | null; archived: boolean; days_since_push: number | null; commits_last_12w: number | null; commit_momentum_pct: number | null; active_weeks_of_52: number | null; health_score: number; url: string }[];
  packages: { registry: "npm" | "pypi"; package: string; last_30d: number; growth_30d_pct: number | null; yoy_pct: number | null; url: string }[];
  errors: string[];
  insights: string[];
}

function TractionCard() {
  const [text, setText] = useState("langchain-ai/langgraph\nrun-llama/llama_index\npypi:langgraph\npypi:llama-index");
  const { data, error, loading, run } = useTool<TractionResult>("open_source_traction");
  return (
    <Card title="Open-source traction" subtitle="Developer-tool due diligence: GitHub community and commit momentum, maintenance health, npm and PyPI download trends.">
      <TextForm
        id="oss-list"
        label="One per line: owner/repo (or GitHub URL), npm:package or @scope/name, pypi:package"
        value={text}
        onChange={setText}
        rows={5}
        busy={loading}
        action="Measure traction"
        onSubmit={() => void run({ projects: parseLines(text).slice(0, 10) })}
      />
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          {data.repos.length > 0 && (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    {["Repository", "Stars", "Stars / mo", "Commits 12w", "Momentum", "Last push", "Health"].map((h) => (
                      <th key={h} scope="col">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.repos.map((r) => (
                    <tr key={r.repo}>
                      <td className="left">
                        <ExtLink href={r.url}>{r.repo}</ExtLink> {r.archived && <Pill tone="bad">archived</Pill>}
                        {!r.license && !r.archived && <Pill tone="warn">no license</Pill>}
                      </td>
                      <td>{compact.format(r.stars)}</td>
                      <td>{fmt(r.stars_per_month)}</td>
                      <td>{fmt(r.commits_last_12w)}</td>
                      <td>{signed(r.commit_momentum_pct)}</td>
                      <td>{r.days_since_push == null ? "—" : `${r.days_since_push}d ago`}</td>
                      <td>
                        <Pill tone={r.health_score >= 70 ? "good" : r.health_score >= 40 ? "warn" : "bad"}>{r.health_score}/100</Pill>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {data.packages.length > 0 && (
            <Bars
              label="Downloads in the last 30 days"
              items={data.packages.map((p) => ({
                key: `${p.registry}:${p.package}`,
                label: (
                  <>
                    {p.package} <span className="muted">({p.registry})</span>
                  </>
                ),
                value: p.last_30d,
                display: `${compact.format(p.last_30d)} · ${signed(p.growth_30d_pct)} m/m`,
              }))}
            />
          )}
          <Insights items={data.insights} />
          {data.errors.length > 0 && <p className="small field-error">{data.errors.join(" · ")}</p>}
          <Source>Sources: GitHub, npm, PyPI Stats. Stars and downloads signal attention, not usage.</Source>
        </div>
      )}
    </Card>
  );
}

// ================================================================== attention trends
interface AttentionResult {
  start_month: string;
  end_month: string;
  topics: { topic: string; article: string; url: string; series: { month: string; views: number }[]; last_3m_avg: number; yoy_pct: number | null; trend_pct_per_month: number; momentum: "rising" | "stable" | "declining"; share_of_attention_pct: number; seasonal_peak: string | null; seasonality_strength: number | null }[];
  not_found: string[];
  insights: string[];
}

function AttentionCard() {
  const [text, setText] = useState("Notion (productivity software)\nObsidian (software)\nEvernote");
  const [months, setMonths] = useState("24");
  const [lang, setLang] = useState("en");
  const [asked, setAsked] = useState<string[]>([]);
  const { data, error, loading, run } = useTool<AttentionResult>("attention_trends");
  // Colour follows the entity (input order), never its rank in the result.
  const colorOf = (topic: string) => SERIES[Math.max(0, asked.indexOf(topic)) % SERIES.length];
  const rows =
    data?.topics[0]?.series.map((s, i) => Object.fromEntries([["month", s.month], ...data.topics.map((t) => [t.topic, t.series[i]?.views ?? 0])])) ?? [];
  return (
    <Card title="Attention trends" subtitle="Compare public interest in up to 5 brands, products or categories with monthly Wikipedia pageviews: momentum, seasonality, share of attention.">
      <TextForm
        id="att-topics"
        label="Topics, one per line (Wikipedia article names work best)"
        value={text}
        onChange={setText}
        rows={5}
        mono={false}
        busy={loading}
        action="Compare interest"
        onSubmit={() => {
          const topics = parseLines(text).slice(0, 5);
          setAsked(topics);
          void run({ topics, months: Number(months) || 24, language: lang.trim() || "en" });
        }}
      >
        <MiniField id="att-m" label="Months" value={months} onChange={setMonths} options={[["12", "12"], ["24", "24"], ["36", "36"], ["60", "60"]]} />
        <MiniField id="att-l" label="Wikipedia language" value={lang} onChange={setLang} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <figure className="chart">
            <figcaption className="small muted">
              Monthly pageviews, {data.start_month} to {data.end_month}
            </figcaption>
            <ResponsiveContainer width="100%" height={240}>
              <LineChart data={rows} margin={{ top: 6, right: 12, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--grid)" />
                <XAxis dataKey="month" {...axisProps} minTickGap={24} />
                <YAxis {...axisProps} width={54} tickFormatter={(v: number) => compact.format(v)} />
                <Tooltip {...countFmt} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                {data.topics.map((t) => (
                  <Line key={t.topic} dataKey={t.topic} name={t.topic} stroke={colorOf(t.topic)} strokeWidth={2} dot={false} activeDot={{ r: 4 }} />
                ))}
              </LineChart>
            </ResponsiveContainer>
            <DataTable columns={["Month", ...data.topics.map((t) => t.topic)]} rows={rows.map((r) => [String(r.month), ...data.topics.map((t) => Number(r[t.topic]))])} />
          </figure>
          <ul className="theme-list">
            {data.topics.map((t) => (
              <li key={t.topic} className="small">
                <span className="swatch" style={{ background: colorOf(t.topic) }} aria-hidden="true" />
                <ExtLink href={t.url}>
                  <strong>{t.topic}</strong>
                </ExtLink>
                <Pill tone={t.momentum === "rising" ? "good" : t.momentum === "declining" ? "bad" : "neutral"}>{t.momentum}</Pill>
                <span>
                  {fmt(t.share_of_attention_pct, 1)}% share · {signed(t.trend_pct_per_month, 1)}/month · YoY {signed(t.yoy_pct)}
                  {t.seasonal_peak && t.seasonality_strength && t.seasonality_strength >= 1.25 ? ` · peaks in ${t.seasonal_peak}` : ""}
                </span>
              </li>
            ))}
          </ul>
          <Insights items={data.insights} />
          {data.not_found.length > 0 && <p className="small muted">No article found for: {data.not_found.join(", ")}</p>}
          <Source>Source: Wikimedia pageviews (human traffic). A proxy for curiosity, not purchase intent.</Source>
        </div>
      )}
    </Card>
  );
}

// ================================================================= country indicators
interface CountryResult {
  focus: string;
  countries: { code: string; name: string; population: number | null; gdp_per_capita_usd: number | null; gdp_growth_pct: number | null; inflation_pct: number | null; internet_users_pct: number | null; digital_population: number | null; data_year: string | null; score: number | null; rank: number | null; strengths: string[]; watch_outs: string[] }[];
  unknown_codes: string[];
  insights: string[];
}

function CountryCard() {
  const [codes, setCodes] = useState("IN, ID, BR, VN, NG");
  const [focus, setFocus] = useState("digital");
  const { data, error, loading, run } = useTool<CountryResult>("country_indicators");
  return (
    <Card title="Market-entry country scan" subtitle="Rank up to 8 countries on World Bank data: people online, income, growth, inflation and urbanisation.">
      <div>
        <QueryForm busy={loading} action="Compare countries" onSubmit={() => void run({ countries: parseList(codes).slice(0, 8), focus })}>
          <MiniField id="cty-c" label="ISO codes" value={codes} onChange={setCodes} />
          <MiniField id="cty-f" label="Focus" value={focus} onChange={setFocus} options={[["digital", "Digital / online"], ["consumer", "Consumer"], ["b2b", "B2B"]]} />
        </QueryForm>
        <ErrorLine error={error} />
      </div>
      {data && (
        <div className="result">
          {data.countries.some((c) => c.score != null) && (
            <Bars
              label="Attractiveness score"
              max={100}
              items={data.countries.map((c) => ({ key: c.code, label: `${c.rank ?? "–"}. ${c.name}`, value: c.score ?? 0, display: c.score == null ? "—" : `${fmt(c.score, 1)}` }))}
            />
          )}
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  {["Country", "Population", "Online", "GDP / person", "Growth", "Inflation", "Data year"].map((h) => (
                    <th key={h} scope="col">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.countries.map((c) => (
                  <tr key={c.code}>
                    <td className="left">{c.name}</td>
                    <td>{c.population == null ? "—" : compact.format(c.population)}</td>
                    <td>{c.digital_population == null ? "—" : compact.format(c.digital_population)}</td>
                    <td>{c.gdp_per_capita_usd == null ? "—" : `$${fmt(c.gdp_per_capita_usd)}`}</td>
                    <td>{signed(c.gdp_growth_pct, 1)}</td>
                    <td>{pct(c.inflation_pct, 1)}</td>
                    <td>{c.data_year ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Insights items={data.insights} />
          {data.unknown_codes.length > 0 && <p className="small field-error">No data for: {data.unknown_codes.join(", ")}</p>}
          <Source>Source: World Bank World Development Indicators, latest available year. Sizes a market; does not measure demand.</Source>
        </div>
      )}
    </Card>
  );
}

// ================================================================= app store research
interface AppResult {
  apps: { name: string; developer: string | null; rating: number | null; ratings_count: number; review_share_pct: number; price_label: string; last_updated: string | null; days_since_update: number | null; vulnerability: "low" | "medium" | "high"; vulnerability_reasons: string[]; url: string | null }[];
  leader: string;
  avg_rating: number | null;
  free_share_pct: number;
  stale_apps: number;
  concentration_top3_pct: number;
  insights: string[];
}

function AppStoreCard() {
  const [query, setQuery] = useState("habit tracker");
  const [country, setCountry] = useState("us");
  const [platform, setPlatform] = useState("iphone");
  const { data, error, loading, run } = useTool<AppResult>("app_store_research");
  return (
    <Card title="App Store competitors" subtitle="Who owns a mobile category: share of ratings, quality, update cadence and incumbents that look vulnerable.">
      <div>
        <QueryForm busy={loading} action="Research apps" onSubmit={() => void run({ query, country: country.trim() || "us", platform, limit: 10 })}>
          <MiniField id="app-q" label="Search term" value={query} onChange={setQuery} />
          <MiniField id="app-c" label="Store country" value={country} onChange={setCountry} />
          <MiniField id="app-p" label="Platform" value={platform} onChange={setPlatform} options={[["iphone", "iPhone"], ["ipad", "iPad"], ["mac", "Mac"]]} />
        </QueryForm>
        <ErrorLine error={error} />
      </div>
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Top 3 share of ratings" value={pct(data.concentration_top3_pct)} />
            <Stat label="Avg rating (weighted)" value={data.avg_rating == null ? "—" : fmt(data.avg_rating, 2)} />
            <Stat label="Not updated in a year" value={`${data.stale_apps} of ${data.apps.length}`} />
            <Stat label="Free to download" value={pct(data.free_share_pct)} />
          </div>
          <Bars
            label="Share of ratings"
            items={data.apps.map((a) => ({ key: a.name, label: a.name, value: a.review_share_pct, display: `${fmt(a.review_share_pct, 1)}%` }))}
          />
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  {["App", "Rating", "Ratings", "Price", "Updated", "Vulnerability"].map((h) => (
                    <th key={h} scope="col">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.apps.map((a) => (
                  <tr key={a.name}>
                    <td className="left">
                      <ExtLink href={a.url}>{a.name}</ExtLink>
                      <span className="small muted"> {a.developer}</span>
                    </td>
                    <td>{a.rating == null ? "—" : `★ ${fmt(a.rating, 1)}`}</td>
                    <td>{compact.format(a.ratings_count)}</td>
                    <td>{a.price_label}</td>
                    <td>{a.last_updated ?? "—"}</td>
                    <td title={a.vulnerability_reasons.join("; ")}>
                      <Pill tone={a.vulnerability === "high" ? "good" : a.vulnerability === "medium" ? "warn" : "neutral"}>{a.vulnerability}</Pill>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Insights items={data.insights} />
          <Source>Source: Apple iTunes Search API. A high vulnerability is an opening for you. Rating counts are not downloads.</Source>
        </div>
      )}
    </Card>
  );
}

// ============================================================= price sensitivity meter
interface PsmResult {
  currency: string;
  respondents: number;
  excluded_inconsistent: number;
  point_of_marginal_cheapness: number | null;
  optimal_price_point: number | null;
  indifference_price_point: number | null;
  point_of_marginal_expensiveness: number | null;
  acceptable_range: number[] | null;
  current_price_position: string | null;
  curves: { price: number; too_cheap_pct: number; cheap_pct: number; expensive_pct: number; too_expensive_pct: number }[];
  nms: { revenue_max_price: number; revenue_max_trial_pct: number; reach_max_price: number; profit_max_price: number | null; curve: { price: number; trial_pct: number; revenue_index: number }[] } | null;
  insights: string[];
}

function PsmCard() {
  const [csv, setCsv] = useState(samplePsmCsv);
  const [currency, setCurrency] = useState("USD");
  const [current, setCurrent] = useState("29");
  const [cost, setCost] = useState("4");
  const [local, setLocal] = useState<string | null>(null);
  const { data, error, loading, run } = useTool<PsmResult>("price_sensitivity_meter");
  const c = data?.currency ?? currency;
  const points: [string, number | null | undefined][] = data
    ? [
        ["PMC", data.point_of_marginal_cheapness],
        ["OPP", data.optimal_price_point],
        ["IPP", data.indifference_price_point],
        ["PME", data.point_of_marginal_expensiveness],
      ]
    : [];
  return (
    <Card title="Price sensitivity (Van Westendorp)" subtitle="From a 4-question pricing survey: the acceptable price range, optimal price points and, with purchase likelihoods, the revenue-maximising price.">
      <TextForm
        id="psm-csv"
        label="CSV per respondent: too_cheap, cheap, expensive, too_expensive [, buy_likelihood_cheap, buy_likelihood_expensive (0-100)]"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Find price range"
        onSubmit={() => {
          const { rows, skipped } = parsePsm(csv);
          if (rows.length < 5) {
            setLocal("Paste at least 5 respondents with four prices each.");
            return;
          }
          setLocal(skipped ? `${skipped} row(s) without four numeric prices were skipped.` : null);
          const args: Record<string, unknown> = { responses: rows.slice(0, 5000), currency: currency.trim().toUpperCase() || "USD" };
          if (current.trim() && Number.isFinite(Number(current))) args.current_price = Number(current);
          if (cost.trim() && Number.isFinite(Number(cost))) args.unit_cost = Number(cost);
          void run(args);
        }}
      >
        <MiniField id="psm-cur" label="Currency" value={currency} onChange={setCurrency} />
        <MiniField id="psm-now" label="Current price" value={current} onChange={setCurrent} placeholder="optional" />
        <MiniField id="psm-cost" label="Unit cost" value={cost} onChange={setCost} placeholder="optional" />
      </TextForm>
      <ErrorLine error={local ?? error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Acceptable range" value={data.acceptable_range ? `${c} ${fmt(data.acceptable_range[0], 2)}–${fmt(data.acceptable_range[1], 2)}` : "—"} />
            <Stat label="Optimal price point" value={data.optimal_price_point == null ? "—" : `${c} ${fmt(data.optimal_price_point, 2)}`} />
            <Stat label="Indifference point" value={data.indifference_price_point == null ? "—" : `${c} ${fmt(data.indifference_price_point, 2)}`} />
            {data.nms && <Stat label="Revenue-max price" value={`${c} ${fmt(data.nms.revenue_max_price, 2)}`} />}
          </div>
          {data.current_price_position && <p className="small">Your current price is <strong>{data.current_price_position}</strong>.</p>}
          <figure className="chart">
            <figcaption className="small muted">Share of respondents by price ({c}). Dashed = “too”; the shaded band is the acceptable range.</figcaption>
            <ResponsiveContainer width="100%" height={250}>
              <LineChart data={data.curves} margin={{ top: 14, right: 12, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--grid)" />
                <XAxis dataKey="price" type="number" domain={["dataMin", "dataMax"]} {...axisProps} tickFormatter={(v: number) => fmt(v, 0)} />
                <YAxis {...axisProps} width={40} domain={[0, 100]} tickFormatter={(v: number) => `${v}%`} />
                <Tooltip {...pctFmt} labelFormatter={(v: unknown) => `${c} ${fmt(Number(v), 2)}`} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                {data.acceptable_range && <ReferenceArea x1={data.acceptable_range[0]} x2={data.acceptable_range[1]} fill="var(--series-3)" fillOpacity={0.08} />}
                {points.map(([k, v], i) =>
                  v == null ? null : (
                    <ReferenceLine
                      key={k}
                      x={v}
                      stroke="var(--text-muted)"
                      strokeDasharray="3 3"
                      label={{ value: k, position: i % 2 ? "insideTopRight" : "top", fill: "var(--text-muted)", fontSize: 11 }}
                    />
                  ),
                )}
                <Line dataKey="too_cheap_pct" name="Too cheap" stroke="var(--series-1)" strokeDasharray="6 4" strokeWidth={2} dot={false} />
                <Line dataKey="cheap_pct" name="Cheap (bargain)" stroke="var(--series-1)" strokeWidth={2} dot={false} />
                <Line dataKey="expensive_pct" name="Expensive" stroke="var(--series-2)" strokeWidth={2} dot={false} />
                <Line dataKey="too_expensive_pct" name="Too expensive" stroke="var(--series-2)" strokeDasharray="6 4" strokeWidth={2} dot={false} />
              </LineChart>
            </ResponsiveContainer>
            <DataTable
              columns={["Price", "Too cheap %", "Cheap %", "Expensive %", "Too expensive %"]}
              rows={data.curves.map((p) => [fmt(p.price, 2), fmt(p.too_cheap_pct, 1), fmt(p.cheap_pct, 1), fmt(p.expensive_pct, 1), fmt(p.too_expensive_pct, 1)])}
            />
          </figure>
          {data.nms && (
            <figure className="chart">
              <figcaption className="small muted">Newton-Miller-Smith: stated trial (%) by price; revenue peaks at {c} {fmt(data.nms.revenue_max_price, 2)}</figcaption>
              <ResponsiveContainer width="100%" height={170}>
                <LineChart data={data.nms.curve} margin={{ top: 14, right: 12, bottom: 0, left: 0 }}>
                  <CartesianGrid vertical={false} stroke="var(--grid)" />
                  <XAxis dataKey="price" type="number" domain={["dataMin", "dataMax"]} {...axisProps} tickFormatter={(v: number) => fmt(v, 0)} />
                  <YAxis {...axisProps} width={40} tickFormatter={(v: number) => `${v}%`} />
                  <Tooltip {...pctFmt} labelFormatter={(v: unknown) => `${c} ${fmt(Number(v), 2)}`} />
                  <ReferenceLine x={data.nms.revenue_max_price} stroke="var(--text-muted)" strokeDasharray="3 3" label={{ value: "Revenue max", position: "top", fill: "var(--text-muted)", fontSize: 11 }} />
                  <Line dataKey="trial_pct" name="Stated trial" stroke="var(--series-3)" strokeWidth={2} dot={false} />
                </LineChart>
              </ResponsiveContainer>
            </figure>
          )}
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ============================================================== interview synthesizer
interface InterviewResult {
  participants: number;
  themes: { theme: string; participants: number; coverage_pct: number; kind: "pain" | "desire" | "workaround" | "mixed" | "neutral"; opportunity_score: number; quotes: { participant: string; text: string }[] }[];
  top_pains: { participant: string; text: string }[];
  top_desires: { participant: string; text: string }[];
  workarounds: { participant: string; text: string }[];
  wtp_signals: { participant: string; text: string }[];
  competitors: { name: string; participants: number; negative_mentions: number; positive_mentions: number }[];
  segments: { segment: string; participants: number; top_themes: string[] }[];
  saturation: { new_themes_per_interview: number[]; saturated: boolean; note: string };
  insights: string[];
}

const SAMPLE_INTERVIEWS = `## P1 | SMB
Month-end close is so frustrating. We reconcile invoices manually in a spreadsheet every week and it takes forever.
I wish the bank feed matched invoices automatically. We use QuickBooks but it is clunky for approvals.

## P2 | SMB
Invoice reconciliation is a headache, we always miss a few payments. Our spreadsheet is a mess.
I would pay $50 a month if it just matched payments to invoices.

## P3 | Enterprise
Approvals are slow because they live in email. Reconciling invoices across three entities is a nightmare.
QuickBooks can't handle multi-entity, so finance copy-pastes into Excel.

## P4 | Enterprise
We need audit trails for approvals. Bank feed errors are a constant headache for the auditors.
Ideally approvals and reconciliation would live in one place.

## P5 | SMB
Chasing late payments takes hours every week. I'd love automatic payment reminders.
Our budget for finance tools is about $100 a month.

## P6 | Enterprise
Approvals for purchase orders are stuck for days. We built a Zapier workaround but it breaks.
Xero was easier for bank feeds but we outgrew it.`;

const KIND_TONE: Record<string, Tone> = { pain: "bad", desire: "good", workaround: "warn", mixed: "neutral", neutral: "neutral" };

function QuoteList({ title, items }: { title: string; items: { participant: string; text: string }[] }) {
  if (!items.length) return null;
  return (
    <div>
      <h4 className="small">{title}</h4>
      <ul className="quote-list">
        {items.slice(0, 4).map((q, i) => (
          <li key={i} className="small">
            <q>{q.text}</q> <span className="muted">— {q.participant}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function InterviewCard() {
  const [text, setText] = useState(SAMPLE_INTERVIEWS);
  const [competitors, setCompetitors] = useState("QuickBooks, Xero, Excel");
  const [local, setLocal] = useState<string | null>(null);
  const { data, error, loading, run } = useTool<InterviewResult>("interview_synthesizer");
  return (
    <Card title="Customer interview synthesis" subtitle="Turn discovery-interview notes into ranked themes, pains, desires, workarounds and pricing signals, with a check on whether you have interviewed enough.">
      <TextForm
        id="int-notes"
        label='Notes; start each interview with a line like "## P1 | SMB" (segment optional)'
        value={text}
        onChange={setText}
        rows={10}
        mono={false}
        busy={loading}
        action="Synthesize"
        onSubmit={() => {
          const interviews = parseInterviews(text).slice(0, 60);
          if (!interviews.length) {
            setLocal("Paste at least one interview.");
            return;
          }
          setLocal(null);
          void run({ interviews, competitors: parseList(competitors).slice(0, 20), redact_pii: true });
        }}
      >
        <MiniField id="int-comp" label="Competitors / tools to track" value={competitors} onChange={setCompetitors} />
      </TextForm>
      <ErrorLine error={local ?? error} />
      {data && (
        <div className="result">
          <Bars
            label="Themes by opportunity score"
            max={10}
            items={data.themes.slice(0, 8).map((t) => ({
              key: t.theme,
              label: (
                <>
                  {t.theme} <Pill tone={KIND_TONE[t.kind]}>{t.kind}</Pill>
                </>
              ),
              value: t.opportunity_score,
              display: `${fmt(t.opportunity_score, 1)} · ${t.participants}/${data.participants} people`,
            }))}
          />
          <ul className="theme-list">
            {data.themes.slice(0, 3).map((t) => (
              <li key={t.theme} className="small">
                <strong>{t.theme}</strong>
                {t.quotes.map((q, i) => (
                  <q key={i}>
                    {q.text} <span className="muted">({q.participant})</span>
                  </q>
                ))}
              </li>
            ))}
          </ul>
          <div className="two-col">
            <QuoteList title="Top pains" items={data.top_pains} />
            <QuoteList title="Desired outcomes" items={data.top_desires} />
            <QuoteList title="Workarounds" items={data.workarounds} />
            <QuoteList title="Willingness to pay" items={data.wtp_signals} />
          </div>
          {data.competitors.length > 0 && (
            <p className="small">
              Mentioned alternatives:{" "}
              {data.competitors.map((c) => `${c.name} (${plural(c.participants, "person", "people")}, ${plural(c.negative_mentions, "complaint")})`).join(" · ")}
            </p>
          )}
          {data.segments.length > 0 && (
            <p className="small">
              {data.segments.map((s) => (
                <span key={s.segment} className="seg-summary">
                  <strong>{s.segment}</strong> ({s.participants}): {s.top_themes.join(", ") || "—"}
                </span>
              ))}
            </p>
          )}
          <div className="saturation" aria-label="New themes per interview">
            <span className="small muted">New themes per interview</span>
            <div className="sat-bars">
              {data.saturation.new_themes_per_interview.map((n, i) => (
                <span key={i} title={`Interview ${i + 1}: ${n} new`} style={{ height: `${8 + n * 10}px` }}>
                  {n}
                </span>
              ))}
            </div>
            <Pill tone={data.saturation.saturated ? "good" : "warn"}>{data.saturation.saturated ? "saturated" : "keep interviewing"}</Pill>
          </div>
          <Insights items={data.insights} />
          <Source>Keyword-based first pass: check the quotes before acting. Emails and phone numbers are masked.</Source>
        </div>
      )}
    </Card>
  );
}

// =============================================================== competitor landscape
interface LandscapeResult {
  price_label: string;
  median_price: number;
  products: { name: string; is_you: boolean; price: number; rating: number | null; feature_count: number; on_value_frontier: boolean; quadrant: string; nearest_competitor: string | null; similarity_pct: number | null; unique_features: string[]; missing_table_stakes: string[] }[];
  features: { feature: string; coverage_pct: number; products: string[]; category: string }[];
  candidates: { feature: string; offered_by: number; verdict: string }[];
  you: { name: string; price_percentile: number; feature_rank: number; gaps: string[]; advantages: string[]; closest_rival: string | null; moves: string[] } | null;
  insights: string[];
}

const SAMPLE_LANDSCAPE = `name,price,rating,is_you,features
Ledgerly,29,,yes,Invoicing;Bank feeds;Reports;AI categorisation;Approvals
BigBooks,60,4.2,,Invoicing;Bank feeds;Reports;Payroll;Inventory;Approvals;Multi-currency
CheapBooks,12,3.9,,Invoicing;Bank feeds;Reports
FlowFin,35,4.5,,Invoicing;Bank feeds;Reports;AI categorisation;Multi-currency
ProLedger,79,4.4,,Invoicing;Bank feeds;Reports;Payroll;Approvals;Multi-entity;Audit trail`;

const QUADRANT: Record<string, string> = { premium_leader: "Premium leader", value_leader: "Value leader", premium_niche: "Premium niche", budget_basic: "Budget / basic" };

function LandscapeCard() {
  const [csv, setCsv] = useState(SAMPLE_LANDSCAPE);
  const [cands, setCands] = useState("Multi-entity, Payment reminders, Payroll");
  const [local, setLocal] = useState<string | null>(null);
  const { data, error, loading, run } = useTool<LandscapeResult>("competitor_landscape");
  const names = data?.products.map((p) => p.name) ?? [];
  return (
    <Card title="Competitor landscape" subtitle="From prices and feature lists: table stakes, differentiators, white space, the price-value frontier and your next moves.">
      <TextForm
        id="land-csv"
        label='CSV: name, price, rating (optional), is_you ("yes" for your product), features (separated by ;)'
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Map landscape"
        onSubmit={() => {
          const { products, errors } = parseProducts(csv);
          if (errors.length || products.length < 2) {
            setLocal(errors[0] ?? "Add at least two products.");
            return;
          }
          setLocal(null);
          void run({ products: products.slice(0, 20), candidate_features: parseList(cands).slice(0, 30) });
        }}
      >
        <MiniField id="land-cand" label="Features you're considering" value={cands} onChange={setCands} />
      </TextForm>
      <ErrorLine error={local ?? error} />
      {data && (
        <div className="result">
          <figure className="chart">
            <figcaption className="small muted">Price ({data.price_label}) vs number of features. Your product is highlighted.</figcaption>
            <ResponsiveContainer width="100%" height={220}>
              <ScatterChart margin={{ top: 10, right: 16, bottom: 0, left: 0 }}>
                <CartesianGrid stroke="var(--grid)" />
                <XAxis dataKey="price" type="number" name="Price" {...axisProps} />
                <YAxis dataKey="feature_count" type="number" name="Features" allowDecimals={false} {...axisProps} width={36} />
                <ZAxis range={[90, 90]} />
                <Tooltip
                  {...tooltipProps}
                  formatter={(v: unknown) => fmt(Number(v), 2)}
                  labelFormatter={() => ""}
                  cursor={{ strokeDasharray: "3 3" }}
                />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Scatter name="Competitors" data={data.products.filter((p) => !p.is_you)} fill="var(--series-1)" />
                {data.products.some((p) => p.is_you) && <Scatter name="You" data={data.products.filter((p) => p.is_you)} fill="var(--series-2)" />}
              </ScatterChart>
            </ResponsiveContainer>
          </figure>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  {["Product", "Price", "Features", "Position", "Value frontier", "Nearest rival"].map((h) => (
                    <th key={h} scope="col">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.products.map((p) => (
                  <tr key={p.name} className={p.is_you ? "you-row" : undefined}>
                    <td className="left">
                      {p.name} {p.is_you && <Pill tone="neutral">you</Pill>}
                    </td>
                    <td>{fmt(p.price, 2)}</td>
                    <td>{p.feature_count}</td>
                    <td>{QUADRANT[p.quadrant] ?? p.quadrant}</td>
                    <td>{p.on_value_frontier ? <Pill tone="good">on frontier</Pill> : <Pill tone="warn">dominated</Pill>}</td>
                    <td>{p.nearest_competitor ? `${p.nearest_competitor} (${fmt(p.similarity_pct)}%)` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="table-scroll tall">
            <table className="matrix">
              <thead>
                <tr>
                  <th scope="col" className="left">
                    Feature
                  </th>
                  {names.map((n) => (
                    <th key={n} scope="col">
                      {n}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.features.map((f) => (
                  <tr key={f.feature}>
                    <th scope="row" className="left">
                      {f.feature} <span className="small muted">· {f.category.replace("_", " ")}</span>
                    </th>
                    {names.map((n) => (
                      <td key={n}>{f.products.includes(n) ? <span aria-label="has it">✓</span> : <span className="muted" aria-label="missing">·</span>}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.candidates.length > 0 && (
            <div className="chip-row">
              {data.candidates.map((c) => (
                <Pill key={c.feature} tone={c.verdict === "white_space" ? "good" : c.verdict === "table_stakes" ? "warn" : "neutral"}>
                  {c.feature}: {c.verdict.replace("_", " ")} ({c.offered_by})
                </Pill>
              ))}
            </div>
          )}
          {data.you && (
            <div>
              <h4 className="small">Moves for {data.you.name}</h4>
              <Insights items={data.you.moves} />
            </div>
          )}
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

export function ResearchView() {
  return (
    <section className="finance" aria-label="Research">
      <header className="page-head">
        <h1>Research</h1>
        <p className="muted">
          Market and competitor intelligence from public data (papers, SEC filings, the LEI register, GitHub, Wikipedia, the World Bank and the App Store), plus
          offline analysis of your own pricing surveys, interviews and competitor lists. Ask Jarvis in chat to combine them into a brief.
        </p>
      </header>
      <div className="card-grid">
        <ScholarlyCard />
        <FinancialsCard />
        <EntityCard />
        <TractionCard />
        <AttentionCard />
        <CountryCard />
        <AppStoreCard />
        <PsmCard />
        <InterviewCard />
        <LandscapeCard />
      </div>
    </section>
  );
}
