import { useState } from "react";
import { csvToRecords } from "../lib/csv";
import { csvToToolRecords } from "../lib/records";
import { Card, Stat, fmt, money } from "./toolkit";
import { ErrorLine, useTool } from "./securityKit";
import { Bars, Insights, MiniField, Pill, TextForm, pct } from "./bizKit";
import { Table, TwoTableForm, isoDay, numberList, statusTone } from "./opsKit";

// ------------------------------------------------------------------ pay equity
interface PayResult {
  bands: { level: string; headcount: number; minimum: number; midpoint: number; maximum: number; midpoint_source: string; below_min: number; above_max: number; avg_compa_ratio: number }[];
  employees: { id: string; level: string; salary: number; compa_ratio: number; position: string; cost_to_minimum: number }[];
  reference_group: string | null;
  groups: { group: string; headcount: number; mean_salary: number; raw_gap_pct: number; adjusted_gap_pct: number | null; small_sample: boolean }[];
  cost_to_bring_to_minimum: number;
  insights: string[];
}

const SAMPLE_PAY = `id,level,salary,group
E01,Engineer I,82000,Women
E02,Engineer I,90000,Men
E03,Engineer I,76000,Women
E04,Engineer I,88000,Men
E05,Engineer II,112000,Men
E06,Engineer II,104000,Women
E07,Engineer II,118000,Men
E08,Engineer II,99000,Women
E09,Senior Engineer,146000,Men
E10,Senior Engineer,152000,Men
E11,Senior Engineer,139000,Women
E12,Staff Engineer,188000,Men`;

/** "Engineer I=85000; Engineer II=110000" → market rates. */
export function parseMarketRates(text: string) {
  return text
    .split(/[;\n]/)
    .map((p) => p.split("="))
    .filter((p) => p.length === 2 && p[0].trim() && Number.isFinite(Number(p[1])))
    .map(([level, mid]) => ({ level: level.trim(), midpoint: Number(mid) }));
}

