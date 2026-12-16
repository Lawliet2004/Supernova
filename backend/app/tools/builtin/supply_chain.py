"""Supply-chain and logistics tools.

Deterministic, dependency-free Python.

| tool               | technique                                                             |
|--------------------|-----------------------------------------------------------------------|
| supplier_scorecard | weighted OTIF/quality/cost/lead-time scores, tiers, Kraljic, HHI      |
| abc_xyz_analysis   | Pareto value classes x demand variability (CV), policy per cell        |
| route_optimizer    | haversine distances, sweep clustering, nearest neighbour + 2-opt      |
"""

from __future__ import annotations

import itertools
import math
import statistics
from collections import defaultdict
from typing import Literal
from urllib.parse import quote

from pydantic import Field, model_validator

from app.tools.base import Tool, ToolContext, ToolInput, ToolOutput


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


# ===================================================================== supplier scorecard
class Supplier(ToolInput):
    name: str = Field(min_length=1, max_length=120, description="Supplier name.")
    annual_spend: float = Field(ge=0, le=1e13, description="Spend with them over the last "
                                                           "year.")
    on_time_pct: float = Field(ge=0, le=100, description="Orders delivered on time and in "
                                                         "full (OTIF), %.")
    defect_rate_pct: float = Field(default=0, ge=0, le=100,
                                   description="Share of units or orders rejected, %.")
    price_change_pct: float = Field(default=0, ge=-100, le=1000,
                                    description="Price change vs last year, % (positive is "
                                                "an increase).")
    lead_time_days: float = Field(gt=0, le=730, description="Average order-to-delivery days.")
    responsiveness: int | None = Field(default=None, ge=1, le=5,
                                       description="Service and communication rating 1-5, "
                                                   "optional.")
    single_source: bool = Field(default=False, description="No qualified alternative "
                                                           "supplier exists.")
    country: str | None = Field(default=None, max_length=60, description="Country, optional.")


class ScoreWeights(ToolInput):
    delivery: float = Field(default=30, ge=0, le=100, description="Weight of on-time delivery.")
    quality: float = Field(default=30, ge=0, le=100, description="Weight of quality.")
    cost: float = Field(default=20, ge=0, le=100, description="Weight of price trend.")
    lead_time: float = Field(default=10, ge=0, le=100, description="Weight of lead time.")
    service: float = Field(default=10, ge=0, le=100, description="Weight of responsiveness.")


class SupplierInput(ToolInput):
    suppliers: list[Supplier] = Field(min_length=1, max_length=500,
                                      description="Suppliers with performance data.")
    weights: ScoreWeights = Field(default_factory=ScoreWeights,
                                  description="Criterion weights; default delivery 30, "
                                              "quality 30, cost 20, lead time 10, service 10.")

    @model_validator(mode="after")
    def _w(self) -> SupplierInput:
        w = self.weights
        if w.delivery + w.quality + w.cost + w.lead_time + w.service <= 0:
            raise ValueError("at least one weight must be positive")
        return self


class SupplierRow(ToolOutput):
    name: str
    score: float
    tier: Literal["Strategic partner", "Approved", "Improvement plan", "At risk"]
    delivery_score: float
    quality_score: float
    cost_score: float
    lead_time_score: float
    service_score: float
    spend_share_pct: float
    quadrant: Literal["Strategic", "Leverage", "Bottleneck", "Non-critical"]
    actions: list[str]


class SupplierOutput(ToolOutput):
    suppliers: list[SupplierRow]
    total_spend: float
    spend_hhi: float
    concentration: Literal["low", "moderate", "high"]
    country_shares: dict[str, float]
    at_risk_spend: float
    insights: list[str]


