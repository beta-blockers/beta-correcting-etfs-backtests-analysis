"""Dated policy decisions and the entry gates built from them.

The article's rule: a company joins the candidate pool "only when formal subsidy
decisions are published". Every decision in data/policy_events.csv carries a tier:

  binding    a company-specific decision that commits support: a final award, a
             signed grant agreement, a Commission state-aid approval that names the
             company, a closed loan guarantee, or tax credits recognised in filed accounts
  announced  a company-specific decision published by the authority that is not yet
             binding: preliminary terms, a conditional commitment, an announced award
  programme  the programme's own enactment or announcement; names no company

A gate admits its own tier and every stricter one. `programme` reproduces the
article's code, where every company is in from the programme date.
"""
import csv
import datetime as dt
import json

from .paths import DATA

TIERS = ('binding', 'announced', 'programme')
LAGS = ('same_month', 'next_month')
INDIRECT = ('article', 'all')
NUMERIC = ('grant_m', 'loan_m', 'credit_m')


def load_events(path=None):
    rows = list(csv.DictReader((path or DATA/'policy_events.csv').open(encoding='utf-8')))
    for r in rows:
        assert r['tier'] in TIERS, r
        assert r['region'] in ('US', 'EU', 'USM'), r
        for k in ('event_date', 'public_date'):
            dt.date.fromisoformat(r[k])
        assert r['public_date'] >= r['event_date'], r
        if r['end_public_date']:
            assert r['end_public_date'] > r['public_date'], r
        for k in NUMERIC:
            r[k] = float(r[k]) if r[k] else 0.0
        assert r['source_url'].startswith('https://'), r
    return rows


def load_baskets(path=None):
    spec = json.loads((path or DATA/'baskets.json').read_text())
    for region in spec.values():
        members = [t for b in region['baskets'].values() for t in b['tickers']]
        assert len(members) == len(set(members)), 'a company sits in exactly one basket'
        assert abs(sum(b['budget'] for b in region['baskets'].values())-1) < 1e-12
        assert set(region['indirect']) <= set(members) and set(region['no_decision']) <= set(members)
        assert not set(region['indirect']) & set(region['no_decision'])
    return spec


def basket_of(spec):
    return {t: name for name, b in spec['baskets'].items() for t in b['tickers']}


# universe -> (region, basket). A one-basket universe is a standalone ETF: only that
# basket's companies are ranked, thresholds are taken among them, the whole budget goes
# to them, and the benchmark is that basket's ETF.
UNIVERSES = {'US': ('US', None), 'CHIPS': ('US', 'chips'), 'IRA': ('US', 'ira'), 'EU': ('EU', None)}


def universe_spec(baskets, universe):
    """The basket spec of one universe, with its region recorded under 'region'."""
    region, basket = UNIVERSES[universe]
    spec = dict(baskets[region], region=region, universe=universe)
    if basket is None:
        return spec
    b = spec['baskets'][basket]
    members = set(b['tickers'])
    return dict(spec, baskets={basket: dict(b, budget=1.0)},
                indirect={t: k for t, k in spec['indirect'].items() if t in members},
                no_decision={t: k for t, k in spec['no_decision'].items() if t in members},
                clusters={c: [t for t in ts if t in members] for c, ts in spec['clusters'].items()
                          if members & set(ts)})


def universe_tickers(spec):
    return sorted(basket_of(spec))


def month_floor(date):
    return date[:7]+'-01'


def usable_from(public_date, lag):
    """Start date in the replication gate's convention (start < first day of the review month).

    same_month  a decision published in month M can be acted on at the month-end review
                of M. This is the article's own example: IPCEI ME/CT approved on
                8 June 2023, Infineon and NXP added in June 2023.
    next_month  the replication repository's convention for all information: it must be
                public before the first day of the review month.
    """
    assert lag in LAGS
    if lag == 'next_month':
        return public_date
    first = dt.date.fromisoformat(month_floor(public_date))
    return (first-dt.timedelta(days=1)).isoformat()


def usable_until(end_public_date, lag):
    """Exclusive end boundary in the same convention; empty means no captured withdrawal."""
    if not end_public_date:
        return ''
    if lag == 'next_month':
        return (dt.date.fromisoformat(end_public_date)+dt.timedelta(days=1)).isoformat()
    return month_floor(end_public_date)


def admitted(tier, gate):
    return TIERS.index(tier) <= TIERS.index(gate)


def gate_rows(region, gate, lag='same_month', indirect='article', events=None, baskets=None):
    """Eligibility rows for one region under one gate.

    Each row has ticker, start_date and end_date in the replication engine's policy-gate
    format, plus the decision's tier, basket, project, public date and amounts.

    Indirect beneficiaries have no decision of their own. Under a strict gate they are
    eligible whenever a direct recipient in the same basket is.

    indirect='article'  only the ones the article names: "equipment makers whose order
                        books depend on subsidy-funded fab construction" (Applied
                        Materials, Lam Research). Companies for which no decision was
                        found never pass a strict gate.
    indirect='all'      also treats every company without a decision of its own as an
                        indirect beneficiary of its basket. A sensitivity, not the rule.
    """
    assert gate in TIERS and indirect in INDIRECT
    events = load_events() if events is None else events
    spec = (load_baskets() if baskets is None else baskets)[region]
    indirect = dict(spec['indirect'], **(spec['no_decision'] if indirect == 'all' else {}))
    rows = []
    for e in events:
        if e['region'] != region or not admitted(e['tier'], gate):
            continue
        row = dict(ticker=e['ticker'], start_date=usable_from(e['public_date'], lag),
                   end_date=usable_until(e['end_public_date'], lag), tier=e['tier'],
                   basket=e['basket'], project=e['project'], public_date=e['public_date'],
                   grant_m=e['grant_m'], loan_m=e['loan_m'], decision=e['decision'])
        rows.append(row)
    if gate != 'programme':
        direct = [r for r in rows if r['ticker'] not in indirect]
        for ticker, basket in sorted(indirect.items()):
            for r in direct:
                if r['basket'] == basket:
                    rows.append(dict(r, ticker=ticker, tier='indirect', project='via '+r['ticker'],
                                     grant_m=0.0, loan_m=0.0,
                                     decision='Indirect: eligible while '+r['ticker']+' is'))
    return rows


def active(rows, ticker, review_date):
    """Rows of one company that are usable at a month-end review."""
    cutoff = month_floor(review_date)
    return [r for r in rows if r['ticker'] == ticker and r['start_date'] < cutoff
            and (not r['end_date'] or cutoff < r['end_date'])]


def awarded_in_force(rows, ticker, review_date):
    """Grants plus loans (millions) from the latest usable decision of each project.

    A final award supersedes the preliminary terms of the same project; separate
    projects add up. Programme rows carry no amount.
    """
    latest = {}
    for r in active(rows, ticker, review_date):
        if r['tier'] in ('programme', 'indirect'):
            continue
        if r['project'] not in latest or r['public_date'] > latest[r['project']]['public_date']:
            latest[r['project']] = r
    return sum(r['grant_m']+r['loan_m'] for r in latest.values())


def first_usable(rows):
    """Earliest start date per company, for reporting."""
    out = {}
    for r in rows:
        if r['ticker'] not in out or r['start_date'] < out[r['ticker']]['start_date']:
            out[r['ticker']] = r
    return out
