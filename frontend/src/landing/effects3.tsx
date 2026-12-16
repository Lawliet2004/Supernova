// Landing v4: 2D SVG/CSS animations for the sales, strategy and operations sections.
// Every animation starts when its card gets the .in class from useReveal (data-reveal),
// and every illustration has a text label for assistive tech.

const COHORT = [
  [100, 86, 79, 75, 72, 70, 69],
  [100, 84, 77, 72, 69, 68],
  [100, 88, 81, 78, 75],
  [100, 90, 83, 79],
  [100, 92, 85],
  [100, 91],
  [100],
];

/** Retention heatmap that fills in as a diagonal wave, with a retention curve drawn on top. */
export function CohortWave() {
  const cell = 30;
  // Size-weighted curve panel: x 300..440, y 40 (100%) .. 200 (50%).
  const avg = COHORT[0].map((_, m) => {
    const vals = COHORT.filter((r) => r.length > m).map((r) => r[m]);
    return vals.reduce((a, b) => a + b, 0) / vals.length;
  });
  const curve = avg.map((v, i) => `${i === 0 ? "M" : "L"}${300 + i * 23} ${40 + (100 - v) * 3.2}`).join(" ");
  return (
    <figure className="fx-card cohort-wave" data-reveal role="img" aria-label="Cohort retention illustration: each monthly cohort keeps 69 to 92 percent of customers, and newer cohorts retain better">
      <div className="fx-head">
        <span>Cohort retention</span>
        <span className="fx-badge good">Newer cohorts +5 pts</span>
      </div>
      <svg viewBox="0 0 450 222" aria-hidden="true">
        {COHORT.map((row, r) => (
          <g key={r}>
            <text x="0" y={r * cell + 19} className="lbl">
              {["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul"][r]}
            </text>
            {row.map((v, c) => (
              <rect
                key={c}
                x={c * cell + 34}
                y={r * cell}
                width={cell - 3}
                height={cell - 3}
                rx="5"
                className="hm"
                style={{ fillOpacity: 0.15 + ((v - 60) / 40) * 0.85, animationDelay: `${(r + c) * 70}ms` }}
              />
            ))}
          </g>
        ))}
        <line x1="296" y1="40" x2="296" y2="200" className="axis" />
        <line x1="296" y1="200" x2="444" y2="200" className="axis" />
        <text x="300" y="30" className="lbl">
          Retention curve
        </text>
        <text x="300" y="216" className="lbl">
          month 0 → 6
        </text>
        <path className="curve" d={curve} />
      </svg>
    </figure>
  );
}

/** Half-circle NPS gauge: the needle sweeps to +42 and the segments light up. */
export function NpsGauge() {
  const score = 42;
  const angle = (score / 100) * 90; // -100..100 → -90..90 degrees
  const arc = (from: number, to: number) => {
    const p = (deg: number) => {
      const rad = ((deg - 90) * Math.PI) / 180;
      return `${100 + 80 * Math.cos(rad)} ${100 + 80 * Math.sin(rad)}`;
    };
    return `M${p(from)} A80 80 0 0 1 ${p(to)}`;
  };
  return (
    <figure className="fx-card nps-gauge" data-reveal role="img" aria-label="NPS illustration: score plus 42, with pricing as the top detractor theme and support as the top promoter theme">
      <div className="fx-head">
        <span>Net Promoter Score</span>
        <span className="fx-badge">95% CI ±9</span>
      </div>
      <svg viewBox="0 0 200 140" aria-hidden="true">
        <path className="seg det" d={arc(-90, -10)} />
        <path className="seg pas" d={arc(-8, 18)} />
        <path className="seg pro" d={arc(20, 90)} />
        <g className="needle" style={{ ["--angle" as string]: `${angle}deg` }}>
          <path d="M100 100 L100 30" />
          <circle cx="100" cy="100" r="6" />
        </g>
        <text x="100" y="136" className="big">
          +{score}
        </text>
      </svg>
      <div className="nps-themes">
        <span className="chip bad">Pricing ↓</span>
        <span className="chip good">Support ↑</span>
        <span className="chip good">Reporting ↑</span>
      </div>
    </figure>
  );
}

const TASKS = [
  { name: "Discovery", s: 0, d: 5, crit: true },
  { name: "Design", s: 5, d: 6, crit: true },
  { name: "Backend", s: 11, d: 12, crit: true },
  { name: "Frontend", s: 11, d: 10, crit: false },
  { name: "QA & launch", s: 23, d: 5, crit: true },
];
// Monte Carlo finish-day histogram (shape of 3,000 runs).
const HIST = [1, 3, 7, 14, 24, 33, 38, 34, 28, 13, 7, 4, 2, 1]; // 182 of 209 runs before the deadline = 87%

