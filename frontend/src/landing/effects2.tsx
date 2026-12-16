import { useEffect, useState, type CSSProperties } from "react";

const reduced = () =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/* ------------------------------------------------------------ anomaly scanner (2D SVG) */
// A metric line with an expected band. A scan beam sweeps across; anomalies light up as it passes.
const SERIES = Array.from({ length: 41 }, (_, i) => {
  const base = 110 - 18 * Math.sin((2 * Math.PI * i) / 10) - i * 0.6;
  if (i === 13) return base - 62; // spike (SVG y grows downward)
  if (i === 29) return base + 48; // drop
  return base + (((i * 7919) % 9) - 4) * 1.6;
});
const X = (i: number) => 20 + i * 14;

export function AnomalyScan() {
  const line = SERIES.map((y, i) => `${i ? "L" : "M"}${X(i)},${y.toFixed(1)}`).join(" ");
  const upper = SERIES.map((_, i) => `${i ? "L" : "M"}${X(i)},${(110 - 18 * Math.sin((2 * Math.PI * i) / 10) - i * 0.6 - 16).toFixed(1)}`).join(" ");
  const lowerPts = SERIES.map((_, i) => `L${X(i)},${(110 - 18 * Math.sin((2 * Math.PI * i) / 10) - i * 0.6 + 16).toFixed(1)}`)
    .reverse()
    .join(" ");
  const anomalies = [
    { i: 13, label: "Spike +58%", up: true },
    { i: 29, label: "Drop −41%", up: false },
  ];
  return (
    <figure className="anomaly-scan" data-reveal aria-label="Anomaly detection illustration: a metric with a spike and a drop flagged">
      <svg viewBox="0 -36 600 236" role="img">
        <title>A scan line moves across a metric and flags a spike and a drop outside the expected band</title>
        <defs>
          <linearGradient id="scanBeam" x1="0" x2="1">
            <stop offset="0" stopColor="var(--l-aqua)" stopOpacity="0" />
            <stop offset="0.85" stopColor="var(--l-aqua)" stopOpacity="0.35" />
            <stop offset="1" stopColor="var(--l-aqua)" stopOpacity="0.9" />
          </linearGradient>
        </defs>
        <path className="band" d={`${upper} ${lowerPts} Z`} />
        <path className="metric" d={line} pathLength={1} />
        <rect className="beam" x="-60" y="-36" width="60" height="236" fill="url(#scanBeam)" />
        {anomalies.map((a) => (
          <g key={a.i} className="anom" style={{ "--d": `${(X(a.i) / 640) * 6}s` } as CSSProperties}>
            <circle cx={X(a.i)} cy={SERIES[a.i]} r="14" className="halo" />
            <circle cx={X(a.i)} cy={SERIES[a.i]} r="5" className="dot" />
            <g transform={`translate(${X(a.i)}, ${SERIES[a.i] + (a.up ? -26 : 30)})`} className="tag">
              <rect x="-44" y="-13" width="88" height="22" rx="11" />
              <text textAnchor="middle" y="3">
                {a.label}
              </text>
            </g>
          </g>
        ))}
      </svg>
    </figure>
  );
}

/* ------------------------------------------------------------ automation flow (2D SVG) */
export function AutomationFlow() {
  const [animate, setAnimate] = useState(false);
  useEffect(() => setAnimate(!reduced()), []);
  const branches = [
    { id: "b-cfo", tail: "C580 130, 590 50, 660 50", label: "CFO approval", y: 50, sub: "amount > 10k" },
    { id: "b-auto", tail: "L660 130", label: "Auto-approve", y: 130, sub: "under policy" },
    { id: "b-tax", tail: "C580 130, 590 210, 660 210", label: "Tax review", y: 210, sub: "cross-border" },
  ];
  // Each route is the shared trunk plus its branch; a packet rides each route in turn.
  const route = (tail: string) => `M70 130 L520 130 ${tail}`;
  return (
    <figure className="auto-flow" data-reveal>
      <svg viewBox="0 0 820 260" role="img" aria-labelledby="flow-title">
        <title id="flow-title">Automation flow: an invoice email arrives, fields are extracted, rules decide, and it is routed to CFO approval, auto-approval or tax review.</title>
        {branches.map((b) => (
          <g key={b.id}>
            <path id={b.id} d={route(b.tail)} className="flow-track" />
            <path d={route(b.tail)} className="flow-glow" />
          </g>
        ))}
        {animate &&
          branches.map((b, k) => (
            <circle key={b.id} r="5.5" className={`flow-packet b${k}`}>
              <animateMotion dur="3.6s" repeatCount="indefinite" begin={`${k * 1.2}s`}>
                <mpath href={`#${b.id}`} />
              </animateMotion>
            </circle>
          ))}
        {[
          { x: 70, label: "Invoice email", sub: "trigger", shape: "env" },
          { x: 230, label: "Extract fields", sub: "amount · vendor · IBAN", shape: "doc" },
          { x: 380, label: "Check PII", sub: "redact before sharing", shape: "lock" },
        ].map((n, i) => (
          <g key={n.label} className="flow-node" style={{ "--i": i } as CSSProperties}>
            <rect x={n.x - 26} y="104" width="52" height="52" rx="14" />
            <FlowGlyph kind={n.shape} x={n.x} y={130} />
            <text x={n.x} y="182" textAnchor="middle" className="fl-label">
              {n.label}
            </text>
            <text x={n.x} y="198" textAnchor="middle" className="fl-sub">
              {n.sub}
            </text>
          </g>
        ))}
        <g className="flow-node decision" style={{ "--i": 3 } as CSSProperties}>
          <rect x="452" y="112" width="36" height="36" rx="6" transform="rotate(45 470 130)" />
          <text x="470" y="134" textAnchor="middle" className="fl-q">
            ?
          </text>
          <text x="470" y="182" textAnchor="middle" className="fl-label">
            Rules
          </text>
        </g>
        {branches.map((b, i) => (
          <g key={b.label} className={`flow-out b${i}`} style={{ "--i": 4 + i } as CSSProperties}>
            <rect x="664" y={b.y - 18} width="140" height="36" rx="18" />
            <text x="734" y={b.y - 1} textAnchor="middle" className="fl-label">
              {b.label}
            </text>
            <text x="734" y={b.y + 12} textAnchor="middle" className="fl-sub">
              {b.sub}
            </text>
          </g>
        ))}
      </svg>
    </figure>
  );
}