class SupplierScorecardTool(Tool[SupplierInput, SupplierOutput]):
    name = "supplier_scorecard"
    description = ("Score suppliers on delivery (OTIF), quality, price trend, lead time and "
                   "service with adjustable weights; tier them, place them on a Kraljic "
                   "spend-vs-risk matrix, measure spend concentration (HHI, single-source and "
                   "country exposure) and list actions per supplier.")
    input_model = SupplierInput
    output_model = SupplierOutput
    category = "supply_chain"

    async def run(self, args: SupplierInput, ctx: ToolContext) -> SupplierOutput:
        return score_suppliers(args)


def _clamp(x: float) -> float:
    return max(0.0, min(100.0, x))


def score_suppliers(a: SupplierInput) -> SupplierOutput:
    w = a.weights
    wsum = w.delivery + w.quality + w.cost + w.lead_time + w.service
    total = sum(s.annual_spend for s in a.suppliers)
    best_lt = min(s.lead_time_days for s in a.suppliers)
    med_lt = statistics.median(s.lead_time_days for s in a.suppliers)
    med_spend = statistics.median(s.annual_spend for s in a.suppliers)
    rows: list[SupplierRow] = []
    at_risk = 0.0
    for s in a.suppliers:
        d = _clamp(s.on_time_pct)
        q = _clamp(100 - s.defect_rate_pct * 10)
        c = _clamp(70 - 6 * s.price_change_pct)
        lt = _clamp(100 * best_lt / s.lead_time_days)
        sv = (s.responsiveness - 1) / 4 * 100 if s.responsiveness else 50.0
        score = (d * w.delivery + q * w.quality + c * w.cost + lt * w.lead_time
                 + sv * w.service) / wsum
        tier: Literal["Strategic partner", "Approved", "Improvement plan", "At risk"] = (
            "Strategic partner" if score >= 85 else "Approved" if score >= 70
            else "Improvement plan" if score >= 55 else "At risk")
        risky = s.single_source or score < 70 or s.lead_time_days > 1.5 * med_lt
        big = s.annual_spend >= med_spend if len(a.suppliers) > 1 else True
        quad: Literal["Strategic", "Leverage", "Bottleneck", "Non-critical"] = (
            "Strategic" if big and risky else "Leverage" if big
            else "Bottleneck" if risky else "Non-critical")
        if score < 70:
            at_risk += s.annual_spend
        acts: list[str] = []
        if d < 90:
            acts.append(f"On-time {s.on_time_pct:g}%: agree an OTIF target with penalties "
                        "or buffer stock.")
        if s.defect_rate_pct >= 2:
            acts.append(f"Defects {s.defect_rate_pct:g}%: require a corrective-action plan "
                        "and incoming inspection.")
        if s.price_change_pct >= 5:
            acts.append(f"Price up {s.price_change_pct:g}%: benchmark and re-quote, or index "
                        "prices to input costs.")
        if s.single_source:
            acts.append("Single source: qualify a second supplier.")
        if quad == "Leverage":
            acts.append("Leverage spend: consolidate volume and negotiate.")
        rows.append(SupplierRow(name=s.name, score=_r(score, 1), tier=tier,
                                delivery_score=_r(d, 1), quality_score=_r(q, 1),
                                cost_score=_r(c, 1), lead_time_score=_r(lt, 1),
                                service_score=_r(sv, 1),
                                spend_share_pct=_r(s.annual_spend / total * 100, 1)
                                if total else 0.0, quadrant=quad, actions=acts))
    rows.sort(key=lambda r: (-r.score, r.name))
    hhi = sum((s.annual_spend / total * 100) ** 2 for s in a.suppliers) if total else 0.0
    conc: Literal["low", "moderate", "high"] = (
        "high" if hhi > 2500 else "moderate" if hhi > 1500 else "low")
    countries: dict[str, float] = defaultdict(float)
    for s in a.suppliers:
        if s.country and total:
            countries[s.country] += s.annual_spend / total * 100
    shares = {k: _r(v, 1) for k, v in sorted(countries.items(), key=lambda kv: -kv[1])}
    ins = [f"{len(rows)} supplier(s), {total:,.0f} spend. Best: {rows[0].name} "
           f"({rows[0].score:.0f}/100); weakest: {rows[-1].name} ({rows[-1].score:.0f}/100)."]
    if at_risk and total:
        ins.append(f"{at_risk:,.0f} ({at_risk / total * 100:.0f}% of spend) sits with "
                   "suppliers below 70/100.")
    if conc == "high":
        ins.append(f"Spend is highly concentrated (HHI {hhi:,.0f}): a single failure would "
                   "hurt. Dual-source critical items.")
    single = [s.name for s in a.suppliers if s.single_source]
    if single:
        ins.append("Single-source exposure: " + ", ".join(single[:6]) + ".")
    if shares:
        top_c, top_v = next(iter(shares.items()))
        if top_v >= 60 and len(a.suppliers) > 1:
            ins.append(f"{top_v:.0f}% of spend comes from {top_c}: consider geographic "
                       "diversification against tariffs and disruption.")
    return SupplierOutput(suppliers=rows, total_spend=_r(total), spend_hhi=_r(hhi, 0),
                          concentration=conc, country_shares=shares, at_risk_spend=_r(at_risk),
                          insights=ins)