/** Gantt bars draw in, then the Monte Carlo finish-date histogram builds up against the deadline. */
export function PertSim() {
  const scale = 7.2;
  return (
    <figure className="fx-card pert-sim" data-reveal role="img" aria-label="Project risk illustration: a five-task plan with the critical path highlighted, and a Monte Carlo simulation showing an 87 percent chance of finishing by the deadline">
      <div className="fx-head">
        <span>Project risk · 3,000 simulations</span>
        <span className="fx-badge good">87% on time</span>
      </div>
      <svg viewBox="0 0 300 230" aria-hidden="true">
        {TASKS.map((t, i) => (
          <g key={t.name}>
            <text x="0" y={i * 22 + 14} className="lbl">
              {t.name}
            </text>
            <rect x={78 + t.s * scale} y={i * 22 + 4} width={t.d * scale} height="13" rx="4" className={`gbar${t.crit ? " crit" : ""}`} style={{ animationDelay: `${i * 160}ms` }} />
          </g>
        ))}
        <g transform="translate(78 120)">
          {HIST.map((h, i) => (
            <rect key={i} x={i * 14.8} y={100 - h * 2.4} width="12" height={h * 2.4} rx="2" className={`hbar${i > 8 ? " late" : ""}`} style={{ animationDelay: `${900 + i * 70}ms` }} />
          ))}
          <line x1={9 * 14.8 - 1.5} y1="0" x2={9 * 14.8 - 1.5} y2="104" className="deadline" />
          <text x={9 * 14.8 + 3} y="10" className="lbl">
            deadline
          </text>
        </g>
      </svg>
    </figure>
  );
}

/** TAM, SAM and SOM circles draw themselves, and the obtainable core pulses. */
export function MarketRings() {
  const rings = [
    { k: "TAM", r: 86, v: "$240M", cls: "tam" },
    { k: "SAM", r: 56, v: "$72M", cls: "sam" },
    { k: "SOM", r: 22, v: "$3.6M", cls: "som" },
  ];
  return (
    <figure className="fx-card market-rings2" data-reveal role="img" aria-label="Market sizing illustration: total market 240 million, serviceable 72 million, obtainable 3.6 million dollars a year">
      <div className="fx-head">
        <span>Market sizing</span>
        <span className="fx-badge">Bottom-up + top-down</span>
      </div>
      <div className="rings-row">
        <svg viewBox="0 0 200 200" aria-hidden="true">
          {rings.map((g, i) => (
            <circle key={g.k} cx="100" cy={186 - g.r} r={g.r} className={g.cls} pathLength={1} style={{ animationDelay: `${i * 250}ms` }} />
          ))}
        </svg>
        <dl>
          {rings.map((g) => (
            <div key={g.k} className={g.cls}>
              <dt>{g.k}</dt>
              <dd>{g.v}</dd>
            </div>
          ))}
        </dl>
      </div>
    </figure>
  );
}

/** Emissions by scope for this year, then the target year bar shrinks as levers peel off. */
export function CarbonDrop() {
  const now = [
    { k: "Scope 1", v: 15, cls: "s1" },
    { k: "Scope 2", v: 58, cls: "s2" },
    { k: "Scope 3", v: 54, cls: "s3" },
  ];
  const target = [
    { k: "Scope 1", v: 8, cls: "s1" },
    { k: "Scope 2", v: 10, cls: "s2" },
    { k: "Scope 3", v: 40, cls: "s3" },
  ];
  const total = 127;
  const row = (parts: typeof now, label: string, cls: string) => (
    <div className={`co2-row ${cls}`}>
      <span className="co2-label">{label}</span>
      <div className="co2-track">
        {parts.map((p, i) => (
          <span key={p.k} className={p.cls} style={{ width: `${(p.v / total) * 100}%`, animationDelay: `${i * 140}ms` }} />
        ))}
      </div>
      <span className="co2-v">{parts.reduce((a, p) => a + p.v, 0)} t</span>
    </div>
  );
  return (
    <figure className="fx-card carbon-drop" data-reveal role="img" aria-label="Carbon footprint illustration: 127 tonnes CO2e this year, reduced to 58 tonnes by a renewable tariff, fewer flights and a heat pump">
      <div className="fx-head">
        <span>Carbon footprint</span>
        <span className="fx-badge good">−54% with 3 levers</span>
      </div>
      {row(now, "This year", "now")}
      {row(target, "Target", "target")}
      <div className="co2-levers">
        <span>Renewable tariff −48 t</span>
        <span>Video over flights −14 t</span>
        <span>Heat pump −7 t</span>
      </div>
    </figure>
  );
}

/** A contract excerpt gets scanned; risky clauses light up by severity. */
export function ContractScan() {
  return (
    <figure className="fx-card contract-scan" data-reveal role="img" aria-label="Contract scanner illustration: an auto-renewal trap, an uncapped indemnity, a one-sided change clause and short payment terms are highlighted">
      <div className="fx-head">
        <span>Contract scan · offline, never sent to the AI</span>
        <span className="fx-badge">4 clauses flagged</span>
      </div>
      <p>
        1. This Agreement shall <mark className="hi">automatically renew for successive 12-month periods</mark> unless notice is given 90
        days before the end of the term. 2. Customer shall indemnify Provider against <mark className="hi">any and all claims</mark>. 3.
        Provider may modify these terms at its <mark className="md">sole discretion</mark>. 4. Invoices are payable within{" "}
        <mark className="md">15 days</mark>; late payments accrue 2% per month.
      </p>
      <span className="scanline" aria-hidden="true" />
    </figure>
  );
}