function FlowGlyph({ kind, x, y }: { kind: string; x: number; y: number }) {
  if (kind === "env")
    return <path className="glyph" d={`M${x - 12} ${y - 8} h24 v16 h-24 Z M${x - 12} ${y - 8} l12 9 l12 -9`} />;
  if (kind === "doc")
    return <path className="glyph" d={`M${x - 9} ${y - 12} h12 l6 6 v18 h-18 Z M${x - 5} ${y - 2} h10 M${x - 5} ${y + 3} h10 M${x - 5} ${y + 8} h6`} />;
  return <path className="glyph" d={`M${x - 9} ${y - 2} h18 v13 h-18 Z M${x - 5} ${y - 2} v-5 a5 5 0 0 1 10 0 v5`} />;
}

/* ------------------------------------------------------------ phishing x-ray (2D) */
export function PhishXray() {
  return (
    <div className="xray" data-reveal aria-label="Illustration: a suspicious email being scanned and four warning signs highlighted">
      <div className="xray-mail" aria-hidden="true">
        <div className="xr-row">
          <span className="xr-k">From</span>
          <span className="xr-v hl h1">“Accounts” &lt;billing@acme-payments.co&gt;</span>
        </div>
        <div className="xr-row">
          <span className="xr-k">Reply-To</span>
          <span className="xr-v hl h2">ceo.office@gmail.com</span>
        </div>
        <div className="xr-row">
          <span className="xr-k">Subject</span>
          <span className="xr-v">URGENT: updated banking details</span>
        </div>
        <p className="xr-body">
          Please process the <span className="hl h3">wire transfer to our new bank account</span> today. Pay here:{" "}
          <span className="hl h4">acme.com/portal</span>
        </p>
        <div className="xr-att">
          <span className="hl h5">📎 invoice.pdf.exe</span>
        </div>
        <span className="laser" />
      </div>
      <ul className="xray-badges">
        <li className="b1">Look-alike sender</li>
        <li className="b2">Reply-To mismatch</li>
        <li className="b3">Payment-change request</li>
        <li className="b4">Link really goes to 185.22.1.9</li>
        <li className="b5">Executable attachment</li>
      </ul>
      <div className="xray-verdict">
        <span>Likely phishing</span>
        <span className="xv-bar">
          <i />
        </span>
        <span className="xv-num">100</span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------ CSS-3D tool carousel */
export interface CarouselItem {
  title: string;
  body: string;
  tag: string;
  glyph: string;
}

export function ToolCarousel3D({ items }: { items: CarouselItem[] }) {
  const n = items.length;
  // Radius so cards (220px wide) just touch around the ring.
  const radius = Math.round(240 / (2 * Math.tan(Math.PI / n)));
  return (
    <div className="carousel3d" data-reveal>
      <div className="c3d-stage" aria-hidden="true">
        <div className="c3d-ring" style={{ "--r": `${radius}px` } as CSSProperties}>
          {items.map((it, i) => (
            <div key={it.title} className={`c3d-card t-${it.tag.toLowerCase().replace(/[^a-z]/g, "")}`} style={{ "--a": `${(360 / n) * i}deg` } as CSSProperties}>
              <span className="c3d-glyph">{it.glyph}</span>
              <span className="c3d-tag">{it.tag}</span>
              <strong>{it.title}</strong>
              <span className="c3d-body">{it.body}</span>
            </div>
          ))}
        </div>
      </div>
      <ul className="sr-only">
        {items.map((it) => (
          <li key={it.title}>
            {it.title}: {it.body}
          </li>
        ))}
      </ul>
    </div>
  );
}

/* ------------------------------------------------------------ floating hero chips (2.5D) */
export function HeroChips() {
  const chips = [
    { text: "Forecast next quarter +12%", cls: "c1" },
    { text: "Phishing email blocked", cls: "c2" },
    { text: "Rule fired: CFO approval", cls: "c3" },
    { text: "Runway 14.2 months", cls: "c4" },
  ];
  return (
    <div className="hero-chips" aria-hidden="true">
      {chips.map((c) => (
        <span key={c.cls} className={`h-chip ${c.cls}`}>
          <i />
          {c.text}
        </span>
      ))}
    </div>
  );
}