# ======================================================================= ABC-XYZ analysis
class Sku(ToolInput):
    sku: str = Field(min_length=1, max_length=80, description="Item code or name.")
    unit_value: float = Field(gt=0, le=1e9, description="Value per unit (cost or price).")
    demand: list[float] = Field(min_length=3, max_length=104,
                                description="Units sold or used per period, oldest first "
                                            "(e.g. 12 months).")

    @model_validator(mode="after")
    def _non_negative(self) -> Sku:
        if any(d < 0 for d in self.demand):
            raise ValueError("demand values must be zero or more")
        return self


class AbcXyzInput(ToolInput):
    items: list[Sku] = Field(min_length=2, max_length=5000, description="Items with demand "
                                                                        "history.")
    a_cutoff_pct: float = Field(default=80, gt=0, lt=100,
                                description="Cumulative value share that makes an item A.")
    b_cutoff_pct: float = Field(default=95, gt=0, lt=100,
                                description="Cumulative value share that ends class B.")
    x_max_cv: float = Field(default=0.5, gt=0, le=5,
                            description="Highest coefficient of variation for X (steady).")
    y_max_cv: float = Field(default=1.0, gt=0, le=10,
                            description="Highest coefficient of variation for Y; above is Z.")
    dead_periods: int = Field(default=3, ge=1, le=52,
                              description="Trailing periods with zero demand that mark dead "
                                          "stock.")

    @model_validator(mode="after")
    def _cuts(self) -> AbcXyzInput:
        if self.b_cutoff_pct <= self.a_cutoff_pct:
            raise ValueError("b_cutoff_pct must be above a_cutoff_pct")
        if self.y_max_cv <= self.x_max_cv:
            raise ValueError("y_max_cv must be above x_max_cv")
        return self


_POLICY: dict[str, str] = {
    "AX": "Automate replenishment; lean safety stock; consider vendor-managed inventory.",
    "AY": "Forecast carefully and review weekly; moderate safety stock.",
    "AZ": "High value, erratic: make or buy to order where possible; agree short lead times.",
    "BX": "Periodic automatic reorder; standard safety stock.",
    "BY": "Periodic review with seasonal forecasts.",
    "BZ": "Order to demand; keep buffer only for key customers.",
    "CX": "Bulk-order infrequently to cut ordering cost.",
    "CY": "Simple min/max rules; review quarterly.",
    "CZ": "Candidates to delist, or stock only on order.",
}


class SkuRow(ToolOutput):
    sku: str
    total_value: float
    value_share_pct: float
    cumulative_pct: float
    cv: float | None
    abc: Literal["A", "B", "C"]
    xyz: Literal["X", "Y", "Z"]
    cell: str
    dead_stock: bool
    policy: str


class Cell(ToolOutput):
    cell: str
    items: int
    value_share_pct: float
    policy: str


