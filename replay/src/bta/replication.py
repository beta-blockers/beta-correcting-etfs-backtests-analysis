"""Thin layer over the pinned replication repository (engine and frozen data).

Nothing in vendor/replication is modified. A strict gate is applied by replacing the
eligibility rows that its policy gate reads (`inputs.policy`); its ranking, selection,
accounting and price handling are used as published.
"""
from contextlib import contextmanager

from .paths import use_vendor

use_vendor()

import backtest                                              # noqa: E402
from backtest import rebalance, run                          # noqa: E402,F401
from recovery_rules import VARIANTS, RecoveryExitPolicy, RecoveryInputs  # noqa: E402
from run_long_history import COST                            # noqa: E402,F401
from run_pillar2 import build_lam, read_research             # noqa: E402

# figure-1 rows of the published page -> (score mode, exit mode) in the replication code
FIGURE_ROWS = {'baseline': VARIANTS['baseline'], 'trend': VARIANTS['trend'], 'momentum': VARIANTS['momentum']}
_research = None


def research():
    global _research
    if _research is None:
        events, _ = read_research()
        lam, registry = build_lam()
        _research = events, lam, registry
    return _research


def make_inputs(region, rows=None, tickers=None):
    """Replication inputs for one region. `rows` replaces the policy-gate rows when given.

    The replication's own ledger is kept when `rows` is None (the published runs).
    `tickers` restricts the candidate pool, so that ranks and percentile thresholds are
    taken within it (a standalone CHIPS-only or IRA-only universe).
    A fresh object per gate: features are cached per (region, date).
    """
    events, lam, registry = research()
    inp = RecoveryInputs(region, 'source', 'direct', events, lam, registry)
    if rows is not None:
        inp.policy = [dict(ticker=r['ticker'], start_date=r['start_date'], end_date=r['end_date']) for r in rows]
        inp.gate_rows = rows
    if tickers is not None:
        missing = set(tickers)-set(inp.universe)
        assert not missing, missing
        inp.universe = {t: u for t, u in inp.universe.items() if t in tickers}
    return inp


def universe_inputs(spec, rows=None):
    """Inputs for one universe (see events.universe_spec). A one-basket universe keeps only
    its own companies; a full region keeps the replication's universe untouched."""
    one = spec['universe'] != spec['region']
    tickers = sorted(t for b in spec['baskets'].values() for t in b['tickers']) if one else None
    return make_inputs(spec['region'], rows, tickers)


@contextmanager
def benchmark_of(spec):
    """Make the replication engine benchmark a universe against its own ETF mix:
    {ETF of each basket: basket budget}. For the two full regions this is the published
    benchmark and nothing is changed; for a one-basket universe it is that basket's ETF."""
    original = backtest.benchmark
    weights = {b['etf']: b['budget'] for b in spec['baskets'].values()}
    region = spec['region']
    if weights == original(region):
        yield
        return
    backtest.benchmark = lambda r: dict(weights) if r == region else original(r)
    try:
        yield
    finally:
        backtest.benchmark = original


def calendar(inp, region, first=None):
    """Month-ends on which both benchmark ETFs have a price, up to the last complete month."""
    dates = sorted(set.intersection(*(set(inp.prices[t]) for t in backtest.benchmark(region))))
    last = inp.extension_config['complete_month_end']
    return [d for d in dates if d <= last and (first is None or d >= first)]


def is_quarter_end(date):
    return int(date[5:7]) in (3, 6, 9, 12)


def covered(inp, region, date):
    """Companies that pass listing, price, policy gate and dated-accounts checks at a review."""
    current, reasons = inp.features(region, date)
    return current, reasons


def first_start(inp, region, first, minimum=4):
    """First quarter-end on or after `first` from which at least `minimum` companies are
    covered at every later month-end (the replication engine refuses to run otherwise)."""
    dates = calendar(inp, region, first)
    counts = {d: len(covered(inp, region, d)[0]) for d in dates}
    good, start = True, None
    for d in reversed(dates):
        good = good and counts[d] >= minimum
        if not good:
            break
        if is_quarter_end(d):
            start = d
    return start, counts


def run_rule(inp, region, row, rule, start, label='strict'):
    """One figure-1 row ('baseline', 'trend', 'momentum' with rule 'q50' or 'q75'; or 'equal')."""
    if rule == 'equal':
        inp.score_mode, policy = 'base', None
    else:
        score, exit_mode = FIGURE_ROWS[row]
        inp.score_mode, policy = score, RecoveryExitPolicy(exit_mode)
    return run(inp, region, f'{label}_{row}', rule, COST[region], gate=True, annual_lag=0,
               start=start, selection_policy=policy)


def end_ratio(inp, ticker, anchor, region):
    """Price ratio from the last complete month-end to the as-of date, as the engine marks it."""
    as_of = inp.extension_config['as_of']
    return (inp.daily_price(ticker, as_of)/inp.daily_price(ticker, anchor)
            * inp.conversion(ticker, as_of, region)/inp.conversion(ticker, anchor, region))


def price_multiple(inp, region, ticker, date):
    """Price on the as-of date divided by the price at a month-end, in the region's currency.
    Empty when the instrument no longer trades."""
    last = inp.extension_config['complete_month_end']
    if last not in inp.prices[ticker] or date not in inp.prices[ticker]:
        return ''
    return inp.price(ticker, last, region)/inp.price(ticker, date, region)*end_ratio(inp, ticker, last, region)


def etf_path(inp, region, etf, dates):
    """Level of one ETF, 100 at dates[0], at each month-end and at the as-of date."""
    levels = [100.0]
    for a, b in zip(dates, dates[1:]):
        levels.append(levels[-1]*inp.price(etf, b, region)/inp.price(etf, a, region))
    levels.append(levels[-1]*end_ratio(inp, etf, dates[-1], region))
    return levels


def mix_path(legs, weights):
    """A frictionless mix of ETF legs. `weights[i]` are the weights held from point i to i+1
    (one dict per interval); weights that sum to less than one leave the rest in cash."""
    n = len(next(iter(legs.values())))
    assert len(weights) == n-1
    levels = [100.0]
    for i in range(1, n):
        levels.append(levels[-1]*(1+sum(w*(legs[k][i]/legs[k][i-1]-1) for k, w in weights[i-1].items())))
    return levels
