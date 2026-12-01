"""Pillars added in step 4 (docs/METHOD.md, "Added pillars (step 4)").

The formulas below were fixed before any of their data was collected and before any backtest
used them. Each is a pure function of dated inputs. None means "no observation": the pillar,
or the part of it, is then neutral (0.5), as every other dated input in this repository.

    financing   mean of runway, solvency and dilution
    momentum    the replication engine's price-momentum rank
    durability  0.5 moved by dated delivery and durability events
    innovation  R&D expense / total assets (dated stand-in for pillar 3)
    hype        price-to-book against its own three-year median

Scores built from them (combine): each pillar alone, the moving score with one pillar added,
the moving score with all of them, and the added pillars without the moving score.
"""
import math
import statistics

from .scoring import EPS, _c

NEUTRAL = 0.5
RUNWAY_YEARS = 3.0          # cash covering three years of the current burn scores 1
SOLVENT_RATIO = 0.5         # equity / total assets at or above one half scores 1
DILUTION_ZERO = 0.25        # 25% more shares in a year scores 0
RD_FULL = 0.10              # R&D of 10% of total assets or more scores 1
HYPE_WINDOW, HYPE_MIN = 36, 12
TIE_BREAK = 0.001           # a pillar ranked alone: ties broken by the moving score
ADDED = ('fin', 'mom', 'dur', 'inn', 'hype')
NAMES = dict(fin='financing strength', mom='price momentum', dur='delivery and durability',
             inn='innovation (R&D)', hype='hype in the price')
EVENT_STEP = dict(delivery=.25, restoration=.25, reduction=-.25, interruption=-.5)
GOV_PARTS = ('lobbying', 'insider', 'turnover')
COVERED_FULL = 5            # five lobbyists with a former government post take the article's full revolving-door weight
BUYERS_STEP = 0.25          # each insider who bought in the open market adds a quarter
TURNOVER_ZERO = 5           # five 8-K reports of leadership changes in a year score 0


def runway(cash, ocf, capex):
    """1 when free cash flow (operating cash flow - capex) is not negative; otherwise the years
    of burn that cash covers, over three."""
    if ocf is None or capex is None:
        return None
    fcf = ocf-abs(capex)
    if fcf >= 0:
        return 1.0
    if cash is None:
        return None
    return _c(max(cash, 0)/(-fcf)/RUNWAY_YEARS)


def solvency(equity, assets):
    """Shareholders' equity over total assets, over one half; negative equity scores 0."""
    if equity is None or not assets or assets <= 0:
        return None
    return _c(equity/assets/SOLVENT_RATIO)


def dilution(shares, prior):
    """1 - share growth over the year / 0.25; buy-backs score 1."""
    if shares is None or not prior or prior <= 0 or shares <= 0:
        return None
    return _c(1-(shares/prior-1)/DILUTION_ZERO)


def financing(cash, ocf, capex, equity, assets, shares, prior):
    parts = dict(runway=runway(cash, ocf, capex), solvency=solvency(equity, assets),
                 dilution=dilution(shares, prior))
    score = sum(NEUTRAL if v is None else v for v in parts.values())/3
    return score, parts


def momentum(feat):
    """The replication engine's momentum rank (percentile, among the companies covered at the
    review, of the return from 13 to 2 month-ends before it)."""
    if feat.get('momentum_available') and feat.get('momentum_rank') not in (None, ''):
        return float(feat['momentum_rank'])
    return None


def durability(kinds):
    """0.5 + 0.25 per delivery or restoration - 0.25 per reduction - 0.5 per interruption."""
    assert all(k in EVENT_STEP for k in kinds), kinds
    return _c(NEUTRAL+sum(EVENT_STEP[k] for k in kinds))


def innovation(rd, assets):
    """R&D expense of the latest published year over total assets at its end, over 0.10."""
    if rd is None or not assets or assets <= 0:
        return None
    return _c(max(rd, 0)/assets/RD_FULL)


