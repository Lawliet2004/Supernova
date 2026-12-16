"""Compliance and ESG tools.

| tool                  | technique                                                          |
|-----------------------|--------------------------------------------------------------------|
| contract_risk_scanner | offline clause patterns: renewal traps, liability, IP, data, terms |
| carbon_footprint      | GHG Protocol scopes 1/2/3 from activity data, overridable factors  |

The contract text is untrusted data: it is only pattern-matched, never followed or sent
anywhere. Neither tool is legal or assurance advice.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.tools.base import Tool, ToolContext, ToolInput, ToolOutput
from app.tools.builtin.security import Finding, Severity

_WEIGHT = {"pass": 0, "info": 0, "low": 4, "medium": 10, "high": 22, "critical": 35}


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


# ================================================================== contract risk scanner
class ContractInput(ToolInput):
    text: str = Field(min_length=20, max_length=300_000,
                      description="Contract or terms text to review, pasted as plain text.")
    party_role: Literal["customer", "vendor"] = Field(
        default="customer", description="Whether you are buying (customer) or selling "
                                        "(vendor) under this contract.")


class KeyTerm(ToolOutput):
    term: str
    value: str


class ContractOutput(ToolOutput):
    risk_score: int
    risk_level: Literal["low", "moderate", "elevated", "high"]
    findings: list[Finding]
    key_terms: list[KeyTerm]
    missing_protections: list[str]
    word_count: int
    disclaimer: str


class ContractRiskScannerTool(Tool[ContractInput, ContractOutput]):
    name = "contract_risk_scanner"
    description = ("Review a pasted contract (SaaS terms, MSA, NDA, supplier agreement) "
                   "offline for risky clauses: auto-renewal and notice traps, unlimited "
                   "liability, one-sided indemnities, unilateral changes, price increases, IP "
                   "assignment, exclusivity, data protection gaps and late fees. Extracts key "
                   "terms. Not legal advice.")
    input_model = ContractInput
    output_model = ContractOutput
    category = "compliance"

    async def run(self, args: ContractInput, ctx: ToolContext) -> ContractOutput:
        return scan_contract(args)


def _snip(text: str, m: re.Match[str], width: int = 90) -> str:
    start = max(0, m.start() - width // 3)
    end = min(len(text), m.end() + width)
    s = re.sub(r"\s+", " ", text[start:end]).strip()
    return ("…" if start else "") + s + ("…" if end < len(text) else "")


_I = re.IGNORECASE | re.DOTALL


def scan_contract(a: ContractInput) -> ContractOutput:
    t = a.text
    vendor = a.party_role == "vendor"
    f: list[Finding] = []
    terms: list[KeyTerm] = []
    missing: list[str] = []

    def find(pat: str) -> re.Match[str] | None:
        return re.search(pat, t, _I)

    def add(check: str, sev: Severity, m: re.Match[str] | None, rec: str,
            detail: str | None = None) -> None:
        f.append(Finding(check=check, severity=sev,
                         detail=detail or (f"“{_snip(t, m)}”" if m else ""),
                         recommendation=rec))

    # --- renewal & termination
    renew = find(r"(automatically|auto-?)\s*renew|renew(s|ed)? for (successive|additional|"
                 r"further)|evergreen")
    notice = find(r"(\d{1,3})\s*(\(\w+\)\s*)?(calendar\s+|business\s+)?days\W?\s*(prior\s+)?"
                  r"(written\s+)?notice")
    if renew:
        nd = int(notice.group(1)) if notice else None
        sev: Severity = "high" if nd and nd >= 60 else "medium"
        add("Automatic renewal", sev, renew,
            "Diary the notice deadline now"
            + (f" ({nd} days before the end of term)" if nd else "")
            + ", or negotiate renewal by mutual agreement.")
    if notice:
        terms.append(KeyTerm(term="Notice period", value=f"{notice.group(1)} days"))
    if find(r"terminat\w*\s+(this agreement\s+)?for (its |their )?convenience|"
            r"terminate (this agreement )?at any time"):
        terms.append(KeyTerm(term="Termination for convenience", value="present"))
    elif not vendor:
        missing.append("No termination for convenience: you may be locked in for the full "
                       "term.")
    term = find(r"(initial\s+)?term\s+of\s+(\w+\s+)?\(?(\d{1,3})\)?\s*(months?|years?)")
    if term:
        terms.append(KeyTerm(term="Term", value=f"{term.group(3)} {term.group(4).lower()}"))

    # --- liability
    unlimited = find(r"unlimited liability|liability\s+(shall\s+)?(be\s+)?unlimited|"
                     r"(shall|will) not be (limited|capped)")
    cap = find(r"limitation of liability|in no event shall .{0,80}?liable|aggregate liability"
               r"|liability .{0,40}?(shall not|will not) exceed")
    if unlimited:
        add("Unlimited liability", "critical" if vendor else "high", unlimited,
            "Ask for a cap (commonly 12 months' fees), with carve-outs only for fraud, "
            "confidentiality and data breaches.")
    elif cap:
        months = find(r"(fees|amounts?)\s+(paid|payable)\s+.{0,60}?(\d{1,2})\s*(\(\w+\)\s*)?"
                      r"months")
        add("Liability cap", "info", cap,
            "Check the cap covers your realistic loss, and that it is mutual.")
        if months:
            terms.append(KeyTerm(term="Liability cap", value=f"{months.group(3)} months of "
                                                             "fees"))
    else:
        missing.append("No limitation-of-liability clause found.")

    # --- indemnity
    indem = find(r"(shall|will|agrees? to)\s+(defend,?\s+)?indemnify|hold harmless")
    if indem:
        mutual = find(r"each party (shall|will|agrees to) (defend,?\s+)?indemnify|mutual(ly)? "
                      r"indemnif")
        add("Indemnity", "low" if mutual else "medium", indem,
            "Make indemnities mutual and limited to third-party claims; confirm they sit under "
            "the liability cap or are deliberately excluded.")

    # --- unilateral changes & pricing
    uni = find(r"(may|reserves? the right to)\s+(modify|change|amend|update)\s+(these|this|the)"
               r"\s+(terms|agreement)|at (its|our) sole discretion")
    if uni:
        add("Unilateral changes", "high" if not vendor else "low", uni,
            "Require written notice and the right to terminate without penalty if terms "
            "change.")
    price = find(r"(increase|adjust|raise)\s+(the\s+)?(fees|prices?|charges|rates)|price "
                 r"increase|\bCPI\b|consumer price index")
    if price:
        pct = find(r"(not|no more than|shall not) exceed\s+(\d{1,2}(\.\d)?)\s*%")
        add("Price increases", "low" if pct else "medium", price,
            "Cap annual increases (e.g. the lower of CPI or 5%) with 60 days' notice."
            if not pct else "An increase cap is present; check it applies at every renewal.")
        if pct:
            terms.append(KeyTerm(term="Price increase cap", value=f"{pct.group(2)}%"))

    # --- payment
    net = find(r"\bnet\s*(\d{1,3})\b|within\s+(\d{1,3})\s+days\s+(of|from|after)\s+(the\s+)?"
               r"(date of\s+)?(the\s+)?invoice")
    if net:
        days = net.group(1) or net.group(2)
        terms.append(KeyTerm(term="Payment terms", value=f"{days} days"))
        if vendor and int(days) > 60:
            add("Long payment terms", "medium", net, "Over 60 days hurts your cash flow; "
                "negotiate net 30 or an early-payment discount.")
    late = find(r"(interest|late (payment )?(fee|charge))\D{0,60}?(\d{1,2}(\.\d+)?)\s*%\s*"
                r"(per|a|each)?\s*(month|annum|year)?")
    if late:
        rate = float(late.group(4))
        monthly = (late.group(7) or "").lower().startswith("month")
        sev = "medium" if (monthly and rate >= 1.5 and not vendor) else "info"
        add("Late-payment interest", sev, late,
            "High monthly interest compounds fast; agree a statutory or lower rate."
            if sev == "medium" else "Note the late-payment terms in your AP process.")

    # --- IP, exclusivity, restrictive covenants
    ip = find(r"assigns?\s+(to\s+\w+\s+)?all\s+(right|rights),?\s+title|work(s)? made for hire|"
              r"shall (be|become) the (sole |exclusive )?property of")
    if ip:
        add("IP assignment", "high" if vendor else "info", ip,
            "Keep ownership of your pre-existing IP and tools; assign only bespoke "
            "deliverables, after payment." if vendor else
            "Good for you as the buyer: confirm it covers all deliverables.")
    lic = find(r"(perpetual|irrevocable|worldwide)[\w ,-]{0,40}licen[cs]e\s+to\s+(use|"
               r"exploit)\s+(your|customer)\s+(data|content)")
    if lic and not vendor:
        add("Broad licence to your data", "high", lic,
            "Limit the vendor's use of your data to providing the service.")
    excl = find(r"\bexclusive(ly)?\b(?! of)|shall not .{0,60}?(engage|use|work with) .{0,40}?"
                r"(competitor|other (supplier|vendor|provider))")
    if excl:
        add("Exclusivity", "medium", excl,
            "Limit exclusivity in scope, territory and time, or remove it.")
    nonsol = find(r"non-?solicit|shall not .{0,30}?solicit")
    if nonsol:
        add("Non-solicitation", "low", nonsol, "Keep it mutual and no longer than 12 months.")

    # --- data protection
    personal = find(r"personal (data|information)|customer data|\bPII\b")
    dpa = find(r"data processing (agreement|addendum)|\bDPA\b|\bGDPR\b|data protection (law|"
               r"legislation|act)|\bCCPA\b|\bDPDP\b")
    if personal and not dpa:
        add("Data protection terms", "medium", personal,
            "Personal data is mentioned but no data-processing terms were found. Ask for a "
            "DPA covering security, sub-processors, breach notice and deletion.")
    elif dpa:
        add("Data protection terms", "pass", dpa, "")
    breach = find(r"(notify|notice of)\s.{0,60}?(security|data)\s+(breach|incident)")
    if personal and not breach:
        missing.append("No breach-notification commitment found.")

    # --- disputes & law
    law = find(r"governed by (and construed in accordance with )?the laws? of\s+([A-Z][\w .,-]"
               r"{2,60}?)(\.|,|;| and| without)")
    if law:
        terms.append(KeyTerm(term="Governing law", value=law.group(2).strip()))
    arb = find(r"binding arbitration|waive\w*\s.{0,40}?jury|class action waiver")
    if arb:
        add("Arbitration / jury waiver", "low", arb,
            "Check the seat and cost of arbitration are practical for you.")
    ld = find(r"liquidated damages|penalt(y|ies)\s+(of|equal|in the amount)")
    if ld:
        add("Penalties / liquidated damages", "medium", ld,
            "Make sure the amounts are a genuine pre-estimate of loss and capped.")
    assign = find(r"may assign .{0,80}?without (the )?(prior )?(written )?consent")
    if assign:
        add("Assignment without consent", "low", assign,
            "Require consent, or at least notice and a right to terminate, on assignment.")
    conf = find(r"confidential\w*.{0,200}?(\d{1,2})\s*(\(\w+\)\s*)?years")
    if conf:
        terms.append(KeyTerm(term="Confidentiality period", value=f"{conf.group(1)} years"))

    score = min(100, sum(_WEIGHT[x.severity] for x in f) + 6 * len(missing))
    level: Literal["low", "moderate", "elevated", "high"] = (
        "high" if score >= 60 else "elevated" if score >= 35 else "moderate" if score >= 15
        else "low")
    return ContractOutput(
        risk_score=score, risk_level=level, findings=f, key_terms=terms,
        missing_protections=missing, word_count=len(t.split()),
        disclaimer="Automated pattern review, not legal advice. Clauses can be phrased in "
                   "ways these checks miss; have a lawyer review material contracts.")


# ======================================================================= carbon footprint
# Approximate default emission factors (kg CO2e per unit). They are typical published values
# for combustion and travel; replace them via factor_overrides with the official factors for
# your country and reporting year before you publish a report.
DEFAULT_FACTORS: dict[str, float] = {
    "natural_gas_kwh": 0.183,
    "diesel_litre": 2.68,
    "petrol_litre": 2.31,
    "car_km": 0.17,
    "flight_km": 0.15,
    "rail_km": 0.035,
}


class SpendItem(ToolInput):
    category: str = Field(min_length=1, max_length=80,
                          description="Purchase category, e.g. cloud hosting, office supplies.")
    amount: float = Field(ge=0, le=1e12, description="Spend in the period.")
    kg_per_unit: float = Field(ge=0, le=100,
                               description="Emission factor in kg CO2e per currency unit "
                                           "spent (from your supplier or a spend-based "
                                           "database).")


class CarbonInput(ToolInput):
    reporting_year: int = Field(ge=2000, le=2100, description="Year the activity data covers.")
    electricity_kwh: float = Field(default=0, ge=0, le=1e12, description="Electricity used, "
                                                                         "kWh.")
    grid_kg_per_kwh: float | None = Field(default=None, ge=0, le=2,
                                          description="Grid emission factor for your country "
                                                      "or utility, kg CO2e/kWh. Required with "
                                                      "electricity.")
    renewable_pct: float = Field(default=0, ge=0, le=100,
                                 description="Share of electricity on a renewable tariff or "
                                             "PPA, % (market-based scope 2).")
    natural_gas_kwh: float = Field(default=0, ge=0, le=1e12, description="Gas burned, kWh.")
    diesel_litres: float = Field(default=0, ge=0, le=1e10,
                                 description="Diesel in company vehicles or generators, litres.")
    petrol_litres: float = Field(default=0, ge=0, le=1e10,
                                 description="Petrol in company vehicles, litres.")
    car_km: float = Field(default=0, ge=0, le=1e10,
                          description="Business travel in employees' or rental cars, km.")
    flight_km: float = Field(default=0, ge=0, le=1e11, description="Business flights, "
                                                                   "passenger-km.")
    rail_km: float = Field(default=0, ge=0, le=1e10, description="Business rail travel, "
                                                                 "passenger-km.")
    spend_items: list[SpendItem] = Field(default_factory=list, max_length=100,
                                         description="Purchased goods and services with "
                                                     "spend-based factors (scope 3).")
    factor_overrides: dict[str, float] = Field(
        default_factory=dict, description="Replace default factors (kg CO2e per unit): "
                                          "natural_gas_kwh, diesel_litre, petrol_litre, "
                                          "car_km, flight_km, rail_km.")
    employees: int | None = Field(default=None, ge=1, le=10_000_000,
                                  description="Headcount, for tonnes per employee.")
    revenue: float | None = Field(default=None, gt=0, le=1e13,
                                  description="Revenue in the period, for intensity per "
                                              "million.")
    reduction_target_pct: float = Field(default=42, ge=0, le=100,
                                        description="Reduction target versus this year, %.")

    @field_validator("factor_overrides")
    @classmethod
    def _known(cls, v: dict[str, float]) -> dict[str, float]:
        unknown = set(v) - set(DEFAULT_FACTORS)
        if unknown:
            raise ValueError("unknown factor(s): " + ", ".join(sorted(unknown)))
        if any(x < 0 or x > 100 for x in v.values()):
            raise ValueError("factors must be between 0 and 100 kg CO2e per unit")
        return v

    @model_validator(mode="after")
    def _activity(self) -> CarbonInput:
        if self.electricity_kwh and self.grid_kg_per_kwh is None:
            raise ValueError("grid_kg_per_kwh is required when electricity_kwh is given")
        total = (self.electricity_kwh + self.natural_gas_kwh + self.diesel_litres
                 + self.petrol_litres + self.car_km + self.flight_km + self.rail_km
                 + sum(s.amount for s in self.spend_items))
        if total <= 0:
            raise ValueError("enter at least one activity (electricity, fuel, travel or spend)")
        return self


class EmissionLine(ToolOutput):
    source: str
    scope: Literal["scope_1", "scope_2", "scope_3"]
    activity: float
    unit: str
    factor: float
    factor_source: Literal["default", "override", "user"]
    tonnes: float
    share_pct: float


class CarbonLever(ToolOutput):
    lever: str
    tonnes_saved: float


class CarbonOutput(ToolOutput):
    reporting_year: int
    total_tonnes: float
    scope_1_tonnes: float
    scope_2_location_tonnes: float
    scope_2_market_tonnes: float
    scope_3_tonnes: float
    lines: list[EmissionLine]
    tonnes_per_employee: float | None
    tonnes_per_million_revenue: float | None
    target_total_tonnes: float
    levers: list[CarbonLever]
    levers_cover_target_pct: float
    insights: list[str]


class CarbonFootprintTool(Tool[CarbonInput, CarbonOutput]):
    name = "carbon_footprint"
    description = ("Estimate a business carbon footprint by GHG Protocol scope from activity "
                   "data: electricity (location- and market-based), gas, fuel, business "
                   "travel and spend-based purchases. Shows the biggest sources, intensity "
                   "per employee and revenue, and levers to reach a reduction target. Default "
                   "factors are approximate and can be overridden.")
    input_model = CarbonInput
    output_model = CarbonOutput
    category = "compliance"

    async def run(self, args: CarbonInput, ctx: ToolContext) -> CarbonOutput:
        return compute_footprint(args)


def compute_footprint(a: CarbonInput) -> CarbonOutput:
    fac = {**DEFAULT_FACTORS, **a.factor_overrides}

    def src(key: str) -> Literal["default", "override"]:
        return "override" if key in a.factor_overrides else "default"

    raw: list[tuple[str, Literal["scope_1", "scope_2", "scope_3"], float, str, float,
                    Literal["default", "override", "user"]]] = []
    if a.natural_gas_kwh:
        raw.append(("Natural gas", "scope_1", a.natural_gas_kwh, "kWh", fac["natural_gas_kwh"],
                    src("natural_gas_kwh")))
    if a.diesel_litres:
        raw.append(("Diesel", "scope_1", a.diesel_litres, "litre", fac["diesel_litre"],
                    src("diesel_litre")))
    if a.petrol_litres:
        raw.append(("Petrol", "scope_1", a.petrol_litres, "litre", fac["petrol_litre"],
                    src("petrol_litre")))
    loc = mkt = 0.0
    if a.electricity_kwh and a.grid_kg_per_kwh is not None:
        loc = a.electricity_kwh * a.grid_kg_per_kwh / 1000
        mkt = loc * (1 - a.renewable_pct / 100)
        raw.append(("Electricity (market-based)", "scope_2", a.electricity_kwh, "kWh",
                    a.grid_kg_per_kwh * (1 - a.renewable_pct / 100), "user"))
    if a.car_km:
        raw.append(("Business travel: car", "scope_3", a.car_km, "km", fac["car_km"],
                    src("car_km")))
    if a.flight_km:
        raw.append(("Business travel: flights", "scope_3", a.flight_km, "passenger-km",
                    fac["flight_km"], src("flight_km")))
    if a.rail_km:
        raw.append(("Business travel: rail", "scope_3", a.rail_km, "passenger-km",
                    fac["rail_km"], src("rail_km")))
    for s in a.spend_items:
        if s.amount:
            raw.append((f"Purchases: {s.category}", "scope_3", s.amount, "currency unit",
                        s.kg_per_unit, "user"))

    total = sum(act * f / 1000 for _, _, act, _, f, _ in raw)
    lines = sorted((EmissionLine(source=n, scope=sc, activity=_r(act, 2), unit=u,
                                 factor=_r(f, 4), factor_source=fs,
                                 tonnes=_r(act * f / 1000, 3),
                                 share_pct=_r(act * f / 1000 / total * 100 if total else 0, 1))
                    for n, sc, act, u, f, fs in raw), key=lambda x: -x.tonnes)
    s1 = sum(x.tonnes for x in lines if x.scope == "scope_1")
    s3 = sum(x.tonnes for x in lines if x.scope == "scope_3")

    levers: list[CarbonLever] = []
    if mkt > 0:
        levers.append(CarbonLever(lever="Switch to a 100% renewable electricity tariff",
                                  tonnes_saved=_r(mkt, 2)))
    if a.electricity_kwh and a.grid_kg_per_kwh:
        levers.append(CarbonLever(lever="Cut electricity use 15% (LEDs, HVAC schedules)",
                                  tonnes_saved=_r(mkt * 0.15 if mkt else 0, 2)))
    if a.natural_gas_kwh:
        levers.append(CarbonLever(lever="Replace gas heating with a heat pump (≈70% less)",
                                  tonnes_saved=_r(a.natural_gas_kwh * fac["natural_gas_kwh"]
                                                  / 1000 * 0.7, 2)))
    fuel_t = (a.diesel_litres * fac["diesel_litre"] + a.petrol_litres * fac["petrol_litre"]) \
        / 1000
    if fuel_t:
        levers.append(CarbonLever(lever="Electrify half the vehicle fleet",
                                  tonnes_saved=_r(fuel_t * 0.5 * 0.75, 2)))
    if a.flight_km:
        levers.append(CarbonLever(lever="Replace 30% of flights with video calls",
                                  tonnes_saved=_r(a.flight_km * 0.3 * fac["flight_km"] / 1000,
                                                  2)))
    levers = [lv for lv in levers if lv.tonnes_saved > 0]
    levers.sort(key=lambda lv: -lv.tonnes_saved)
    target_total = total * (1 - a.reduction_target_pct / 100)
    need = total - target_total
    # Levers overlap (efficiency then renewables), so count only the larger electricity lever.
    elec = [lv.tonnes_saved for lv in levers if "electricity" in lv.lever.lower()]
    lever_sum = (sum(lv.tonnes_saved for lv in levers) - sum(elec) + (max(elec) if elec else 0))
    cover = min(100.0, lever_sum / need * 100) if need > 0 else 100.0

    insights = [f"Estimated footprint for {a.reporting_year}: {total:,.1f} t CO2e "
                f"(scope 1 {s1:,.1f}, scope 2 {mkt:,.1f} market-based, scope 3 {s3:,.1f})."]
    if lines:
        insights.append(f"Largest source: {lines[0].source} ({lines[0].share_pct:.0f}%).")
    if a.renewable_pct and loc:
        insights.append(f"Your renewable tariff cuts scope 2 from {loc:,.1f} t (location-based) "
                        f"to {mkt:,.1f} t (market-based). Report both.")
    if levers:
        insights.append(f"The listed levers cover about {cover:.0f}% of the "
                        f"{a.reduction_target_pct:g}% reduction target.")
    if not a.spend_items:
        insights.append("Purchased goods and services are usually the largest part of scope "
                        "3. Add spend items with factors from your suppliers to complete it.")
    if any(x.factor_source == "default" for x in lines):
        insights.append("Some lines use approximate default factors. Replace them with your "
                        "government's official factors for the reporting year before "
                        "publishing.")
    return CarbonOutput(
        reporting_year=a.reporting_year, total_tonnes=_r(total, 2), scope_1_tonnes=_r(s1, 2),
        scope_2_location_tonnes=_r(loc, 2), scope_2_market_tonnes=_r(mkt, 2),
        scope_3_tonnes=_r(s3, 2), lines=lines,
        tonnes_per_employee=_r(total / a.employees, 2) if a.employees else None,
        tonnes_per_million_revenue=_r(total / (a.revenue / 1e6), 2) if a.revenue else None,
        target_total_tonnes=_r(target_total, 2), levers=levers,
        levers_cover_target_pct=_r(cover, 1), insights=insights)
