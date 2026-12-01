"""The USMaterialsPilot universe: prices, policy groups and policy baskets.

The 26 companies are the paper universe of nxyziggy/pbt-etf, branch USMaterialsPilot. Each
sits in one policy group (its programme in the pilot's universe file) and each group has
one relevant ETF. A company can be held only after a formal decision naming it has been
published (data/materials/policy_events.csv).

Everything here runs on prices: one rule holds every admitted company, a second ranks the
admitted companies on price momentum alone. The published rules, which rank on accounts,
are run on this universe by bta.allus with the accounts in data/materials/accounts.csv.
"""
import calendar
import csv
import json
import os
from pathlib import Path

from . import events as E
from .paths import DATA

MAT = DATA/'materials'
END = '2026-10-31'                 # last complete month-end in the collected series
UNIVERSES = {'MAT': None, 'MAT_DEF': 'defense', 'MAT_DOE': 'energy', 'MAT_45X': 'ira45x', 'MAT_NUC': 'nuclear'}
GATES = ('binding', 'announced')
MIN_NAMES = {'MAT': 4}             # a basket starts once this many companies are admitted (2 for one group)
MOMENTUM_MIN = 4                   # the published selection rule needs four ranked companies


def month_end(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return f'{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}'


def shift(date, months):
    i = int(date[:4])*12+int(date[5:7])-1+months
    return month_end(f'{i//12:04d}-{i % 12+1:02d}')


def is_quarter_end(date):
    return int(date[5:7]) in (3, 6, 9, 12)


def load_universe():
    return {u['ticker']: u for u in json.loads((MAT/'universe.json').read_text())}


def load_spec():
    spec = json.loads((MAT/'groups.json').read_text())['USM']
    members = [t for b in spec['baskets'].values() for t in b['tickers']]
    assert len(members) == len(set(members)) and set(members) == set(load_universe())
    assert abs(sum(b['budget'] for b in spec['baskets'].values())-1) < 1e-12
    return spec


def earlier_study_ledger():
    """The ledger used by the originally published, uncapped comparison studies.

    Set BTA_EARLIER_STUDY_LEDGER to replay those protocols with a different public record.
    The current mandate study always passes the reviewed ledger directly.
    """
    return Path(os.environ.get('BTA_EARLIER_STUDY_LEDGER', MAT/'policy_events_af7d79e.csv'))


def load_events(path=None):
    return E.load_events(path or MAT/'policy_events.csv')


def gate_rows(gate, lag='same_month', events=None, spec=None):
    """Eligibility rows under one gate, in the same form as for the other universes."""
    return E.gate_rows('USM', gate, lag, 'article', load_events() if events is None else events,
                       {'USM': load_spec() if spec is None else spec})


def read_series(path):
    rows = [line.strip().split(',') for line in path.read_text().splitlines() if line and line[0] != '#']
    return {month_end(ym): float(v) for ym, v in (r[:2] for r in rows)}


def collected_prices():
    """Monthly adjusted closes as collected, keyed by calendar month-end. The current,
    incomplete month is dropped."""
    out = {}
    for p in sorted((MAT/'raw'/'prices').glob('*.csv')):
        s = {d: v for d, v in read_series(p).items() if d <= END}
        dates = sorted(s)
        assert dates[-1] == END, (p.stem, dates[-1])
        assert all(shift(a, 1) == b for a, b in zip(dates, dates[1:])), (p.stem, 'gap')
        assert all(v > 0 for v in s.values()), p.stem
        out[p.stem] = s
    return out


def load_prices(universe=None):
    """Collected series plus the instruments taken from the replication repository's
    frozen data (GE Vernova and the two ETFs it already holds)."""
    from . import replication as R
    universe = load_universe() if universe is None else universe
    prices = collected_prices()
    frozen = [t for t, u in universe.items() if u['price_source'] == 'replication']+['ICLN', 'SOXX']
    inp = R.make_inputs('US')
    for t in frozen:
        prices[t] = {d: v for d, v in inp.prices[t].items() if d <= END}
    missing = sorted(t for t, u in universe.items() if u['price_source'] != 'none' and t not in prices)
    assert not missing, missing
    return prices


def anchors():
    rows = csv.DictReader(line for line in (MAT/'pilot_anchors.csv').read_text().splitlines() if line[0] != '#')
    return {r['ticker']: (float(r['close_2025_10_31']) if r['close_2025_10_31'] else None,
                          float(r['close_2026_09_30']) if r['close_2026_09_30'] else None) for r in rows}


def anchor_check(prices, tolerance=0.012):
    """Compare every collected series with the pilot's two Alpaca closes. Levels may differ
    by a dividend adjustment made since, so the test is on the return between the dates."""
    out = []
    for t, (a, b) in sorted(anchors().items()):
        if t not in prices or a is None or b is None:
            out.append(dict(ticker=t, status='no series' if t not in prices else 'one anchor only'))
            continue
        x, y = prices[t]['2025-10-31'], prices[t]['2026-09-30']
        gap = (y/x)/(b/a)-1
        out.append(dict(ticker=t, pilot_2025_10_31=a, pilot_2026_09_30=b, series_2025_10_31=x,
                        series_2026_09_30=y, return_gap=gap, status='PASS' if abs(gap) < tolerance else 'FAIL'))
    return out


def universe_members(spec, name):
    group = UNIVERSES[name]
    return sorted(t for g, b in spec['baskets'].items() if group in (None, g) for t in b['tickers'])


def benchmark_weights(spec, name):
    """The ETF of one group, or for the whole universe each group's ETF weighted by its
    number of candidate companies."""
    group = UNIVERSES[name]
    if group:
        return {spec['baskets'][group]['etf']: 1.0}
    return {b['etf']: b['budget'] for b in spec['baskets'].values()}


def calendar_dates(prices, etfs, first):
    dates = sorted(set.intersection(*(set(prices[e]) for e in etfs)))
    return [d for d in dates if first <= d <= END]


def eligible(rows, universe, prices, date, members):
    """Admitted at a month-end: a published decision in force, listed before the first day
    of the month (the replication engine's information cutoff), and a price on the date."""
    cutoff = date[:7]+'-01'
    out = []
    for t in members:
        u = universe[t]
        if u['listing_start'] and u['listing_start'] >= cutoff:
            continue
        if date not in prices.get(t, {}):
            continue
        if E.active(rows, t, date):
            out.append(t)
    return out


def momentum(prices, universe, ticker, date):
    """The replication engine's price momentum: the return from 13 to 2 months before the
    review, month-end to month-end; none when the look-back precedes the listing."""
    a, b = shift(date, -13), shift(date, -2)
    listing = universe[ticker]['listing_start']
    if (listing and listing > a) or a not in prices[ticker] or b not in prices[ticker]:
        return None
    return prices[ticker][b]/prices[ticker][a]-1


def first_start(counts, minimum):
    """First quarter-end from which the admitted count never falls below `minimum`."""
    start = None
    for d in sorted(counts, reverse=True):
        if counts[d] < minimum:
            break
        if is_quarter_end(d):
            start = d
    return start


def run_basket(prices, universe, rows, dates, members, rule='hold', cost_bps=10):
    """Month-end accounting from dates[0], a quarter-end.

    hold      every admitted company, equal weights
    q50, q75  admitted companies ranked on price momentum; the replication engine's
              selection (enter above the median or the third quartile, leave at or below
              the first quartile, at most nine), equal weights

    Membership changes at quarter-ends only; a company that stops being admitted leaves at
    the next month-end. Weights are reset to equal every month and each trade costs
    `cost_bps`, as in the replication engine's equal-weight row.
    """
    from .replication import backtest
    assert rule in ('hold', 'q50', 'q75') and is_quarter_end(dates[0])
    values, cash, previous = {}, 100.0, None
    nav, holdings, costs, log = [], [], [], []
    for date in dates:
        if previous:
            for t in values:
                values[t] *= prices[t][date]/prices[t][previous]
        admitted = eligible(rows, universe, prices, date, members)
        held = set(values)
        if not is_quarter_end(date):
            target = held & set(admitted)
        elif rule == 'hold':
            target = set(admitted)
        else:
            raw = {t: momentum(prices, universe, t, date) for t in admitted}
            raw = {t: v for t, v in raw.items() if v is not None}
            assert len(raw) >= MOMENTUM_MIN, (date, sorted(raw))
            rank = backtest.ranks(raw)
            sc = {t: dict(score=rank[t], momentum=raw[t]) for t in raw}
            target, _, _, threshold, _ = backtest.constrained_selection(sc, held, rule, True, 1, 9)
            for t in sorted(sc):
                log.append(dict(date=date, ticker=t, momentum=raw[t], rank=rank[t], threshold=threshold,
                                held_after=t in target))
        weights = {t: 1/len(target) for t in sorted(target)}
        values, cash, cost, _, _ = backtest.rebalance(values, cash, weights, cost_bps/10000)
        total = sum(values.values())+cash
        nav.append(total); costs.append(cost)
        holdings.append({t: v/total for t, v in sorted(values.items())})
        previous = date
    return dict(dates=list(dates), nav=nav, holdings=holdings, cost=sum(costs), ranks=log)


def etf_levels(prices, etf, dates):
    return [100*prices[etf][d]/prices[etf][dates[0]] for d in dates]


def mix_levels(legs, weights):
    """A frictionless mix reset every month. `weights[i]` holds from point i to i+1; weights
    summing to less than one leave the rest in cash."""
    n = len(next(iter(legs.values())))
    assert len(weights) == n-1
    out = [100.0]
    for i in range(1, n):
        out.append(out[-1]*(1+sum(w*(legs[k][i]/legs[k][i-1]-1) for k, w in weights[i-1].items())))
    return out
