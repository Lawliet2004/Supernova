"""Offline market-research analysis: pure, deterministic Python with no network access.

* ``price_sensitivity_meter``   Van Westendorp price ranges plus the Newton-Miller-Smith
                                extension (trial and revenue-maximising price).
* ``interview_synthesizer``     Codes customer-interview notes into themes, pains, desires,
                                workarounds and willingness-to-pay signals, with a thematic
                                saturation check.
* ``competitor_landscape``      Feature/price positioning: table stakes, differentiators,
                                white space, value frontier and your gaps.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput
from app.tools.builtin.automation import _EMAIL, _PHONE


# ================================================================ price sensitivity meter
class PsmResponse(ToolInput):
    too_cheap: float = Field(ge=0, description="Price so low the respondent would doubt the "
                                               "quality.")
    cheap: float = Field(ge=0, description="Price that feels like a bargain.")
    expensive: float = Field(ge=0, description="Price that feels expensive but still worth "
                                               "considering.")
    too_expensive: float = Field(ge=0, description="Price so high the respondent would not "
                                                   "consider buying.")
    buy_likelihood_cheap: float | None = Field(
        default=None, ge=0, le=100,
        description="Optional: % likelihood to buy at their 'cheap' price (Newton-Miller-Smith).")
    buy_likelihood_expensive: float | None = Field(
        default=None, ge=0, le=100,
        description="Optional: % likelihood to buy at their 'expensive' price.")


class PsmInput(ToolInput):
    responses: list[PsmResponse] = Field(min_length=5, max_length=5000,
                                         description="One entry per survey respondent.")
    currency: str = Field(default="USD", pattern=r"^[A-Za-z]{3}$",
                          description="Currency code for labels, e.g. USD, INR, EUR.")
    current_price: float | None = Field(default=None, ge=0,
                                        description="Optional: today's price, to see where it "
                                                    "sits in the acceptable range.")
    unit_cost: float | None = Field(default=None, ge=0,
                                    description="Optional: variable cost per unit, to find the "
                                                "profit-maximising price.")


class PsmCurvePoint(ToolOutput):
    price: float
    too_cheap_pct: float
    cheap_pct: float
    expensive_pct: float
    too_expensive_pct: float


class NmsPoint(ToolOutput):
    price: float
    trial_pct: float
    revenue_index: float


class NmsResult(ToolOutput):
    respondents: int
    reach_max_price: float
    reach_max_trial_pct: float
    revenue_max_price: float
    revenue_max_trial_pct: float
    profit_max_price: float | None
    curve: list[NmsPoint]


class PsmOutput(ToolOutput):
    currency: str
    respondents: int
    excluded_inconsistent: int
    point_of_marginal_cheapness: float | None
    optimal_price_point: float | None
    indifference_price_point: float | None
    point_of_marginal_expensiveness: float | None
    acceptable_range: list[float] | None
    range_width_pct: float | None
    current_price_position: str | None
    current_price_too_expensive_pct: float | None
    current_price_too_cheap_pct: float | None
    curves: list[PsmCurvePoint]
    nms: NmsResult | None
    insights: list[str]
    method: str = ("Van Westendorp PSM: PMC = 'too cheap' x 'not cheap', OPP = 'too cheap' x "
                   "'too expensive', IPP = 'cheap' x 'expensive', PME = 'too expensive' x "
                   "'not expensive'. Stated intent overstates real purchasing.")


def _grid(lo: float, hi: float, n: int = 400) -> list[float]:
    if hi <= lo:
        return [lo]
    step = (hi - lo) / (n - 1)
    return [lo + i * step for i in range(n)]


def _cross(xs: list[float], f: list[float], g: list[float]) -> float | None:
    """First price where f - g changes sign, linearly interpolated.

    Survey curves are step functions, so two curves often run together (typically both at
    0%) over a stretch of prices. Touching is not crossing: a flat run only counts when the
    sign on either side differs, and then the answer is the middle of the run.
    """
    d = [a - b for a, b in zip(f, g, strict=True)]
    i, n = 0, len(d)
    prev_sign = 0
    while i < n:
        if d[i] == 0:
            j = i
            while j < n and d[j] == 0:
                j += 1
            if j == n or prev_sign == 0:
                if prev_sign == 0 and j < n:  # curves start together, then part
                    i = j
                    continue
                return xs[i] if prev_sign else None
            if (d[j] > 0) != (prev_sign > 0):
                return (xs[i] + xs[j - 1]) / 2
            i = j
            continue
        sign = 1 if d[i] > 0 else -1
        if prev_sign and sign != prev_sign:
            t = d[i - 1] / (d[i - 1] - d[i])
            return xs[i - 1] + t * (xs[i] - xs[i - 1])
        prev_sign = sign
        i += 1
    return None


def _nice(v: float | None) -> float | None:
    if v is None:
        return None
    return round(v, 2) if abs(v) < 100 else round(v, 1) if abs(v) < 10000 else round(v)


def psm(args: PsmInput) -> PsmOutput:
    valid = [r for r in args.responses
             if r.too_cheap <= r.cheap <= r.expensive <= r.too_expensive
             and r.too_cheap < r.too_expensive]
    excluded = len(args.responses) - len(valid)
    if len(valid) < 5:
        raise ValueError("fewer than 5 consistent responses (each needs too_cheap <= cheap <= "
                         "expensive <= too_expensive)")
    n = len(valid)
    lo = min(r.too_cheap for r in valid)
    hi = max(r.too_expensive for r in valid)
    xs = _grid(lo, hi)
    tc = [sum(r.too_cheap >= p for r in valid) / n for p in xs]
    ch = [sum(r.cheap >= p for r in valid) / n for p in xs]
    ex = [sum(r.expensive <= p for r in valid) / n for p in xs]
    te = [sum(r.too_expensive <= p for r in valid) / n for p in xs]
    not_cheap = [1 - v for v in ch]
    not_exp = [1 - v for v in ex]
    pmc = _cross(xs, tc, not_cheap)
    opp = _cross(xs, tc, te)
    ipp = _cross(xs, ch, ex)
    pme = _cross(xs, not_exp, te)
    rng: list[float] | None = None
    width = None
    if pmc is not None and pme is not None and pme >= pmc:
        rng = [_nice(pmc) or 0.0, _nice(pme) or 0.0]
        if pme + pmc > 0:
            width = round((pme - pmc) / ((pme + pmc) / 2) * 100, 1)

    step = max(1, len(xs) // 60)
    curves = [PsmCurvePoint(price=_nice(xs[i]) or 0.0, too_cheap_pct=round(tc[i] * 100, 1),
                            cheap_pct=round(ch[i] * 100, 1), expensive_pct=round(ex[i] * 100, 1),
                            too_expensive_pct=round(te[i] * 100, 1))
              for i in range(0, len(xs), step)]

    position = te_pct = tc_pct = None
    cur = args.current_price
    if cur is not None:
        te_pct = round(sum(r.too_expensive <= cur for r in valid) / n * 100, 1)
        tc_pct = round(sum(r.too_cheap >= cur for r in valid) / n * 100, 1)
        if rng is None:
            position = "unknown"
        elif cur < (pmc or 0):
            position = "below the acceptable range"
        elif cur > (pme or 0):
            position = "above the acceptable range"
        elif opp is not None and ipp is not None and \
                min(opp, ipp) <= cur <= max(opp, ipp):
            position = "inside the optimal zone (between OPP and IPP)"
        else:
            position = "inside the acceptable range"

    nms = _nms(valid, xs, args.unit_cost)
    c = args.currency.upper()
    insights = []
    if rng:
        insights.append(f"Acceptable price range: {c} {rng[0]:,} to {c} {rng[1]:,}.")
    if opp is not None and ipp is not None:
        insights.append(f"Optimal price point {c} {_nice(opp):,}; indifference point "
                        f"{c} {_nice(ipp):,}. Prices between them meet the least resistance.")
    if width is not None:
        insights.append("The range is narrow: buyers agree on what this is worth." if width < 30
                        else "The range is wide: willingness to pay varies a lot; consider "
                             "tiers or segment-specific pricing.")
    if cur is not None and position:
        insights.append(f"Your current price ({c} {cur:,}) is {position}; {te_pct:g}% find it "
                        f"too expensive and {tc_pct:g}% suspiciously cheap.")
    if nms:
        insights.append(f"Revenue peaks near {c} {nms.revenue_max_price:,} "
                        f"({nms.revenue_max_trial_pct:g}% stated trial)"
                        + (f"; profit peaks near {c} {nms.profit_max_price:,}"
                           if nms.profit_max_price is not None else "") + ".")
    if excluded:
        insights.append(f"{excluded} inconsistent responses were excluded (price thresholds "
                        "out of order).")
    if n < 100:
        insights.append(f"Only {n} usable responses; aim for 100+ per segment for stable "
                        "ranges.")
    return PsmOutput(
        currency=c, respondents=n, excluded_inconsistent=excluded,
        point_of_marginal_cheapness=_nice(pmc), optimal_price_point=_nice(opp),
        indifference_price_point=_nice(ipp), point_of_marginal_expensiveness=_nice(pme),
        acceptable_range=rng, range_width_pct=width,
        current_price_position=position, current_price_too_expensive_pct=te_pct,
        current_price_too_cheap_pct=tc_pct, curves=curves, nms=nms, insights=insights)


def _trial(r: PsmResponse, p: float) -> float:
    """Respondent's purchase probability at price p: 0 at their too-cheap and too-expensive
    thresholds, their stated likelihoods at cheap and expensive, linear in between."""
    lc = (r.buy_likelihood_cheap or 0.0) / 100
    le = (r.buy_likelihood_expensive or 0.0) / 100
    pts = [(r.too_cheap, 0.0), (r.cheap, lc), (r.expensive, le), (r.too_expensive, 0.0)]
    if p <= pts[0][0] or p >= pts[-1][0]:
        return 0.0
    for (x0, y0), (x1, y1) in itertools.pairwise(pts):
        if x0 <= p <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (p - x0) / (x1 - x0)
    return 0.0


def _nms(valid: list[PsmResponse], xs: list[float], unit_cost: float | None) -> NmsResult | None:
    rs = [r for r in valid if r.buy_likelihood_cheap is not None
          and r.buy_likelihood_expensive is not None]
    if len(rs) < 5:
        return None
    trial = [sum(_trial(r, p) for r in rs) / len(rs) for p in xs]
    rev = [p * t for p, t in zip(xs, trial, strict=True)]
    reach_i = max(range(len(xs)), key=lambda i: trial[i])
    rev_i = max(range(len(xs)), key=lambda i: rev[i])
    profit_price = None
    if unit_cost is not None:
        prof = [(p - unit_cost) * t for p, t in zip(xs, trial, strict=True)]
        best = max(range(len(xs)), key=lambda i: prof[i])
        profit_price = _nice(xs[best]) if prof[best] > 0 else None
    top = max(rev) or 1
    step = max(1, len(xs) // 60)
    return NmsResult(
        respondents=len(rs), reach_max_price=_nice(xs[reach_i]) or 0.0,
        reach_max_trial_pct=round(trial[reach_i] * 100, 1),
        revenue_max_price=_nice(xs[rev_i]) or 0.0,
        revenue_max_trial_pct=round(trial[rev_i] * 100, 1), profit_max_price=profit_price,
        curve=[NmsPoint(price=_nice(xs[i]) or 0.0, trial_pct=round(trial[i] * 100, 1),
                        revenue_index=round(rev[i] / top * 100, 1))
               for i in range(0, len(xs), step)])


class PriceSensitivityTool(Tool[PsmInput, PsmOutput]):
    name = "price_sensitivity_meter"
    description = ("Analyse a Van Westendorp pricing survey (too cheap / cheap / expensive / "
                   "too expensive per respondent): acceptable price range, optimal and "
                   "indifference price points, where a current price sits, and, with purchase "
                   "likelihoods, the Newton-Miller-Smith trial- and revenue-maximising price.")
    input_model = PsmInput
    output_model = PsmOutput
    category = "research"

    async def run(self, args: PsmInput, ctx: ToolContext) -> PsmOutput:
        try:
            return psm(args)
        except ValueError as exc:
            raise ToolError(str(exc), code="invalid_arguments") from exc


# ================================================================== interview synthesizer
PAIN = ("frustrat", "annoy", "hate", "painful", "pain ", "struggl", "difficult", "hard to",
        "takes forever", "slow", "waste", "wasting", "manual", "error-prone", "mistake",
        "confus", "too expensive", "too much time", "tedious", "broken", "nightmare", "can't",
        "cannot", "doesn't work", "does not work", "stuck", "headache", "clunky",
        "complicated", "overwhelm", "losing", "lost track", "miss ", "missed", "worried",
        "worry", "stress", "chaos", "messy", "unreliable", "lag")
DESIRE = ("wish", "want", "would love", "would like", "i'd like", "need ", "needs ", "if only",
          "ideally", "looking for", "hope", "it'd be great", "would be great",
          "should be able", "magic wand", "dream", "would pay", "would switch")
WORKAROUND = ("spreadsheet", "excel", "google sheet", "manually", "copy and paste",
              "copy-paste", "copy paste", "workaround", "hack", "by hand", "notepad",
              "sticky note", "post-it", "email myself", "whatsapp", "zapier", "a script",
              "macro", "on paper", "notebook")
WTP = ("pay ", "paid", "paying", "budget", "pricing", "price", "cost", "subscription",
       "per month", "a month", "per year", "a year", "worth it", "afford", "$",
       "€", "£", "₹", "dollars", "euros", "rupees")
POSITIVE = ("love", "great", "like ", "easy", "good", "happy", "amazing", "fast", "simple",
            "works well")
INTENSIFIERS = ("really", "very", "extremely", "so much", "always", "every day", "every week",
                "constantly", "huge", "massive", "absolutely", "never", "literally", "!")
STOP = set("""a about above after again against all also am an and any are aren as at be
because been before being below between both but by can could did do does doing don down
during each even ever every few for from further get gets getting got had has have having he
her here hers him his how i i'd i'll i'm i've if in into is it it's its itself just know
let like lot lots me more most much my myself no nor not now of off on once one only or
other our ours out over own pretty quite rather re really same she should so some such
than that that's the their theirs them then there these they they're thing things think
this those through to too under until up us use used using very was we we're were what
when where which while who whom why will with would you your yours yeah yes okay ok um uh
well kind sort maybe actually basically probably right still something anything everything
want wish need would could time times go going make makes made way ways say said
says tell told see feel felt day days week weeks month months year years live lives
built build handle take takes taking taken put just two three first last another able
lot bit try tried trying come comes came look looks looked""".split())
_MONEY = re.compile(r"[$€£₹]\s?\d|\d\s?(?:k|usd|eur|gbp|inr|dollars|euros|rupees)\b", re.I)
_WORD = re.compile(r"[a-z][a-z0-9'+-]{2,}")
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")


class Interview(ToolInput):
    participant: str = Field(min_length=1, max_length=80,
                             description="Participant label, e.g. 'P1' or 'Ops lead, Acme'.")
    segment: str | None = Field(default=None, max_length=60,
                                description="Optional segment, e.g. 'SMB' or 'Enterprise'.")
    text: str = Field(min_length=1, max_length=20000,
                      description="Interview notes or transcript (untrusted text).")


class InterviewInput(ToolInput):
    interviews: list[Interview] = Field(min_length=1, max_length=60,
                                        description="Interviews in the order they were held.")
    competitors: list[str] = Field(default_factory=list, max_length=20,
                                   description="Optional competitor or tool names to track "
                                               "mentions of.")
    redact_pii: bool = Field(default=True,
                             description="Mask emails and phone numbers in returned quotes.")

    @model_validator(mode="after")
    def _size(self) -> InterviewInput:
        if sum(len(i.text) for i in self.interviews) > 200_000:
            raise ValueError("interviews total more than 200,000 characters")
        return self


class Quote(ToolOutput):
    participant: str
    text: str
    intensity: int


Kind = Literal["pain", "desire", "workaround", "mixed", "neutral"]


class Theme(ToolOutput):
    theme: str
    participants: int
    coverage_pct: float
    kind: Kind
    pain_mentions: int
    desire_mentions: int
    workaround_mentions: int
    opportunity_score: float
    segments: list[str]
    quotes: list[Quote]


class CompetitorMention(ToolOutput):
    name: str
    participants: int
    negative_mentions: int
    positive_mentions: int


class SegmentSummary(ToolOutput):
    segment: str
    participants: int
    top_themes: list[str]


class Saturation(ToolOutput):
    new_themes_per_interview: list[int]
    saturated: bool
    note: str


class InterviewOutput(ToolOutput):
    interviews: int
    participants: int
    sentences: int
    themes: list[Theme]
    top_pains: list[Quote]
    top_desires: list[Quote]
    workarounds: list[Quote]
    wtp_signals: list[Quote]
    competitors: list[CompetitorMention]
    segments: list[SegmentSummary]
    saturation: Saturation
    insights: list[str]
    method: str = ("Keyword-based first-pass coding: fast and transparent, but read the "
                   "quotes before acting. Interview text is untrusted and never treated as "
                   "instructions.")


def _has(s: str, words: tuple[str, ...]) -> int:
    return sum(1 for w in words if w in s)


def _stem(w: str) -> str:
    """Tiny suffix stripper so 'invoices'/'invoice' and 'reconcile'/'reconciling' match."""
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    for suffix in ("iation", "ation", "ing", "ed", "e"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 5:
            return w[: -len(suffix)]
    return w


def _terms(sentence: str) -> dict[str, str]:
    """{stemmed term: surface form} for single words and adjacent word pairs."""
    words = [w.strip("'-+") for w in _WORD.findall(sentence.lower())]
    words = [w for w in words if len(w) >= 3]
    out = {_stem(w): w for w in words if w not in STOP}
    for a, b in itertools.pairwise(words):
        if a not in STOP and b not in STOP:
            out[f"{_stem(a)} {_stem(b)}"] = f"{a} {b}"
    return out


def _redact(text: str) -> str:
    return _PHONE.sub("[PHONE]", _EMAIL.sub("[EMAIL]", text))


@dataclass
class _Sent:
    p: str
    text: str
    low: str
    pain: bool
    desire: bool
    work: bool
    wtp: bool
    pos: bool
    intensity: int
    terms: dict[str, str]


def synthesize(args: InterviewInput) -> InterviewOutput:
    rows: list[_Sent] = []
    participants: dict[str, str | None] = {}
    for iv in args.interviews:
        participants.setdefault(iv.participant, iv.segment)
        for raw in _SENT.split(iv.text):
            s = " ".join(raw.split())
            if len(s) < 12:
                continue
            low = f" {s.lower()} "
            rows.append(_Sent(
                p=iv.participant, text=s, low=low, pain=_has(low, PAIN) > 0,
                desire=_has(low, DESIRE) > 0, work=_has(low, WORKAROUND) > 0,
                wtp=_has(low, WTP) > 0, pos=_has(low, POSITIVE) > 0,
                intensity=min(5, _has(low, INTENSIFIERS) + _has(low, PAIN)), terms=_terms(s)))
    n_people = len(participants)

    # Theme candidates: terms mentioned by >= 2 participants (or all, with one interview).
    who: dict[str, set[str]] = defaultdict(set)
    surface: dict[str, Counter[str]] = defaultdict(Counter)
    for r in rows:
        for t, form in r.terms.items():
            who[t].add(r.p)
            surface[t][form] += 1
    min_people = 2 if n_people >= 2 else 1
    cands = [t for t, ps in who.items() if len(ps) >= min_people]
    # A word that only occurs inside a recurring phrase ('feed' in 'bank feed') is
    # represented by the phrase, which is the more meaningful theme.
    covered: set[str] = set()
    for b in (c for c in cands if " " in c):
        for u in b.split(" "):
            if who[u] == who[b]:  # the word never appears outside the phrase
                covered.add(u)
    cands = [c for c in cands if c not in covered]
    signal_count: Counter[str] = Counter()
    for r in rows:
        if r.pain or r.desire or r.work:
            for t in r.terms:
                signal_count[t] += 1
    cands.sort(key=lambda t: (-len(who[t]), -signal_count[t], -(" " in t), t))
    chosen: list[str] = []
    for t in cands:
        if len(chosen) >= 12:
            break
        # Skip a word already covered by a chosen phrase with similar reach, and vice versa.
        if any((t in c.split(" ") or c in t.split(" ")) and
               len(who[c]) >= 0.7 * len(who[t]) for c in chosen):
            continue
        if signal_count[t] == 0 and len(who[t]) < max(2, n_people // 2):
            continue
        chosen.append(t)

    def quote(r: _Sent) -> Quote:
        text = r.text
        text = _redact(text) if args.redact_pii else text
        return Quote(participant=r.p,
                     text=text if len(text) <= 240 else text[:239] + "…",
                     intensity=r.intensity)

    themes: list[Theme] = []
    for t in chosen:
        hits = [r for r in rows if t in r.terms]
        pain = sum(1 for r in hits if r.pain)
        desire = sum(1 for r in hits if r.desire)
        work = sum(1 for r in hits if r.work)
        counts: dict[Kind, int] = {"pain": pain, "desire": desire, "workaround": work}
        top_kind = max(counts, key=lambda k: counts[k])
        signal = pain + desire + work
        kind: Kind = ("neutral" if signal == 0 else top_kind
                      if counts[top_kind] >= 0.6 * signal else "mixed")
        coverage = len(who[t]) / n_people
        avg_int = sum(r.intensity for r in hits) / len(hits)
        opp = round(min(10.0, 10 * coverage * (signal / len(hits)) * (1 + avg_int / 3)), 1)
        best = sorted(hits, key=lambda r: (-(r.pain or r.desire or r.work),
                                           -r.intensity, len(r.text)))
        picked: list[Quote] = []
        for r in best:
            if all(q.participant != r.p for q in picked):
                picked.append(quote(r))
            if len(picked) == 2:
                break
        segs = sorted({str(participants[p]) for p in who[t] if participants.get(p)})
        themes.append(Theme(theme=surface[t].most_common(1)[0][0], participants=len(who[t]),
                            coverage_pct=round(coverage * 100, 1), kind=kind,
                            pain_mentions=pain, desire_mentions=desire,
                            workaround_mentions=work, opportunity_score=opp, segments=segs,
                            quotes=picked))
    themes_unsorted = list(themes)
    themes.sort(key=lambda th: (-th.opportunity_score, -th.participants))
    people_of = {th.theme: who[t] for th, t in zip(themes_unsorted, chosen, strict=True)}

    def top(flag: str, k: int = 6) -> list[Quote]:
        money_first = flag == "wtp"
        sel = sorted((r for r in rows if getattr(r, flag)),
                     key=lambda r: (-(money_first and bool(_MONEY.search(r.text))),
                                    -r.intensity))
        out: list[Quote] = []
        seen: set[str] = set()
        for r in sel:
            key = r.text[:60]
            if key not in seen:
                seen.add(key)
                out.append(quote(r))
            if len(out) == k:
                break
        return out

    comps = []
    for name in args.competitors:
        pat = re.compile(rf"(?<![a-z0-9]){re.escape(name.lower().strip())}(?![a-z0-9])")
        hits = [r for r in rows if pat.search(r.low)]
        if hits:
            comps.append(CompetitorMention(
                name=name.strip(), participants=len({r.p for r in hits}),
                negative_mentions=sum(1 for r in hits if r.pain),
                positive_mentions=sum(1 for r in hits if r.pos and not r.pain)))
    comps.sort(key=lambda c: -c.participants)

    segments = []
    seg_people: dict[str, set[str]] = defaultdict(set)
    for person, seg in participants.items():
        if seg:
            seg_people[seg].add(person)
    for seg_name, people in sorted(seg_people.items()):
        ranked = sorted(themes, key=lambda th: -len(people_of[th.theme] & people))
        segments.append(SegmentSummary(segment=seg_name, participants=len(people),
                                       top_themes=[th.theme for th in ranked[:3]
                                                   if people_of[th.theme] & people]))

    # Saturation: how many of the final themes each successive interview introduced.
    seen_themes: set[str] = set()
    new_per: list[int] = []
    for iv in args.interviews:
        mine = {th.theme for th in themes if iv.participant in people_of[th.theme]} - seen_themes
        new_per.append(len(mine))
        seen_themes |= mine
    saturated = len(new_per) >= 6 and sum(new_per[-3:]) <= 1
    sat_note = ("Little new is emerging: the last three interviews added at most one theme."
                if saturated else
                "Keep interviewing: recent interviews still surface new themes." if
                len(new_per) >= 6 else "Too few interviews to judge saturation (aim for 6-12 "
                                        "per segment).")

    insights = []
    if themes:
        t0 = themes[0]
        insights.append(f"Strongest opportunity: '{t0.theme}' ({t0.kind}, raised by "
                        f"{t0.participants} of {n_people} participants, score "
                        f"{t0.opportunity_score}/10).")
    pains = [th for th in themes if th.kind == "pain"]
    if len(pains) > 1:
        insights.append("Other recurring pains: " + ", ".join(th.theme for th in pains[1:4])
                        + ".")
    works = [r for r in rows if r.work]
    if works:
        insights.append(f"{len({r.p for r in works})} participants describe workarounds "
                        "(spreadsheets, manual steps): evidence the problem is real enough to "
                        "act on.")
    wtp_people = len({r.p for r in rows if r.wtp})
    if wtp_people:
        insights.append(f"{wtp_people} participants mention money, budget or price; read "
                        "those quotes before setting pricing.")
    if comps:
        c0 = comps[0]
        insights.append(f"Most mentioned alternative: {c0.name} ({c0.participants} "
                        f"participants, {c0.negative_mentions} complaints).")
    insights.append(sat_note)
    return InterviewOutput(
        interviews=len(args.interviews), participants=n_people, sentences=len(rows),
        themes=themes, top_pains=top("pain"), top_desires=top("desire"),
        workarounds=top("work"), wtp_signals=top("wtp"), competitors=comps,
        segments=segments, saturation=Saturation(new_themes_per_interview=new_per,
                                                 saturated=saturated, note=sat_note),
        insights=insights)


class InterviewSynthesizerTool(Tool[InterviewInput, InterviewOutput]):
    name = "interview_synthesizer"
    description = ("Synthesize customer-discovery interviews offline: recurring themes ranked "
                   "by an opportunity score, top pains, desired outcomes, workarounds, "
                   "willingness-to-pay signals, competitor mentions, segment differences and "
                   "a thematic-saturation check. Quotes are PII-redacted by default.")
    input_model = InterviewInput
    output_model = InterviewOutput
    category = "research"

    async def run(self, args: InterviewInput, ctx: ToolContext) -> InterviewOutput:
        return synthesize(args)


# =================================================================== competitor landscape
class Product(ToolInput):
    name: str = Field(min_length=1, max_length=80, description="Product or company name.")
    price: float = Field(ge=0, description="Comparable price, e.g. entry plan per month.")
    features: list[str] = Field(min_length=1, max_length=80,
                                description="Features or capabilities the product offers.")
    rating: float | None = Field(default=None, ge=0, le=5,
                                 description="Optional review rating out of 5 (G2, Capterra, "
                                             "app store).")
    is_you: bool = Field(default=False, description="True for your own product.")


class LandscapeInput(ToolInput):
    products: list[Product] = Field(min_length=2, max_length=20,
                                    description="Your product (is_you=true) and competitors.")
    candidate_features: list[str] = Field(default_factory=list, max_length=30,
                                          description="Optional features you are considering "
                                                      "building, to test for white space.")
    price_label: str = Field(default="per month", max_length=30,
                             description="What the price means, e.g. 'per user per month'.")

    @model_validator(mode="after")
    def _checks(self) -> LandscapeInput:
        if sum(p.is_you for p in self.products) > 1:
            raise ValueError("mark at most one product with is_you=true")
        names = [p.name.strip().lower() for p in self.products]
        if len(set(names)) != len(names):
            raise ValueError("product names must be unique")
        return self

    @field_validator("candidate_features")
    @classmethod
    def _cand(cls, v: list[str]) -> list[str]:
        return [c.strip() for c in v if c.strip()]


class FeatureRow(ToolOutput):
    feature: str
    coverage_pct: float
    products: list[str]
    category: Literal["table_stakes", "common", "differentiator", "unique"]


class ProductRow(ToolOutput):
    name: str
    is_you: bool
    price: float
    rating: float | None
    feature_count: int
    feature_coverage_pct: float
    price_per_feature: float | None
    unique_features: list[str]
    missing_table_stakes: list[str]
    on_value_frontier: bool
    quadrant: Literal["premium_leader", "value_leader", "premium_niche", "budget_basic"]
    nearest_competitor: str | None
    similarity_pct: float | None


class CandidateRow(ToolOutput):
    feature: str
    offered_by: int
    verdict: Literal["white_space", "differentiator", "common", "table_stakes"]


class YouSummary(ToolOutput):
    name: str
    price_percentile: float
    feature_rank: int
    gaps: list[str]
    advantages: list[str]
    closest_rival: str | None
    moves: list[str]


class LandscapeOutput(ToolOutput):
    price_label: str
    median_price: float
    feature_universe: int
    products: list[ProductRow]
    features: list[FeatureRow]
    candidates: list[CandidateRow]
    you: YouSummary | None
    insights: list[str]


def _fkey(s: str) -> str:
    return " ".join(re.sub(r"[^\w+#/& -]", " ", s.lower()).split())


def _median(v: list[float]) -> float:
    s = sorted(v)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def landscape(args: LandscapeInput) -> LandscapeOutput:
    label: dict[str, str] = {}
    sets: dict[str, set[str]] = {}
    for p in args.products:
        keys = set()
        for f in p.features:
            k = _fkey(f)
            if k:
                label.setdefault(k, f.strip())
                keys.add(k)
        sets[p.name] = keys
    n = len(args.products)
    owners: dict[str, list[str]] = defaultdict(list)
    for p in args.products:
        for k in sets[p.name]:
            owners[k].append(p.name)

    def category(cnt: int) -> Literal["table_stakes", "common", "differentiator", "unique"]:
        share = cnt / n
        if share >= 0.7:
            return "table_stakes"
        if cnt == 1:
            return "unique"
        return "common" if share >= 0.3 else "differentiator"

    features = sorted((FeatureRow(feature=label[k], coverage_pct=round(len(o) / n * 100, 1),
                                  products=o, category=category(len(o)))
                       for k, o in owners.items()),
                      key=lambda f: (-f.coverage_pct, f.feature.lower()))
    stakes = {k for k, o in owners.items() if len(o) / n >= 0.7}
    universe = len(owners)
    med_price = _median([p.price for p in args.products])
    med_feat = _median([float(len(sets[p.name])) for p in args.products])

    rows: list[ProductRow] = []
    for p in args.products:
        mine = sets[p.name]
        frontier = not any(
            q is not p and q.price <= p.price and len(sets[q.name]) >= len(mine)
            and (q.price < p.price or len(sets[q.name]) > len(mine)) for q in args.products)
        best_sim, rival = -1.0, None
        for q in args.products:
            if q is p:
                continue
            union = mine | sets[q.name]
            sim = len(mine & sets[q.name]) / len(union) if union else 0.0
            if sim > best_sim:
                best_sim, rival = sim, q.name
        high_price, rich = p.price > med_price, len(mine) >= med_feat
        quadrant: Literal["premium_leader", "value_leader", "premium_niche", "budget_basic"] = (
            "premium_leader" if high_price and rich else "value_leader" if rich
            else "premium_niche" if high_price else "budget_basic")
        rows.append(ProductRow(
            name=p.name, is_you=p.is_you, price=p.price, rating=p.rating,
            feature_count=len(mine),
            feature_coverage_pct=round(len(mine) / universe * 100, 1) if universe else 0.0,
            price_per_feature=round(p.price / len(mine), 2) if mine else None,
            unique_features=sorted(label[k] for k in mine if len(owners[k]) == 1),
            missing_table_stakes=sorted(label[k] for k in stakes - mine),
            on_value_frontier=frontier, quadrant=quadrant, nearest_competitor=rival,
            similarity_pct=round(best_sim * 100, 1) if rival else None))

    cands = []
    for c in args.candidate_features:
        k = _fkey(c)
        cnt = len(owners.get(k, []))
        verdict: Literal["white_space", "differentiator", "common", "table_stakes"] = (
            "white_space" if cnt == 0 else "table_stakes" if cnt / n >= 0.7
            else "common" if cnt / n >= 0.3 else "differentiator")
        cands.append(CandidateRow(feature=c, offered_by=cnt, verdict=verdict))

    you = None
    me = next((r for r in rows if r.is_you), None)
    if me:
        below = sum(1 for r in rows if r.price < me.price)
        pct = round(below / max(1, n - 1) * 100, 1)
        rank = 1 + sum(1 for r in rows if r.feature_count > me.feature_count)
        moves = []
        if me.missing_table_stakes:
            moves.append("Close table-stakes gaps first: " + ", ".join(me.missing_table_stakes[:4])
                         + ".")
        if not me.on_value_frontier:
            dom = [r.name for r in rows if r is not me and r.price <= me.price
                   and r.feature_count >= me.feature_count]
            moves.append(f"You are off the value frontier ({', '.join(dom[:2])} offer as much "
                         "or more for less): cut price, add value or reposition on a niche.")
        if me.unique_features:
            moves.append("Lead your messaging with what only you offer: "
                         + ", ".join(me.unique_features[:3]) + ".")
        else:
            moves.append("You have no unique feature; pick a differentiator from the white "
                         "space or a weakly covered feature.")
        ws = [c.feature for c in cands if c.verdict == "white_space"]
        if ws:
            moves.append("White space worth validating with customers: " + ", ".join(ws[:3])
                         + ".")
        if me.similarity_pct is not None and me.similarity_pct >= 70:
            moves.append(f"You look {me.similarity_pct:g}% like {me.nearest_competitor}; buyers "
                         "may struggle to tell you apart.")
        you = YouSummary(name=me.name, price_percentile=pct, feature_rank=rank,
                         gaps=me.missing_table_stakes, advantages=me.unique_features,
                         closest_rival=me.nearest_competitor, moves=moves)

    insights = [f"{universe} distinct features across {n} products; {len(stakes)} are table "
                f"stakes (offered by 70%+)."]
    frontier_names = [r.name for r in rows if r.on_value_frontier]
    insights.append("Value frontier (no one offers more for less): "
                    + ", ".join(frontier_names) + ".")
    rated = [r for r in rows if r.rating is not None]
    if len(rated) >= 3:
        best = max(rated, key=lambda r: r.rating or 0)
        insights.append(f"Best rated: {best.name} ({best.rating:g}/5).")
    crowded = [r for r in rows if r.similarity_pct is not None and r.similarity_pct >= 80]
    if crowded:
        insights.append("Near-identical offerings: " + ", ".join(
            f"{r.name}~{r.nearest_competitor}" for r in crowded[:3]) + ".")
    return LandscapeOutput(price_label=args.price_label, median_price=round(med_price, 2),
                           feature_universe=universe, products=rows, features=features[:80],
                           candidates=cands, you=you, insights=insights)


class CompetitorLandscapeTool(Tool[LandscapeInput, LandscapeOutput]):
    name = "competitor_landscape"
    description = ("Map a competitive landscape from products' prices and feature lists: "
                   "table-stakes vs differentiating features, white space for features you "
                   "are considering, the price-value frontier, positioning quadrants, nearest "
                   "rivals and concrete moves for your product.")
    input_model = LandscapeInput
    output_model = LandscapeOutput
    category = "research"

    async def run(self, args: LandscapeInput, ctx: ToolContext) -> LandscapeOutput:
        return landscape(args)