function PayEquityCard() {
  const [csv, setCsv] = useState(SAMPLE_PAY);
  const [market, setMarket] = useState("Engineer I=86000; Engineer II=112000");
  const [spread, setSpread] = useState("40");
  const { data, error, loading, run } = useTool<PayResult>("pay_equity");
  const outside = data?.employees.filter((e) => e.position !== "in range") ?? [];
  return (
    <Card title="Pay bands & equity" subtitle="Salary bands, compa-ratios, cost to fix below-band pay, and raw vs level-adjusted gaps between groups.">
      <TextForm
        id="pay-csv"
        label="Employees (CSV): id, level, salary, group (optional, e.g. gender)"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Analyse pay"
        onSubmit={() =>
          void run({
            employees: csvToToolRecords(csv, { text: ["id", "level", "group"] }),
            market_rates: parseMarketRates(market),
            range_spread_pct: Number(spread),
          })
        }
      >
        <MiniField id="pay-market" label="Market midpoints (level=amount; …)" value={market} onChange={setMarket} placeholder="optional" />
        <MiniField id="pay-spread" label="Band spread %" value={spread} onChange={setSpread} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Cost to reach band minimum" value={money.format(data.cost_to_bring_to_minimum)} />
            <Stat label="Outside their band" value={fmt(outside.length)} tone={outside.length ? "warn" : "good"} />
            {data.reference_group && <Stat label="Reference group" value={data.reference_group} />}
          </div>
          <Table
            label="Salary bands"
            head={["Level", "People", "Min", "Mid", "Max", "Avg compa"]}
            rows={data.bands.map((b) => [b.level, b.headcount, money.format(b.minimum), `${money.format(b.midpoint)}${b.midpoint_source === "market" ? " ·mkt" : ""}`, money.format(b.maximum), fmt(b.avg_compa_ratio, 2)])}
          />
          {data.groups.length > 0 && (
            <Table
              label="Pay gaps by group"
              head={["Group", "People", "Raw gap", "Same-level gap"]}
              rows={data.groups.map((g) => [
                <>
                  {g.group} {g.small_sample && <Pill tone="neutral">small</Pill>}
                </>,
                g.headcount,
                pct(g.raw_gap_pct, 1),
                g.adjusted_gap_pct == null ? "—" : <Pill tone={Math.abs(g.adjusted_gap_pct) >= 5 ? "bad" : "good"}>{pct(g.adjusted_gap_pct, 1)}</Pill>,
              ])}
            />
          )}
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ attrition
interface AttritionResult {
  headcount_start: number;
  headcount_end: number;
  hires: number;
  leavers: number;
  attrition_pct: number;
  voluntary_pct: number;
  regretted_pct: number | null;
  first_year_retention_pct: number | null;
  turnover_cost: number | null;
  teams: { team: string; avg_headcount: number; leavers: number; attrition_pct: number; flag: boolean }[];
  tenure_at_exit: { label: string; leavers: number; share_pct: number }[];
  insights: string[];
}

const sampleStaff = () => {
  const rows = ["id,team,hire_date,exit_date,exit_type,regretted,salary"];
  const teams: [string, number, number][] = [
    ["Engineering", 14, 120000],
    ["Sales", 9, 85000],
    ["Support", 7, 52000],
  ];
  let n = 1;
  for (const [team, size, sal] of teams) for (let i = 0; i < size; i++) rows.push(`P${n++},${team},${isoDay(-900 + i * 37)},,,,${sal}`);
  rows.push(`P${n++},Sales,${isoDay(-500)},${isoDay(-200)},voluntary,yes,90000`);
  rows.push(`P${n++},Sales,${isoDay(-300)},${isoDay(-120)},voluntary,yes,82000`);
  rows.push(`P${n++},Sales,${isoDay(-160)},${isoDay(-100)},voluntary,no,80000`);
  rows.push(`P${n++},Support,${isoDay(-140)},${isoDay(-80)},voluntary,no,50000`);
  rows.push(`P${n++},Engineering,${isoDay(-1200)},${isoDay(-60)},voluntary,yes,140000`);
  rows.push(`P${n++},Support,${isoDay(-700)},${isoDay(-30)},involuntary,no,51000`);
  return rows.join("\n");
};

function AttritionCard() {
  const [csv, setCsv] = useState(sampleStaff);
  const [from, setFrom] = useState(isoDay(-365));
  const [to, setTo] = useState(isoDay(0));
  const { data, error, loading, run } = useTool<AttritionResult>("attrition_analyzer");
  return (
    <Card title="Attrition analyzer" subtitle="Annualised turnover by team and type, tenure at exit, first-year retention and the cost of leavers.">
      <TextForm
        id="att-csv"
        label="People (CSV): id, team, hire_date, exit_date, exit_type (voluntary/involuntary), regretted (yes/no), salary"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Analyse attrition"
        onSubmit={() =>
          void run({
            employees: csvToToolRecords(csv, { text: ["id", "team", "hire_date", "exit_date", "exit_type"], bool: ["regretted"] }),
            period_start: from,
            period_end: to,
          })
        }
      >
        <MiniField id="att-from" label="From" value={from} onChange={setFrom} />
        <MiniField id="att-to" label="To" value={to} onChange={setTo} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Attrition (annualised)" value={pct(data.attrition_pct, 1)} tone={data.attrition_pct > 25 ? "bad" : data.attrition_pct > 12 ? "warn" : "good"} />
            <Stat label="Voluntary" value={pct(data.voluntary_pct, 1)} />
            <Stat label="Regretted share" value={pct(data.regretted_pct)} />
            <Stat label="Turnover cost" value={data.turnover_cost == null ? "—" : money.format(data.turnover_cost)} />
          </div>
          <Bars
            label="Attrition by team"
            items={data.teams.map((t) => ({ key: t.team, label: t.team, value: t.attrition_pct, display: `${pct(t.attrition_pct)} · ${t.leavers} left`, tone: t.flag ? "bad" : "neutral" }))}
          />
          <Bars label="Tenure at exit" items={data.tenure_at_exit.map((t) => ({ key: t.label, label: t.label, value: t.leavers, display: String(t.leavers), tone: t.label === "Under 90 days" && t.leavers ? "warn" : "neutral" }))} />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ recruiting funnel
interface RecruitingResult {
  stage_names: string[];
  funnel_yield_pct: number;
  time_to_fill_days: number;
  roles: { role: string; hires: number; stage_counts: number[]; applicants_needed: number; interviewer_hours: number; open_by: string; status: string; days_late: number }[];
  total_hires: number;
  total_applicants: number;
  total_interviewer_hours: number;
  recruiters_needed: number;
  insights: string[];
}

const sampleOpenings = () => `role,hires,start_by
Backend engineer,3,${isoDay(90)}
Account executive,2,${isoDay(60)}
Product designer,1,${isoDay(150)}
Support specialist,4,${isoDay(45)}`;

function RecruitingCard() {
  const [csv, setCsv] = useState(sampleOpenings);
  const [notice, setNotice] = useState("30");
  const { data, error, loading, run } = useTool<RecruitingResult>("recruiting_funnel");
  return (
    <Card title="Recruiting funnel planner" subtitle="Work back from start dates: applicants per stage, when each req must open, and interview load.">
      <TextForm
        id="rec-csv"
        label="Openings (CSV): role, hires, start_by"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Plan hiring"
        onSubmit={() => void run({ openings: csvToToolRecords(csv, { text: ["role", "start_by"] }), notice_period_days: Number(notice) })}
      >
        <MiniField id="rec-notice" label="Notice period (days)" value={notice} onChange={setNotice} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Applicants needed" value={fmt(data.total_applicants)} />
            <Stat label="Time to fill" value={`${data.time_to_fill_days} days`} />
            <Stat label="Interviewer hours" value={fmt(data.total_interviewer_hours)} />
            <Stat label="Recruiters needed" value={fmt(data.recruiters_needed)} />
          </div>
          <Table
            label="Hiring plan"
            head={["Role", "Hires", "Applicants", "Open req by", "Status"]}
            rows={data.roles.map((r) => [r.role, r.hires, fmt(r.applicants_needed), r.open_by, <Pill tone={statusTone(r.status)}>{r.status === "late" ? `late ${r.days_late} d` : r.status}</Pill>])}
          />
          <p className="small muted">Stages: {data.stage_names.join(" → ")} · yield {pct(data.funnel_yield_pct, 1)}</p>
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ shift scheduler
interface ScheduleResult {
  assignments: { shift_id: string; day: string; start: string; end: string; required: number; assigned: string[]; unfilled: number; reason: string | null }[];
  staff: { name: string; shifts: number; hours: number; max_hours: number; utilisation_pct: number; cost: number | null }[];
  coverage_pct: number;
  unfilled_slots: number;
  total_hours: number;
  total_cost: number | null;
  insights: string[];
}

const SAMPLE_SHIFTS = `id,day,start,end,required,skill
MON-AM,Mon,08:00,16:00,2,
MON-PM,Mon,16:00,23:00,1,keyholder
TUE-AM,Tue,08:00,16:00,2,
TUE-PM,Tue,16:00,23:00,1,keyholder
SAT-AM,Sat,09:00,17:00,3,
SAT-PM,Sat,17:00,23:00,2,keyholder`;

const SAMPLE_STAFF = `name,max_hours,available_days,skills,hourly_rate
Asha,24,Mon;Tue;Sat,keyholder,22
Ben,16,,,18
Chen,20,Sat;Mon,,18
Dina,24,Tue;Sat,keyholder,21
Eli,12,Mon;Tue,,17`;

function ShiftCard() {
  const [shifts, setShifts] = useState(SAMPLE_SHIFTS);
  const [staff, setStaff] = useState(SAMPLE_STAFF);
  const [rest, setRest] = useState("10");
  const { data, error, loading, run } = useTool<ScheduleResult>("shift_scheduler");
  return (
    <Card title="Shift scheduler" subtitle="A fair rota that respects availability, skills, hour caps and rest between shifts, with gaps explained.">
      <TwoTableForm
        idA="sh-shifts"
        labelA="Shifts (CSV): id, day (Mon…Sun or YYYY-MM-DD), start, end, required, skill"
        valueA={shifts}
        onChangeA={setShifts}
        idB="sh-staff"
        labelB="Staff (CSV): name, max_hours, available_days (a;b), skills (a;b), hourly_rate"
        valueB={staff}
        onChangeB={setStaff}
        busy={loading}
        action="Build rota"
        onSubmit={() =>
          void run({
            shifts: csvToToolRecords(shifts, { text: ["id", "day", "start", "end", "skill"] }),
            staff: csvToToolRecords(staff, { text: ["name"], list: ["available_days", "skills"] }),
            min_rest_hours: Number(rest),
          })
        }
      >
        <MiniField id="sh-rest" label="Min rest (hours)" value={rest} onChange={setRest} />
      </TwoTableForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Coverage" value={pct(data.coverage_pct)} tone={data.unfilled_slots ? "warn" : "good"} />
            <Stat label="Unfilled slots" value={fmt(data.unfilled_slots)} />
            <Stat label="Staff hours" value={fmt(data.total_hours, 1)} />
            {data.total_cost != null && <Stat label="Labour cost" value={money.format(data.total_cost)} />}
          </div>
          <Table
            label="Rota"
            head={["Shift", "Time", "Assigned", "Gap"]}
            rows={data.assignments.map((a) => [
              `${a.shift_id}`,
              `${a.day} ${a.start}–${a.end}`,
              a.assigned.join(", ") || "—",
              a.unfilled ? <Pill tone="bad">{`${a.unfilled} short: ${a.reason ?? ""}`}</Pill> : <Pill tone="good">full</Pill>,
            ])}
          />
          <Bars label="Hours per person" items={data.staff.map((s) => ({ key: s.name, label: s.name, value: s.hours, display: `${fmt(s.hours, 1)} / ${fmt(s.max_hours)} h`, tone: s.utilisation_pct > 95 ? "warn" : "neutral" }))} />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ supplier scorecard
interface SupplierResult {
  suppliers: { name: string; score: number; tier: string; quadrant: string; spend_share_pct: number; actions: string[] }[];
  total_spend: number;
  spend_hhi: number;
  concentration: string;
  at_risk_spend: number;
  insights: string[];
}

const SAMPLE_SUPPLIERS = `name,annual_spend,on_time_pct,defect_rate_pct,price_change_pct,lead_time_days,responsiveness,single_source,country
Apex Components,820000,97,0.4,2,14,5,no,India
Delta Plastics,410000,84,2.6,9,35,3,yes,China
Nova Packaging,150000,93,1.1,-1,10,4,no,India
Orion Metals,290000,78,0.9,12,42,2,no,Vietnam
Zen Logistics,95000,99,0,0,3,5,no,India`;

function SupplierCard() {
  const [csv, setCsv] = useState(SAMPLE_SUPPLIERS);
  const { data, error, loading, run } = useTool<SupplierResult>("supplier_scorecard");
  return (
    <Card title="Supplier scorecard" subtitle="Weighted delivery, quality, cost, lead-time and service scores, tiers, a Kraljic matrix and concentration risk.">
      <TextForm
        id="sup-csv"
        label="Suppliers (CSV): name, annual_spend, on_time_pct, defect_rate_pct, price_change_pct, lead_time_days, responsiveness (1-5), single_source (yes/no), country"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Score suppliers"
        onSubmit={() => void run({ suppliers: csvToToolRecords(csv, { text: ["name", "country"], bool: ["single_source"] }) })}
      />
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Spend" value={money.format(data.total_spend)} />
            <Stat label="Concentration (HHI)" value={`${fmt(data.spend_hhi)} · ${data.concentration}`} tone={data.concentration === "high" ? "bad" : data.concentration === "moderate" ? "warn" : "good"} />
            <Stat label="Spend below 70/100" value={money.format(data.at_risk_spend)} />
          </div>
          <Table
            label="Supplier ranking"
            head={["Supplier", "Score", "Tier", "Kraljic", "Spend"]}
            rows={data.suppliers.map((s) => [s.name, fmt(s.score, 1), <Pill tone={statusTone(s.tier)}>{s.tier}</Pill>, s.quadrant, pct(s.spend_share_pct)])}
          />
          <ul className="theme-list">
            {data.suppliers
              .filter((s) => s.actions.length)
              .map((s) => (
                <li key={s.name} className="small">
                  <strong>{s.name}:</strong> {s.actions.join(" ")}
                </li>
              ))}
          </ul>
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ ABC-XYZ
interface AbcResult {
  items: { sku: string; cell: string; value_share_pct: number; cv: number | null; dead_stock: boolean; policy: string }[];
  matrix: { cell: string; items: number; value_share_pct: number; policy: string }[];
  dead_stock: string[];
  insights: string[];
}

const SAMPLE_ABC = `sku,unit_value,demand
Espresso beans 1kg,18,120;130;125;140;118;135
Oat milk 1L,2.4,300;310;290;305;320;298
Ceramic cups,6,40;5;80;0;65;10
Grinder X200,240,2;3;1;4;2;3
Gift box,12,0;0;0;150;0;0
Paper filters,1.2,90;85;95;88;92;90
Syrup sampler,4,12;8;0;0;0;0`;

export function parseSkus(csv: string) {
  return csvToRecords(csv).map((r) => ({ sku: String(r.sku ?? ""), unit_value: Number(r.unit_value), demand: numberList(r.demand) }));
}

function AbcCard() {
  const [csv, setCsv] = useState(SAMPLE_ABC);
  const [dead, setDead] = useState("3");
  const { data, error, loading, run } = useTool<AbcResult>("abc_xyz_analysis");
  const cell = (c: string) => data?.matrix.find((m) => m.cell === c);
  return (
    <Card title="ABC-XYZ inventory analysis" subtitle="Value classes × demand stability, with a stocking policy per cell and dead-stock flags.">
      <TextForm
        id="abc-csv"
        label="Items (CSV): sku, unit_value, demand (per period, separated by ;)"
        value={csv}
        onChange={setCsv}
        busy={loading}
        action="Classify items"
        onSubmit={() => void run({ items: parseSkus(csv), dead_periods: Number(dead) })}
      >
        <MiniField id="abc-dead" label="Dead after (periods)" value={dead} onChange={setDead} />
      </TextForm>
      <ErrorLine error={error} />
      {data && (
        <div className="result">
          <div className="table-scroll">
            <table className="heatmap" aria-label="Items by value class and demand stability">
              <thead>
                <tr>
                  <th scope="col" />
                  <th scope="col">X steady</th>
                  <th scope="col">Y variable</th>
                  <th scope="col">Z erratic</th>
                </tr>
              </thead>
              <tbody>
                {["A", "B", "C"].map((a) => (
                  <tr key={a}>
                    <th scope="row">{a}</th>
                    {["X", "Y", "Z"].map((x) => {
                      const m = cell(a + x);
                      const v = m?.value_share_pct ?? 0;
                      return (
                        <td key={x} title={m?.policy} className={v >= 40 ? "hot" : undefined} style={{ background: `color-mix(in srgb, var(--series-1) ${Math.round(Math.min(85, v))}%, var(--surface))` }}>
                          {m?.items ?? 0} · {pct(v)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Table
            label="Items"
            head={["Item", "Cell", "Value share", "CV", "Policy"]}
            rows={data.items.map((i) => [i.sku, i.dead_stock ? <Pill tone="bad">{`${i.cell} · dead`}</Pill> : i.cell, pct(i.value_share_pct, 1), i.cv == null ? "—" : fmt(i.cv, 2), <span className="small">{i.policy}</span>])}
          />
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ route optimizer
interface RouteResult {
  routes: { vehicle: number; stops: string[]; distance_km: number; drive_minutes: number; total_minutes: number; load: number; maps_url: string | null }[];
  total_distance_km: number;
  naive_distance_km: number;
  savings_pct: number;
  unassigned: string[];
  insights: string[];
}

const SAMPLE_STOPS = `name,lat,lon,service_minutes,demand
Indiranagar cafe,12.9719,77.6412,10,4
Koramangala store,12.9352,77.6245,15,6
MG Road office,12.9756,77.6066,10,2
Jayanagar bakery,12.9299,77.5826,10,5
Whitefield hub,12.9698,77.7500,20,8
HSR clinic,12.9116,77.6474,10,3
Malleshwaram shop,13.0035,77.5710,10,4
Hebbal warehouse,13.0358,77.5970,15,7`;

function RouteCard() {
  const [csv, setCsv] = useState(SAMPLE_STOPS);
  const [depot, setDepot] = useState("Depot, 12.9716, 77.5946");
  const [vehicles, setVehicles] = useState("2");
  const [capacity, setCapacity] = useState("25");
  const [local, setLocal] = useState<string | null>(null);
  const { data, error, loading, run } = useTool<RouteResult>("route_optimizer");
  const submit = () => {
    const [name, lat, lon] = depot.split(",").map((s) => s.trim());
    if (!name || !Number.isFinite(Number(lat)) || !Number.isFinite(Number(lon)) || lat === "" || lon === "") {
      setLocal("Depot must be: name, latitude, longitude");
      return;
    }
    setLocal(null);
    const args: Record<string, unknown> = {
      depot: { name, lat: Number(lat), lon: Number(lon) },
      stops: csvToToolRecords(csv, { text: ["name"] }),
      vehicles: Number(vehicles),
    };
    if (capacity.trim()) args.vehicle_capacity = Number(capacity);
    void run(args);
  };
  return (
    <Card title="Delivery route optimizer" subtitle="Split stops across vehicles and order each route (nearest neighbour + 2-opt), with a Maps link for short routes.">
      <TextForm id="rt-csv" label="Stops (CSV): name, lat, lon, service_minutes, demand" value={csv} onChange={setCsv} busy={loading} action="Optimise routes" onSubmit={submit}>
        <MiniField id="rt-depot" label="Depot (name, lat, lon)" value={depot} onChange={setDepot} />
        <MiniField id="rt-veh" label="Vehicles" value={vehicles} onChange={setVehicles} />
        <MiniField id="rt-cap" label="Capacity each" value={capacity} onChange={setCapacity} placeholder="optional" />
      </TextForm>
      <ErrorLine error={local ?? error} />
      {data && (
        <div className="result">
          <div className="stats">
            <Stat label="Total distance" value={`${fmt(data.total_distance_km, 1)} km`} />
            <Stat label="Saved vs given order" value={pct(data.savings_pct)} tone={data.savings_pct > 0 ? "good" : undefined} />
            <Stat label="Unassigned stops" value={fmt(data.unassigned.length)} tone={data.unassigned.length ? "warn" : "good"} />
          </div>
          <ol className="theme-list">
            {data.routes.map((r) => (
              <li key={r.vehicle} className="small">
                <strong>Vehicle {r.vehicle}</strong> · {fmt(r.distance_km, 1)} km · {fmt(r.total_minutes / 60, 1)} h · load {fmt(r.load)}
                <br />
                {r.stops.join(" → ")}
                {r.maps_url && (
                  <>
                    {" "}
                    <a href={r.maps_url} target="_blank" rel="noopener noreferrer">
                      Open in Maps
                    </a>
                  </>
                )}
              </li>
            ))}
          </ol>
          <Insights items={data.insights} />
        </div>
      )}
    </Card>
  );
}

export function PeopleSupplyView() {
  return (
    <section className="finance" aria-label="People and supply chain">
      <header className="page-head">
        <h1>People & supply chain</h1>
        <p className="muted">
          Fair pay bands, turnover, hiring plans and rotas; supplier performance, inventory classes and delivery routes. Every card runs on
          sample data; paste your own CSV, or ask Jarvis in chat.
        </p>
      </header>
      <div className="card-grid">
        <PayEquityCard />
        <AttritionCard />
        <RecruitingCard />
        <ShiftCard />
        <SupplierCard />
        <AbcCard />
        <RouteCard />
      </div>
    </section>
  );
}
