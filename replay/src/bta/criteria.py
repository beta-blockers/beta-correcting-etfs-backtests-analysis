"""One score per company and review, from frozen data, the article's tables and dated events.

Where each of the article's criteria comes from in these runs:

  P1a subsidy utilisation   article's draw-down table (US_SUB, EU_SUB); neutral 0.5 where an
                            award has no draw-down figure
  P1b ROIC spread           `data`: operating income x (1 - tax) / (total assets - current
                            liabilities) from dated filings in the replication repository,
                            less the article's flat 8% WACC. `article`: the article's ROIC table
  P1c CapEx execution       article's table (US_CX, EU_CX); 0.8 where it has none
  P1d narrative discount    `article`: the article's formula with its synthetic analyst targets.
                            `data`: a proxy from dated prices and filings (see narrative_proxy)
  P1e institutional quality article's static estimates
  P1f political economy     article's static estimates
  P2  industrial policy     support type and policy risk from the article; award size from the
                            article's table, else from the dated decisions in force
  P3  network, spillovers   article's static estimates; optional cluster boost

The article states that its static values were "estimated by an AI for each company".
They are single numbers per company, fixed over time, so they carry hindsight.

`dated` (a dated_inputs.DatedInputs) replaces every input for which dated data exist; see
src/bta/dated_inputs.py. With it, an input that has a dated source but no observation yet
at a review is neutral (0.5), never the article's value, and the score also carries
`moving`: the composite rebuilt from the inputs that can change over time only (see
`moving_score`).
"""
import datetime as dt
import json
import math

from .events import awarded_in_force
from .paths import DATA
from .scoring import EPS, SC, SUB_TYPE, _c, s_p1b, s_p1c, score_with, tvw

STATIC_FIELDS = ('track', 'board', 'insider', 'tenure', 'consist', 'lobby', 'rev', 'revolve',
                 'campaign', 'io', 'cust', 'supp', 'subst', 'patent', 'lic')
# with dated inputs: the article's fields that no dated source replaces
FIXED_FIELDS = ('board', 'insider', 'tenure', 'lobby', 'revolve', 'campaign', 'io', 'cust', 'supp',
                'subst', 'patent', 'lic')
NEUTRAL = 0.5
MOVING_P1 = dict(p1b=.25, p1c=.20, p1d=.12, p1e=.10)   # the article's pillar-1 weights


def moving_score(r, track, consist, sub_awarded, sub_type, qs):
    """The composite rebuilt from inputs that can change over time only.

    Pillar 1 keeps its dated KPIs with the article's weights: ROIC spread (dated returns and
    cost of capital), capex execution, narrative discount (data proxy) and, of institutional
    quality, the two dated components (profit record 0.30, capex consistency 0.25). Subsidy
    utilisation is left out: payments are disclosed for two companies only, so for everyone
    else it would be a fixed 0.5. Pillar 2 keeps award size and support type and drops the
    article's fixed policy-risk discount. Pillar 3 is left out: every one of its inputs is a
    fixed estimate. The two pillars are blended geometrically with the article's
    time-varying weights, rescaled to sum to one.
    """
    p1e = (.30*track+.25*consist)/.55
    p1 = (MOVING_P1['p1b']*r['p1b']+MOVING_P1['p1c']*r['p1c']+MOVING_P1['p1d']*r['p1d']
          + MOVING_P1['p1e']*p1e)/sum(MOVING_P1.values())
    sc = _c(math.log1p(sub_awarded)/math.log1p(10000)) if sub_awarded > 0 else .2
    p2 = .3+.4*sc+.3*SUB_TYPE.get(sub_type, .2)
    w = tvw(qs)
    a = w['p1']/(w['p1']+w['p2'])
    return dict(p1e_moving=round(p1e, 4), p1_moving=round(p1, 4), p2_moving=round(p2, 4),
                moving=round(_c((p1+EPS)**a*(p2+EPS)**(1-a)), 4))


def load_tables(path=None):
    return json.loads((path or DATA/'article_tables.json').read_text())