class AbcXyzOutput(ToolOutput):
    items: list[SkuRow]
    matrix: list[Cell]
    a_items_pct: float
    dead_stock: list[str]
    insights: list[str]


class AbcXyzTool(Tool[AbcXyzInput, AbcXyzOutput]):
    name = "abc_xyz_analysis"
    description = ("Classify inventory items by value (ABC, Pareto) and by demand stability "
                   "(XYZ, coefficient of variation) into a 9-cell matrix with a stocking "
                   "policy per cell, and flag dead stock. Use it to decide which items to "
                   "automate, watch closely, or delist.")
    input_model = AbcXyzInput
    output_model = AbcXyzOutput
    category = "supply_chain"

    async def run(self, args: AbcXyzInput, ctx: ToolContext) -> AbcXyzOutput:
        return abc_xyz(args)


def abc_xyz(a: AbcXyzInput) -> AbcXyzOutput:
    vals = [(it, sum(it.demand) * it.unit_value) for it in a.items]
    total = sum(v for _, v in vals)
    vals.sort(key=lambda t: (-t[1], t[0].sku))
    rows: list[SkuRow] = []
    cum = 0.0
    for it, v in vals:
        share = v / total * 100 if total else 0.0
        before = cum
        cum += share
        # An item is A if the cumulative share *before* it is under the cut-off, so the
        # item that crosses the line is still included.
        abc: Literal["A", "B", "C"] = ("A" if before < a.a_cutoff_pct else
                                       "B" if before < a.b_cutoff_pct else "C")
        mean = statistics.mean(it.demand)
        cv = statistics.pstdev(it.demand) / mean if mean else None
        xyz: Literal["X", "Y", "Z"] = ("Z" if cv is None or cv > a.y_max_cv else
                                       "Y" if cv > a.x_max_cv else "X")
        is_dead = all(d == 0 for d in it.demand[-a.dead_periods:])
        cell = abc + xyz
        rows.append(SkuRow(sku=it.sku, total_value=_r(v), value_share_pct=_r(share, 2),
                           cumulative_pct=_r(min(cum, 100.0), 2),
                           cv=_r(cv, 3) if cv is not None else None, abc=abc, xyz=xyz,
                           cell=cell, dead_stock=is_dead,
                           policy=("Dead stock: clear, return or write down." if is_dead
                                   else _POLICY[cell])))
    matrix: list[Cell] = []
    for cell in _POLICY:
        members = [r for r in rows if r.cell == cell]
        matrix.append(Cell(cell=cell, items=len(members),
                           value_share_pct=_r(sum(r.value_share_pct for r in members), 1),
                           policy=_POLICY[cell]))
    a_items = [r for r in rows if r.abc == "A"]
    dead = [r.sku for r in rows if r.dead_stock]
    a_pct = len(a_items) / len(rows) * 100
    ins = [f"{len(a_items)} item(s) ({a_pct:.0f}% of the range) make up "
           f"{sum(r.value_share_pct for r in a_items):.0f}% of value: focus forecasting and "
           "supplier attention there."]
    az = [r.sku for r in rows if r.cell == "AZ"]
    if az:
        ins.append(f"{len(az)} high-value item(s) have erratic demand (AZ): "
                   + ", ".join(az[:5]) + ". These carry the most stock-out and over-stock "
                   "risk.")
    cz = [r for r in rows if r.cell == "CZ"]
    if cz:
        ins.append(f"{len(cz)} item(s) are low value and erratic (CZ): review them for "
                   "delisting to simplify the range.")
    if dead:
        ins.append(f"{len(dead)} item(s) had no demand in the last {a.dead_periods} periods.")
    return AbcXyzOutput(items=rows, matrix=matrix, a_items_pct=_r(a_pct, 1), dead_stock=dead,
                        insights=ins)