def hype(pb_now, history):
    """0.5 - h / 2, h = log(P/B now) - median log(P/B) over the previous 36 month-ends
    (at least 12 with positive book value). P/B at twice its median scores about 0.15."""
    past = [math.log(x) for x in history if x is not None and x > 0]
    if pb_now is None or pb_now <= 0 or len(past) < HYPE_MIN:
        return None
    return _c(NEUTRAL-(math.log(pb_now)-statistics.median(past))/2)


def lobbying(spend, revenue, covered):
    """The article's political-economy KPI (s_p1f) on dated inputs, without campaign money:
    1 - (0.5 x clamp(100 x lobbying / revenue) + 0.3 x clamp(covered lobbyists / 5)) / 0.8.
    Lobbying counts as zero when revenue is not positive, as in the article. With no count of
    covered lobbyists the spend term alone is used: 1 - clamp(100 x lobbying / revenue)."""
    if spend is None:
        return None
    lo = spend/revenue if revenue is not None and revenue > 0 else 0.0
    if covered is None:
        return _c(1-_c(lo*100))
    return _c(1-(.5*_c(lo*100)+.3*_c(covered/COVERED_FULL))/.8)


def insider(buyers):
    """0.5 + 0.25 per director or officer who bought shares in the open market in the year."""
    return None if buyers is None else _c(NEUTRAL+BUYERS_STEP*buyers)


def turnover(reports):
    """1 - (8-K reports with Item 5.02 in the year) / 5."""
    return None if reports is None else _c(1-reports/TURNOVER_ZERO)


def governance(spend, revenue, covered, buyers, reports):
    parts = dict(lobbying=lobbying(spend, revenue, covered), insider=insider(buyers), turnover=turnover(reports))
    return sum(NEUTRAL if v is None else v for v in parts.values())/3, parts


def combine_gov(p1m, p2m, a, moving, pillars, gov):
    """Scores with governance and lobbying: alone_gov, moving_gov, moving_all6 (the moving score
    with all six added pillars: exponents 2a/8, 2(1-a)/8, 1/8 each) and added_all6."""
    assert set(pillars) == set(ADDED)
    g = value(gov)
    v = [value(pillars[k]) for k in ADDED]+[g]
    out = dict(alone_gov=round(g+TIE_BREAK*moving, 6),
               moving_gov=round(_c((p1m+EPS)**(2*a/3)*(p2m+EPS)**(2*(1-a)/3)*(g+EPS)**(1/3)), 6))
    n = 2+len(v)
    allp = (p1m+EPS)**(2*a/n)*(p2m+EPS)**(2*(1-a)/n)
    added = 1.0
    for x in v:
        allp *= (x+EPS)**(1/n)
        added *= (x+EPS)**(1/len(v))
    out['moving_all6'] = round(_c(allp), 6)
    out['added_all6'] = round(_c(added)+TIE_BREAK*moving, 6)
    return out


def value(x):
    return NEUTRAL if x is None else x


def combine(p1m, p2m, a, moving, pillars):
    """Scores from the moving score's two pillars (weights a, 1 - a) and the added pillars.

    alone_X     X + 0.001 x moving
    moving_X    (P1m+e)^(2a/3) (P2m+e)^(2(1-a)/3) (X+e)^(1/3): X weighs as much as an
                average existing pillar
    moving_all  the same with all added pillars: exponents 2a/(2+k), 2(1-a)/(2+k), 1/(2+k)
    added_all   geometric mean of the added pillars + 0.001 x moving
    """
    assert set(pillars) == set(ADDED)
    v = {k: value(pillars[k]) for k in ADDED}
    out = {}
    for k in ADDED:
        out[f'alone_{k}'] = round(v[k]+TIE_BREAK*moving, 6)
        out[f'moving_{k}'] = round(_c((p1m+EPS)**(2*a/3)*(p2m+EPS)**(2*(1-a)/3)*(v[k]+EPS)**(1/3)), 6)
    n = 2+len(ADDED)
    allp = (p1m+EPS)**(2*a/n)*(p2m+EPS)**(2*(1-a)/n)
    added = 1.0
    for k in ADDED:
        allp *= (v[k]+EPS)**(1/n)
        added *= (v[k]+EPS)**(1/len(ADDED))
    out['moving_all'] = round(_c(allp), 6)
    out['added_all'] = round(_c(added)+TIE_BREAK*moving, 6)
    return out