def quarter_label(date):
    return f'{date[:4]}-Q{(int(date[5:7])-1)//3+1}'


def lookup(timeline, ticker, quarter):
    """The article's `_lookup`: the latest entry dated on or before the quarter."""
    for q, *rest in reversed(timeline.get(ticker, [])):
        if q <= quarter:
            return rest
    return None


def narrative_proxy(feat):
    """Data-based stand-in for the article's narrative discount factor.

    The article wants "the gap between analyst sentiment and hard KPI trajectory", with
    Sloan's accrual ratio as a flag for performative accounting. No analyst-target history
    is in the frozen data, so sentiment is proxied by the percentile rank of the 2-12 month
    price run-up, and KPI trajectory by the rank of the one-year change in return on capital
    and cash earnings quality (both from the replication repository, both dated):

        0.5 + 0.35 x (trajectory rank - sentiment rank) + 0.15 x (2 x accrual-quality rank - 1)

    A stock that has run up without improving scores low; one that has improved without a
    run-up scores high. The weights are this repository's choice, not the article's.
    Returns None when either rank is unavailable, and the article's formula is used instead.
    """
    if not (feat.get('trend_available') and feat.get('momentum_available')):
        return None
    gap = feat['trend_rank']-feat['momentum_rank']
    return _c(0.5+0.35*gap+0.15*(2*feat['rank_quality']-1))


