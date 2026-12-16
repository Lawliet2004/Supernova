import { useState, type ChangeEvent } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ApiError, runTool } from "../lib/api";
import { Card, DataTable, Stat, axisProps, compact, fmt, money, tooltipProps, useToolForm } from "./toolkit";

// ------------------------------------------------------------------ SaaS metrics
interface SaasResult {
  ending_mrr: number;
  net_new_mrr: number;
  mrr_growth_pct: number;
  gross_revenue_retention_pct: number;
  net_revenue_retention_pct: number;
  annualized_nrr_pct: number;
  quick_ratio: number | null;
  logo_churn_pct: number | null;
  arr: number;
  insights: string[];
}

function SaasCard() {
  const { form, result } = useToolForm<SaasResult>("saas_metrics", [
    { name: "starting_mrr", label: "Starting MRR", initial: 84000 },
    { name: "new_mrr", label: "New MRR", initial: 9200 },
    { name: "expansion_mrr", label: "Expansion MRR", initial: 3100 },
    { name: "contraction_mrr", label: "Contraction MRR", initial: 900 },
    { name: "churned_mrr", label: "Churned MRR", initial: 2600 },
  ]);
  const q = result?.quick_ratio;
  return (
    <Card title="SaaS metrics" subtitle="Your monthly MRR bridge as growth-quality metrics.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Quick ratio" value={q == null ? "∞" : `${fmt(q, 2)}`} tone={q == null || q >= 4 ? "good" : q >= 1 ? "warn" : "bad"} />
            <Stat label="Net revenue retention" value={`${fmt(result.net_revenue_retention_pct, 1)}%`} />
            <Stat label="Gross revenue retention" value={`${fmt(result.gross_revenue_retention_pct, 1)}%`} />
            <Stat label="Net new MRR" value={money.format(result.net_new_mrr)} />
            <Stat label="MRR growth" value={`${fmt(result.mrr_growth_pct, 1)}%`} />
            <Stat label="ARR" value={money.format(result.arr)} />
          </div>
          <ul className="notes">
            {result.insights.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ pricing
interface PricingResult {
  profit_maximizing_price: number;
  expected_units: number;
  expected_profit: number;
  current_profit: number;
  profit_change_pct: number | null;
  revenue_maximizing_price: number;
  curve: { price: number; units: number; revenue: number; profit: number }[];
  notes: string[];
}

function PricingCard() {
  const { form, result } = useToolForm<PricingResult>("pricing_optimizer", [
    { name: "current_price", label: "Current price", initial: 49 },
    { name: "current_units", label: "Units / month", initial: 1200 },
    { name: "unit_cost", label: "Cost per unit", initial: 14 },
    { name: "price_elasticity", label: "Price elasticity", initial: -1.8, hint: "negative" },
  ]);
  return (
    <Card title="Pricing optimizer" subtitle="Profit-maximising price under constant elasticity.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Best price for profit" value={money.format(result.profit_maximizing_price)} tone="good" />
            <Stat label="Expected profit" value={money.format(result.expected_profit)} />
            <Stat
              label="vs today"
              value={result.profit_change_pct == null ? "—" : `${result.profit_change_pct > 0 ? "+" : ""}${fmt(result.profit_change_pct, 1)}%`}
            />
          </div>
          <figure className="chart" aria-label="Profit by price">
            <figcaption className="small muted">Profit per month at each price</figcaption>
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={result.curve} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="price" tickFormatter={(v) => compact.format(v)} {...axisProps} />
                <YAxis tickFormatter={(v) => compact.format(v)} width={52} {...axisProps} axisLine={false} />
                <Tooltip {...tooltipProps} labelFormatter={(p) => `Price ${money.format(Number(p))}`} />
                <ReferenceLine x={result.curve.reduce((a, b) => (Math.abs(b.price - result.profit_maximizing_price) < Math.abs(a.price - result.profit_maximizing_price) ? b : a)).price} stroke="var(--good)" strokeDasharray="4 4" label={{ value: "best", fill: "var(--text-muted)", fontSize: 11, position: "top" }} />
                <Line type="monotone" dataKey="profit" name="Profit" stroke="var(--series-1)" strokeWidth={2} dot={false} activeDot={{ r: 5 }} />
              </LineChart>
            </ResponsiveContainer>
          </figure>
          <ul className="notes">
            {result.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
          <DataTable columns={["Price", "Units", "Revenue", "Profit"]} rows={result.curve.map((c) => [c.price, c.units, c.revenue, c.profit])} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ funding round
interface FundingResult {
  post_money_valuation: number;
  price_per_share: number;
  investor_pct: number;
  pool_pct_post: number;
  existing_holders_pct_post: number;
  dilution_of_existing_pct: number;
  effective_pre_money: number;
  notes: string[];
}

function OwnershipBar({ label, parts }: { label: string; parts: { name: string; pct: number; cls: string }[] }) {
  return (
    <div className="own-row">
      <span className="own-label small">{label}</span>
      <div className="own-bar" role="img" aria-label={`${label}: ${parts.map((p) => `${p.name} ${p.pct.toFixed(1)}%`).join(", ")}`}>
        {parts
          .filter((p) => p.pct > 0)
          .map((p) => (
            <span key={p.name} className={`own-seg ${p.cls}`} style={{ width: `${p.pct}%` }} title={`${p.name}: ${p.pct.toFixed(1)}%`}>
              {p.pct >= 9 ? `${p.pct.toFixed(0)}%` : ""}
            </span>
          ))}
      </div>
    </div>
  );
}

function FundingCard() {
  const { form, result } = useToolForm<FundingResult>("funding_round", [
    { name: "pre_money_valuation", label: "Pre-money valuation", initial: 8000000 },
    { name: "investment", label: "Investment", initial: 2000000 },
    { name: "existing_shares", label: "Shares outstanding", initial: 10000000 },
    { name: "target_pool_pct", label: "Option pool target", initial: 10, suffix: "%" },
  ]);
  return (
    <Card title="Funding round" subtitle="Dilution, share price and the option-pool shuffle.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="Post-money" value={money.format(result.post_money_valuation)} />
            <Stat label="Price per share" value={result.price_per_share.toFixed(4)} />
            <Stat label="Investor owns" value={`${fmt(result.investor_pct, 1)}%`} />
            <Stat label="Effective pre-money" value={money.format(result.effective_pre_money)} />
          </div>
          <div className="ownership">
            <OwnershipBar label="Before" parts={[{ name: "Existing holders", pct: 100, cls: "s1" }]} />
            <OwnershipBar
              label="After"
              parts={[
                { name: "Existing holders", pct: result.existing_holders_pct_post, cls: "s1" },
                { name: "Option pool", pct: result.pool_pct_post, cls: "s2" },
                { name: "New investor", pct: result.investor_pct, cls: "s3" },
              ]}
            />
            <ul className="legend small" aria-hidden="true">
              <li><span className="sw s1" />Existing holders</li>
              <li><span className="sw s2" />Option pool</li>
              <li><span className="sw s3" />New investor</li>
            </ul>
          </div>
          {result.notes.length > 0 && (
            <ul className="notes">
              {result.notes.map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ NPV / IRR
interface NpvResult {
  npv: number;
  irr_pct: number | null;
  payback_periods: number | null;
  discounted_payback_periods: number | null;
  profitability_index: number | null;
  verdict: string;
}

function NpvCard() {
  const { form, result } = useToolForm<NpvResult>("npv_irr", [
    { name: "cash_flows", label: "Cash flows per year (from year 0)", initial: "-120000, 30000, 45000, 50000, 55000", kind: "numbers", wide: true },
    { name: "discount_rate_pct", label: "Discount rate", initial: 12, suffix: "%" },
  ]);
  return (
    <Card title="Investment appraisal" subtitle="NPV, IRR and payback for a project or purchase.">
      {form}
      {result && (
        <div className="result">
          <div className="stats">
            <Stat label="NPV" value={money.format(result.npv)} tone={result.npv >= 0 ? "good" : "bad"} />
            <Stat label="IRR" value={result.irr_pct == null ? "n/a" : `${fmt(result.irr_pct, 1)}%`} />
            <Stat label="Payback" value={result.payback_periods == null ? "Never" : `${fmt(result.payback_periods, 1)} yrs`} />
            <Stat label="Discounted payback" value={result.discounted_payback_periods == null ? "Never" : `${fmt(result.discounted_payback_periods, 1)} yrs`} />
          </div>
          <p className="small">{result.verdict}</p>
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ invoice
interface InvoiceLine {
  description: string;
  quantity: number;
  unit_price: number;
  amount: number;
}
interface InvoiceResult {
  invoice_number: string;
  seller_name: string;
  client_name: string;
  currency: string;
  issue_date: string;
  due_date: string;
  lines: InvoiceLine[];
  subtotal: number;
  discount: number;
  taxable_amount: number;
  tax_label: string;
  tax_rate_pct: number;
  tax: number;
  total: number;
  notes: string;
}

function currencyFormatter(code: string) {
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency: code });
  } catch {
    return new Intl.NumberFormat(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
}

function InvoiceCard() {
  const [meta, setMeta] = useState({
    seller_name: "Your Company Ltd",
    client_name: "Acme Corp",
    currency: "USD",
    tax_label: "Tax",
    tax_rate_pct: "8",
    discount_pct: "0",
    payment_terms_days: "30",
    notes: "Bank transfer to account 00-000-000. Thank you for your business.",
  });
  const [items, setItems] = useState([
    { description: "Strategy workshop", quantity: "1", unit_price: "2400" },
    { description: "Implementation (hours)", quantity: "16", unit_price: "120" },
  ]);
  const [invoice, setInvoice] = useState<InvoiceResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const generate = async () => {
    setError(null);
    try {
      const r = await runTool<InvoiceResult>("invoice_builder", {
        seller_name: meta.seller_name,
        client_name: meta.client_name,
        currency: meta.currency,
        tax_label: meta.tax_label || "Tax",
        tax_rate_pct: Number(meta.tax_rate_pct) || 0,
        discount_pct: Number(meta.discount_pct) || 0,
        payment_terms_days: Number(meta.payment_terms_days) || 0,
        notes: meta.notes,
        line_items: items
          .filter((i) => i.description.trim())
          .map((i) => ({ description: i.description, quantity: Number(i.quantity), unit_price: Number(i.unit_price) })),
      });
      if (r.ok && r.data) setInvoice(r.data);
      else setError(r.error?.details?.[0] ? `${r.error.details[0].field}: ${r.error.details[0].problem}` : (r.error?.message ?? "Could not build invoice."));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not reach the server.");
    }
  };

  const cf = currencyFormatter(invoice?.currency ?? "USD");
  const setM = (k: keyof typeof meta) => (e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setMeta((m) => ({ ...m, [k]: e.target.value }));

  return (
    <section className="card invoice-card">
      <header>
        <h2>Invoice builder</h2>
        <p className="muted small">Line items, discount and tax, ready to print or save as PDF.</p>
      </header>
      <form
        className="invoice-form"
        onSubmit={(e) => {
          e.preventDefault();
          void generate();
        }}
      >
        <div className="tool-form">
          {(
            [
              ["seller_name", "From"],
              ["client_name", "Bill to"],
              ["currency", "Currency (ISO)"],
              ["payment_terms_days", "Payment terms (days)"],
              ["tax_label", "Tax label"],
              ["tax_rate_pct", "Tax rate %"],
              ["discount_pct", "Discount %"],
            ] as const
          ).map(([k, label]) => (
            <div className="field" key={k}>
              <label htmlFor={`inv-${k}`}>{label}</label>
              <input id={`inv-${k}`} value={meta[k]} onChange={setM(k)} />
            </div>
          ))}
        </div>
        <fieldset className="line-items">
          <legend className="small">Line items</legend>
          {items.map((it, i) => (
            <div className="line-row" key={i}>
              <input aria-label={`Item ${i + 1} description`} placeholder="Description" value={it.description} onChange={(e) => setItems((xs) => xs.map((x, j) => (j === i ? { ...x, description: e.target.value } : x)))} />
              <input aria-label={`Item ${i + 1} quantity`} inputMode="decimal" value={it.quantity} onChange={(e) => setItems((xs) => xs.map((x, j) => (j === i ? { ...x, quantity: e.target.value } : x)))} />
              <input aria-label={`Item ${i + 1} unit price`} inputMode="decimal" value={it.unit_price} onChange={(e) => setItems((xs) => xs.map((x, j) => (j === i ? { ...x, unit_price: e.target.value } : x)))} />
              <button type="button" className="icon-btn ghost" aria-label={`Remove item ${i + 1}`} onClick={() => setItems((xs) => xs.filter((_, j) => j !== i))} disabled={items.length === 1}>
                ×
              </button>
            </div>
          ))}
          <button type="button" className="link-btn small" onClick={() => setItems((xs) => [...xs, { description: "", quantity: "1", unit_price: "0" }])} disabled={items.length >= 50}>
            + Add line
          </button>
        </fieldset>
        <div className="field wide">
          <label htmlFor="inv-notes">Notes</label>
          <textarea id="inv-notes" rows={2} value={meta.notes} onChange={setM("notes")} />
        </div>
        <div className="form-actions">
          <button className="btn primary">Generate invoice</button>
          {invoice && (
            <button type="button" className="btn" onClick={() => window.print()}>
              Print / save PDF
            </button>
          )}
          {error && (
            <span className="field-error" role="alert">
              {error}
            </span>
          )}
        </div>
      </form>

      {invoice && (
        <article className="invoice-doc" aria-label={`Invoice ${invoice.invoice_number}`}>
          <header className="inv-head">
            <div>
              <h3>{invoice.seller_name}</h3>
              <p className="muted small">Invoice {invoice.invoice_number}</p>
            </div>
            <dl className="inv-dates small">
              <div><dt>Issued</dt><dd>{invoice.issue_date}</dd></div>
              <div><dt>Due</dt><dd>{invoice.due_date}</dd></div>
            </dl>
          </header>
          <p className="small"><strong>Bill to:</strong> {invoice.client_name}</p>
          <table className="inv-table">
            <thead>
              <tr><th scope="col">Description</th><th scope="col">Qty</th><th scope="col">Unit price</th><th scope="col">Amount</th></tr>
            </thead>
            <tbody>
              {invoice.lines.map((l, i) => (
                <tr key={i}><td>{l.description}</td><td>{fmt(l.quantity, 2)}</td><td>{cf.format(l.unit_price)}</td><td>{cf.format(l.amount)}</td></tr>
              ))}
            </tbody>
          </table>
          <dl className="inv-totals">
            <div><dt>Subtotal</dt><dd>{cf.format(invoice.subtotal)}</dd></div>
            {invoice.discount > 0 && <div><dt>Discount</dt><dd>−{cf.format(invoice.discount)}</dd></div>}
            {invoice.tax_rate_pct > 0 && <div><dt>{invoice.tax_label} ({invoice.tax_rate_pct}%)</dt><dd>{cf.format(invoice.tax)}</dd></div>}
            <div className="grand"><dt>Total due</dt><dd>{cf.format(invoice.total)}</dd></div>
          </dl>
          {invoice.notes && <p className="small muted">{invoice.notes}</p>}
        </article>
      )}
    </section>
  );
}

export function GrowthView() {
  return (
    <section className="finance" aria-label="Growth">
      <header className="page-head">
        <h1>Growth & fundraising</h1>
        <p className="muted">SaaS health, pricing, fundraising maths and invoicing. Jarvis uses the same tools in chat.</p>
      </header>
      <div className="card-grid">
        <SaasCard />
        <PricingCard />
        <FundingCard />
        <NpvCard />
        <InvoiceCard />
      </div>
    </section>
  );
}