# ======================================================================= route optimizer
class Place(ToolInput):
    name: str = Field(min_length=1, max_length=120, description="Place name or address label.")
    lat: float = Field(ge=-90, le=90, description="Latitude in decimal degrees.")
    lon: float = Field(ge=-180, le=180, description="Longitude in decimal degrees.")


class Stop(Place):
    service_minutes: float = Field(default=10, ge=0, le=600,
                                   description="Minutes spent at the stop.")
    demand: float = Field(default=1, ge=0, le=1e6,
                          description="Load the stop takes (parcels, kg), for capacity.")


class RouteInput(ToolInput):
    depot: Place = Field(description="Where vehicles start (and return).")
    stops: list[Stop] = Field(min_length=1, max_length=150, description="Places to visit.")
    vehicles: int = Field(default=1, ge=1, le=20, description="Vehicles or drivers available.")
    vehicle_capacity: float | None = Field(default=None, gt=0, le=1e7,
                                           description="Load each vehicle can carry, optional.")
    return_to_depot: bool = Field(default=True, description="Whether vehicles end at the "
                                                            "depot.")
    avg_speed_kmh: float = Field(default=30, gt=1, le=150,
                                 description="Average driving speed including traffic.")
    road_factor: float = Field(default=1.3, ge=1, le=3,
                               description="Road distance / straight-line distance ratio.")


class Route(ToolOutput):
    vehicle: int
    stops: list[str]
    distance_km: float
    drive_minutes: float
    service_minutes: float
    total_minutes: float
    load: float
    maps_url: str | None


class RouteOutput(ToolOutput):
    routes: list[Route]
    total_distance_km: float
    naive_distance_km: float
    savings_pct: float
    longest_route_minutes: float
    unassigned: list[str]
    insights: list[str]


class RouteOptimizerTool(Tool[RouteInput, RouteOutput]):
    name = "route_optimizer"
    description = ("Plan delivery or field-visit routes from coordinates: splits stops across "
                   "vehicles (sweep by direction, respecting capacity), orders each route "
                   "with nearest-neighbour plus 2-opt, and reports distance, drive and "
                   "service time per route, savings versus the given order, and a Google "
                   "Maps link for short routes. Distances are estimates (straight line x road "
                   "factor).")
    input_model = RouteInput
    output_model = RouteOutput
    category = "supply_chain"

    async def run(self, args: RouteInput, ctx: ToolContext) -> RouteOutput:
        return optimize_routes(args)


def haversine_km(a: Place, b: Place) -> float:
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0088 * math.asin(min(1.0, math.sqrt(h)))


def _path_len(order: list[int], dist: list[list[float]], closed: bool) -> float:
    # Index 0 is the depot; order lists stop indexes (1..n).
    seq = [0, *order, 0] if closed else [0, *order]
    return sum(dist[i][j] for i, j in itertools.pairwise(seq))


def _two_opt(order: list[int], dist: list[list[float]], closed: bool) -> list[int]:
    """Reverse segments while that shortens the path. O(n^2) per pass via edge deltas."""
    best = order[:]
    m = len(best)
    improved = True
    rounds = 0
    while improved and rounds < 50:
        improved = False
        rounds += 1
        for i in range(m - 1):
            a = best[i - 1] if i else 0
            for j in range(i + 1, m):
                b, c = best[i], best[j]
                if j + 1 < m:
                    d: int | None = best[j + 1]
                else:
                    d = 0 if closed else None
                old = dist[a][b] + (dist[c][d] if d is not None else 0.0)
                new = dist[a][c] + (dist[b][d] if d is not None else 0.0)
                if new < old - 1e-9:
                    best[i:j + 1] = best[i:j + 1][::-1]
                    improved = True
    return best


def _nearest(stops: list[int], dist: list[list[float]]) -> list[int]:
    left, order, cur = set(stops), [], 0
    while left:
        nxt = min(left, key=lambda k: (dist[cur][k], k))
        order.append(nxt)
        left.remove(nxt)
        cur = nxt
    return order