class Criteria:
    """Scores for one region.

    roic        'data' or 'article'
    narrative   'article' or 'data'
    cluster     points added to pillar 3 for members of the clusters the article names
    table_lag   quarters by which the article's quarter-labelled tables are read late.
                0 is the article's code: the row labelled with the review's own quarter
                is used, although that quarter's figures are not yet published
    """

    def __init__(self, region, spec, universe, tables=None, roic='data', narrative='article',
                 cluster=0.0, table_lag=0, dated=None, market_beta=False):
        assert roic in ('data', 'article') and narrative in ('article', 'data')
        assert dated is None or (roic == 'data' and narrative == 'data' and table_lag == 0)
        self.dated, self.market_beta = dated, market_beta
        self.table_lag = table_lag
        tables = load_tables() if tables is None else tables
        self.region, self.spec = region, spec
        self.static = tables[region+'_STATIC']
        self.sub, self.roic_tl, self.cx = (tables[region+'_'+k] for k in ('SUB', 'ROIC', 'CX'))
        # the article names European tickers as Yahoo does; the frozen data uses its own
        self.alias = {t: u['paper_ticker'] for t, u in universe.items() if u['region'] == region}
        missing = sorted(set(self.alias.values())-set(self.static))
        assert not missing, ('article table has no row for', missing)
        self.roic, self.narrative, self.cluster = roic, narrative, cluster
        self.tax = spec['tax_rate']
        self.inception = dt.date.fromisoformat(spec['inception'])
        self.members = {t for names in spec['clusters'].values() for t in names}

    def quarters_since(self, date):
        return max(0, (dt.date.fromisoformat(date)-self.inception).days//90)

    def score(self, ticker, date, feat, rows):
        """Score one company at one month-end review. `feat` is its dated accounting and
        price record from the replication repository; `rows` are the gate rows."""
        if self.dated is not None:
            return self.score_dated(ticker, date, feat, rows)
        name, quarter = self.alias[ticker], quarter_label(date)
        for _ in range(self.table_lag):
            year, n = (int(x) for x in quarter.split('-Q'))
            quarter = f'{year-1}-Q4' if n == 1 else f'{year}-Q{n-1}'
        d = self.static[name]
        s = SC(ticker=ticker, quarter=quarter_label(date))
        p1a, sources = None, {}
        entry = lookup(self.sub, name, quarter)
        if entry:
            s.sub_awarded, s.sub_drawn = entry[0]+entry[1], entry[2]
            sources['subsidy'] = 'article table'
        else:
            amount = awarded_in_force(rows, ticker, date)
            if amount > 0:
                s.sub_awarded, p1a = amount, 0.5
                sources['subsidy'] = 'dated decision; no draw-down figure, utilisation neutral'
            else:
                sources['subsidy'] = 'unsized'
        if self.roic == 'data':
            s.roic = feat['roce']*(1-self.tax)
        else:
            entry = lookup(self.roic_tl, name, quarter)
            if entry:
                s.roic = entry[0]
        entry = lookup(self.cx, name, quarter)
        if entry:
            s.cx_actual, s.cx_plan = entry[0], entry[1]
        sources['capex'] = 'article table' if entry else 'article default 80/100'
        for k in STATIC_FIELDS:
            setattr(s, k, d[k])
        s.std_, s.sub_type, s.pol_risk, s.enacted = d['std'], d['sub_type'], d['pol_risk'], True
        s.price, s.tgt_mean, s.tgt_lo, s.tgt_hi = 100, 110, 80, 130   # the article's synthetic targets
        p1d = narrative_proxy(feat) if self.narrative == 'data' else None
        sources['narrative'] = 'data proxy' if p1d is not None else 'article formula'
        boost = self.cluster if ticker in self.members else 0.0
        r = score_with(s, self.quarters_since(date), p1a=p1a, p1d=p1d, p3_boost=boost)
        r.update(roic=s.roic, sub_awarded=s.sub_awarded, sub_type=s.sub_type,
                 cluster_boost=boost, **{'src_'+k: v for k, v in sources.items()})
        return r

    def score_dated(self, ticker, date, feat, rows):
        """Score with every input that has a dated source taken from it (see the module notes)."""
        D, d = self.dated, self.static[self.alias[ticker]]
        s = SC(ticker=ticker, quarter=quarter_label(date))
        src = {}
        # P1a: disclosed payments over the dated award in force
        amount, sub_type = D.support(rows, ticker, date)
        s.sub_awarded, p1a = amount, None
        drawn = D.disbursed(ticker, date) if amount > 0 else None
        if amount <= 0:
            src['subsidy'] = 'no sized decision in force; article neutral'
        elif drawn is None:
            p1a, src['subsidy'] = NEUTRAL, 'dated decision; no disclosed payment; neutral'
        else:
            s.sub_drawn, src['subsidy'] = drawn, 'dated decision; disclosed payments'
        # P1b: dated return on capital and dated cost of capital
        s.roic = feat['roce']*(1-self.tax)
        s.wacc, beta, estimated = D.wacc(ticker, date, self.market_beta)
        src['wacc'] = ('dated; market beta 1' if self.market_beta else
                       'dated; beta estimated' if estimated else 'dated; beta 1 (too few months)')
        # P1c: capex follow-through
        cx = D.capex_followthrough(ticker, date)
        if cx:
            s.cx_actual, s.cx_plan = cx
            src['capex'] = 'dated'
        else:
            s.cx_actual, s.cx_plan = NEUTRAL, 1.0
            src['capex'] = 'no two published years; neutral'
        # P1e: dated components; the rest fixed
        for k in FIXED_FIELDS:
            setattr(s, k, d[k])
        track, consist = D.track(ticker, date), D.capex_consistency(ticker, date)
        src['track'] = 'dated' if track is not None else 'fewer than three published years; neutral'
        src['consist'] = 'dated' if consist is not None else 'fewer than three published years; neutral'
        s.track = NEUTRAL if track is None else track
        s.consist = NEUTRAL if consist is None else consist
        # P1f: dated revenue; lobbying, revolving door and campaign money fixed
        rev = D.revenue(ticker, date)
        s.rev = d['rev'] if rev is None else rev
        src['revenue'] = 'dated' if rev is not None else 'no published year; article value'
        # P2: dated award and type; policy risk fixed
        s.sub_type, s.pol_risk, s.std_, s.enacted = sub_type, d['pol_risk'], d['std'], True
        # P1d: data proxy, neutral where it cannot be computed
        p1d = narrative_proxy(feat)
        src['narrative'] = 'data proxy' if p1d is not None else 'ranks unavailable; neutral'
        p1d = NEUTRAL if p1d is None else p1d
        boost = self.cluster if ticker in self.members else 0.0
        qs = self.quarters_since(date)
        r = score_with(s, qs, p1a=p1a, p1d=p1d, p3_boost=boost)
        r.update(moving_score(r, s.track, s.consist, amount, sub_type, qs))
        r.update(roic=s.roic, sub_awarded=s.sub_awarded, sub_drawn=s.sub_drawn if drawn is not None else '',
                 sub_type=sub_type, cluster_boost=boost, wacc=s.wacc, beta=beta,
                 risk_free=D.risk_free(date), premium=D.premium(date),
                 capex_latest=s.cx_actual if cx else '', capex_prior=s.cx_plan if cx else '',
                 track=s.track, consist=s.consist, revenue=s.rev,
                 **{'src_'+k: v for k, v in src.items()})
        return r


class MovingCriteria:
    """The moving score alone, for companies the article gives no estimates for (the
    USMaterialsPilot companies) and for universes that mix them with the article's.

    Every input is dated (src/bta/dated_inputs.py), so no article table is read. The
    inputs, their neutral values and the formula are those of Criteria.score_dated; for the
    article's companies the moving score is the same number. The composite and pillar 3
    are not defined here and are left empty: rules must exit on 'moving' or 'p1_moving'
    and weigh without pillar 3.

    inception  programme date the article's time-varying weights count quarters from
    """

    def __init__(self, dated, inception, tax_rate, market_beta=False):
        self.dated, self.tax, self.market_beta = dated, tax_rate, market_beta
        self.inception = dt.date.fromisoformat(inception)

    def quarters_since(self, date):
        return max(0, (dt.date.fromisoformat(date)-self.inception).days//90)

    def score(self, ticker, date, feat, rows):
        D = self.dated
        s = SC(ticker=ticker, quarter=quarter_label(date))
        amount, sub_type = D.support(rows, ticker, date)
        s.roic = feat['roce']*(1-self.tax)
        s.wacc, beta, estimated = D.wacc(ticker, date, self.market_beta)
        cx = D.capex_followthrough(ticker, date)
        s.cx_actual, s.cx_plan = cx if cx else (NEUTRAL, 1.0)
        track, consist = D.track(ticker, date), D.capex_consistency(ticker, date)
        p1d = narrative_proxy(feat)
        r = dict(p1b=round(float(s_p1b(s)), 4), p1c=round(float(s_p1c(s)), 4),
                 p1d=round(float(_c(NEUTRAL if p1d is None else p1d)), 4))
        qs = self.quarters_since(date)
        r.update(moving_score(r, NEUTRAL if track is None else track, NEUTRAL if consist is None else consist,
                              amount, sub_type, qs))
        w = tvw(qs)
        r.update({k: '' for k in ('p1a', 'p1e', 'p1f', 'p1', 'p2', 'p3a', 'p3b', 'p3', 'composite', 'cluster_boost',
                                  'sub_drawn', 'revenue', 'src_revenue')})
        r.update(w_p1=round(float(w['p1']), 3), w_p2=round(float(w['p2']), 3), w_p3=round(float(w['p3']), 3),
                 roic=s.roic, sub_awarded=amount, sub_type=sub_type, wacc=s.wacc, beta=beta,
                 risk_free=D.risk_free(date), premium=D.premium(date),
                 capex_latest=cx[0] if cx else '', capex_prior=cx[1] if cx else '',
                 track=NEUTRAL if track is None else track, consist=NEUTRAL if consist is None else consist,
                 src_subsidy='not used', src_capex='dated' if cx else 'no two published years; neutral',
                 src_narrative='data proxy' if p1d is not None else 'ranks unavailable; neutral',
                 src_wacc=('dated; market beta 1' if self.market_beta else
                           'dated; beta estimated' if estimated else 'dated; beta 1 (too few months)'),
                 src_track='dated' if track is not None else 'fewer than three published years; neutral',
                 src_consist='dated' if consist is not None else 'fewer than three published years; neutral')
        return r

