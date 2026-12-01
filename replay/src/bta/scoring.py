"""The article's scoring code: six pillar-1 KPIs, pillar 2, pillar 3 and the composite.

`SC`, the `s_*` functions, `tvw` and `score` are a line-for-line port of the code
printed in the article ("Performative beta trap"-correcting ETFs, 3 June 2026), with
`math` in place of `numpy`. tests/test_scoring.py checks the port against golden
values generated from the verbatim reference copy kept in nxyziggy/pbt-etf
(tests/reference_impl.py).

`score_with` adds three documented departures that the article's text describes
but its code does not implement; each is off unless asked for.
"""
import math
from dataclasses import dataclass

P1_WEIGHTS = dict(p1a=.25, p1b=.25, p1c=.20, p1d=.12, p1e=.10, p1f=.08)
P3_WEIGHTS = dict(p3a=.60, p3b=.40)
SUB_TYPE = {"grant": 1, "loan": .8, "tax_credit": .7, "guarantee": .6, "none": .2}
EPS = .01


@dataclass
class SC:
    ticker: str
    quarter: str
    sub_awarded: float = 0
    sub_drawn: float = 0
    roic: float = 0
    wacc: float = 0.08
    cx_plan: float = 100
    cx_actual: float = 80
    price: float = 100
    tgt_mean: float = 110
    tgt_lo: float = 85
    tgt_hi: float = 135
    board: float = .5
    track: float = .5
    insider: float = .02
    tenure: float = 3
    consist: float = .5
    lobby: float = 0
    rev: float = 1000
    revolve: int = 0
    campaign: float = 0
    enacted: bool = True
    sub_type: str = "none"
    pol_risk: float = .1
    io: float = .5
    cust: int = 0
    supp: int = 0
    subst: float = .5
    patent: float = 0
    std_: float = 0
    lic: float = 0


def _c(x):
    return max(0., min(1., x))


def s_p1a(s):
    """Subsidy utilisation: drawn / awarded; neutral when nothing is awarded."""
    return _c(s.sub_drawn/s.sub_awarded) if s.sub_awarded > 0 else 0.5


def s_p1b(s):
    """ROIC spread over WACC."""
    return _c((s.roic-s.wacc+.10)/.40)


def s_p1c(s):
    """CapEx execution: actual / plan."""
    return _c(s.cx_actual/s.cx_plan) if s.cx_plan > 0 else 0.5


def s_p1d(s):
    """Narrative discount from analyst targets and the ROIC spread."""
    if s.tgt_mean <= 0 or s.price <= 0:
        return 0.5
    d = (s.tgt_hi-s.tgt_lo)/s.tgt_mean if s.tgt_mean > 0 else 0
    u = _c((s.tgt_mean-s.price)/s.price)
    r = _c((s.roic-s.wacc+.05)/.20)
    return _c(.5-_c(u)*(1-r)*.3+d*.1)


def s_p1e(s):
    """Institutional quality from governance proxies."""
    return _c(.30*_c(s.track)+.25*_c(s.consist)+.20*_c(s.board)+.15*_c(s.insider/.10)+.10*_c(s.tenure/10))


def s_p1f(s):
    """Political-economy risk: lobbying, revolving door and campaign money lower the score."""
    lo = s.lobby/s.rev if s.rev > 0 else 0
    ca = s.campaign/s.rev if s.rev > 0 else 0
    return _c(1-(.50*_c(lo*100)+.30*_c(s.revolve/5)+.20*_c(ca*100)))


def s_p2(s):
    """Industrial policy: award size, support type and policy risk."""
    if not s.enacted:
        return 0
    sc = _c(math.log1p(s.sub_awarded)/math.log1p(10000)) if s.sub_awarded > 0 else .2
    ts = SUB_TYPE.get(s.sub_type, .2)
    return _c((.3+.4*sc+.3*ts)*(1-s.pol_risk))


def s_p3a(s):
    """Network centrality: input-output position, links and substitutability."""
    return _c(.4*s.io+.35*_c((s.cust+s.supp)/10)+.25*(1-s.subst))


def s_p3b(s):
    """Spillover intensity: patents, standards and licensing."""
    return _c(.5*_c(s.patent)+.3*_c(s.std_)+.2*_c(s.lic/.2))


SUBSCORES = (("p1a", s_p1a), ("p1b", s_p1b), ("p1c", s_p1c), ("p1d", s_p1d), ("p1e", s_p1e),
             ("p1f", s_p1f), ("p2", s_p2), ("p3a", s_p3a), ("p3b", s_p3b))


def tvw(t):
    """Time-varying pillar weights: pillar 2 dominates early, pillars 1 and 3 later."""
    t = max(0, t)
    p2 = .45*math.exp(-.118*t)+.10
    p1 = .50-.20*math.exp(-.115*t)
    p3 = 1-p1-p2
    s = p1+p2+p3
    return {"p1": p1/s, "p2": p2/s, "p3": p3/s}


def score(s, qs=8):
    """The article's `score`: sub-scores rounded to four places, then the geometric blend."""
    return score_with(s, qs)


def score_with(s, qs=8, p1a=None, p1d=None, p3_boost=0.0):
    """`score` with optional overrides.

    p1a       replace subsidy utilisation, e.g. 0.5 when an award has no draw-down data
    p1d       replace the narrative discount with a data-based proxy
    p3_boost  add to pillar 3 (cluster membership), capped at 1

    With no override this is exactly the article's function.
    """
    r = {}
    for k, f in SUBSCORES:
        r[k] = round(float(f(s)), 4)
    if p1a is not None:
        r["p1a"] = round(float(_c(p1a)), 4)
    if p1d is not None:
        r["p1d"] = round(float(_c(p1d)), 4)
    r["p1"] = round(float(.25*r["p1a"]+.25*r["p1b"]+.20*r["p1c"]+.12*r["p1d"]+.10*r["p1e"]+.08*r["p1f"]), 4)
    r["p3"] = round(float(.60*r["p3a"]+.40*r["p3b"]), 4)
    if p3_boost:
        r["p3"] = round(float(_c(r["p3"]+p3_boost)), 4)
    w = tvw(qs)
    r["composite"] = round(float(_c((r["p1"]+EPS)**w["p1"]*(r["p2"]+EPS)**w["p2"]*(r["p3"]+EPS)**w["p3"])), 4)
    r["w_p1"] = round(float(w["p1"]), 3)
    r["w_p2"] = round(float(w["p2"]), 3)
    r["w_p3"] = round(float(w["p3"]), 3)
    return r