def _maps_url(points: list[Place]) -> str | None:
    if len(points) > 11:
        return None
    path = "/".join(quote(f"{p.lat:.6f},{p.lon:.6f}") for p in points)
    return f"https://www.google.com/maps/dir/{path}"


def optimize_routes(a: RouteInput) -> RouteOutput:
    pts: list[Place] = [a.depot, *a.stops]
    n = len(pts)
    dist = [[haversine_km(pts[i], pts[j]) * a.road_factor for j in range(n)] for i in range(n)]
    closed = a.return_to_depot
    unassigned: list[str] = []
    cap = a.vehicle_capacity
    idx = list(range(1, n))
    if cap is not None:
        too_big = [i for i in idx if a.stops[i - 1].demand > cap]
        unassigned = [a.stops[i - 1].name for i in too_big]
        idx = [i for i in idx if i not in too_big]
    # Sweep: sort stops by bearing from the depot, then cut into vehicle groups.
    idx.sort(key=lambda i: (math.atan2(pts[i].lat - a.depot.lat, pts[i].lon - a.depot.lon), i))
    groups: list[list[int]] = []
    if a.vehicles == 1 and cap is None:
        groups = [idx]
    else:
        per = math.ceil(len(idx) / a.vehicles) if idx else 0
        cur: list[int] = []
        load = 0.0
        for i in idx:
            d = a.stops[i - 1].demand
            if cur and ((cap is not None and load + d > cap) or
                        (cap is None and len(cur) >= per)):
                groups.append(cur)
                cur, load = [], 0.0
            cur.append(i)
            load += d
        if cur:
            groups.append(cur)
        while len(groups) > a.vehicles:
            extra = groups.pop()
            unassigned.extend(a.stops[i - 1].name for i in extra)
    routes: list[Route] = []
    total = 0.0
    for v, g in enumerate(groups, 1):
        order = _two_opt(_nearest(g, dist), dist, closed)
        km = _path_len(order, dist, closed)
        total += km
        drive = km / a.avg_speed_kmh * 60
        service = sum(a.stops[i - 1].service_minutes for i in order)
        seq = [a.depot, *(pts[i] for i in order)] + ([a.depot] if closed else [])
        routes.append(Route(vehicle=v, stops=[pts[i].name for i in order], distance_km=_r(km),
                            drive_minutes=_r(drive, 1), service_minutes=_r(service, 1),
                            total_minutes=_r(drive + service, 1),
                            load=_r(sum(a.stops[i - 1].demand for i in order)),
                            maps_url=_maps_url(seq)))
    # Baseline: the same vehicle split, but each route visits stops in the order given.
    naive = sum(_path_len(sorted(g), dist, closed) for g in groups)
    savings = (naive - total) / naive * 100 if naive else 0.0
    longest = max((r.total_minutes for r in routes), default=0.0)
    ins = [f"{len(routes)} route(s), {total:,.1f} km in total; the longest takes about "
           f"{longest / 60:.1f} h including stops."]
    if savings > 1:
        ins.append(f"{savings:.0f}% shorter than visiting stops in the order given "
                   f"({naive:,.1f} km).")
    if unassigned:
        ins.append(f"{len(unassigned)} stop(s) could not be assigned (capacity or vehicle "
                   "count): " + ", ".join(unassigned[:5]) + ".")
    if len(routes) > 1:
        spread = max(r.total_minutes for r in routes) - min(r.total_minutes for r in routes)
        if spread > 60:
            ins.append(f"Route lengths differ by {spread:.0f} minutes; move edge stops "
                       "between neighbouring routes to balance drivers.")
    ins.append("Distances are straight-line estimates scaled by the road factor; check "
               "traffic, one-way streets and delivery windows before dispatch.")
    return RouteOutput(routes=routes, total_distance_km=_r(total), naive_distance_km=_r(naive),
                       savings_pct=_r(savings, 1), longest_route_minutes=_r(longest, 1),
                       unassigned=unassigned, insights=ins)
