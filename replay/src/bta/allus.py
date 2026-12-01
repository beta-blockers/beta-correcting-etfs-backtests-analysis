"""Every US policy universe in one strategy, scored together.

Three universes run through the replication engine with its published rules:

  ALL   the article's CHIPS Act and IRA companies plus the USMaterialsPilot companies:
        five policy groups, each with its ETF
  ART   the article's 16 companies (CHIPS Act and IRA), as in step 1
  MAT   the 26 USMaterialsPilot companies

In each universe every admitted company is ranked against all the others, whatever its
policy. The engine, its score, thresholds, weights and costs are the replication
repository's; this module only adds companies to its inputs:

  prices    data/materials/raw/prices (Digrin monthly adjusted closes)
  accounts  data/materials/accounts.csv: each fiscal year as first filed with the SEC, and
            twelve months to the date of each quarterly or half-year report; a record is usable
            from the day its report was filed (scripts/build_materials_accounts.py)
  entry     data/policy_events.csv and data/materials/policy_events.csv

A company with no price series (Guardian Metal, X-energy) is never ranked or held.
"""
import csv
import datetime as dt

from . import events as E
from . import materials as M
from . import replication as R

REGION = 'US'
ROWS = [('baseline', 'q50'), ('baseline', 'q75'), ('trend', 'q50'), ('trend', 'q75'),
        ('momentum', 'q50'), ('momentum', 'q75'), ('equal', 'equal')]
MATERIALS_ETFS = ('REMX', 'LIT', 'URA')
UNIVERSES = ('ALL', 'ART', 'MAT')
END = M.END                     # month-end label of the last complete month
LAST_CLOSE = '2026-10-30'       # the trading day behind that label (31 Oct 2026 is a Saturday)


def row_key(row, rule):
    return 'equal' if rule == 'equal' else f'{row}_{rule}'


def specs():
    """Basket specs of the three universes, in the form events.basket_of and
    replication.benchmark_of read. In ALL each group's ETF is weighted by its number of
    candidate companies; a company sits in one group."""
    us = E.load_baskets()[REGION]
    mat = M.load_spec()
    m = mat['baskets']
    chips, ira = us['baskets']['chips'], us['baskets']['ira']
    overlap = sorted(set(ira['tickers']) & {t for b in m.values() for t in b['tickers']})
    assert overlap == ['GEV'], overlap                    # in the article's IRA basket and the pilot's nuclear group
    groups = {
        'chips': dict(label='CHIPS Act', short='CHIPS Act', etf=chips['etf'], tickers=list(chips['tickers'])),
        'ira': dict(label='Inflation Reduction Act', short='IRA', etf=ira['etf'],
                    tickers=list(ira['tickers'])+list(m['ira45x']['tickers'])),
        'defense': dict(label=m['defense']['label'], short=m['defense']['short'], etf=m['defense']['etf'],
                        tickers=list(m['defense']['tickers'])),
        'energy': dict(label=m['energy']['label'], short=m['energy']['short'], etf=m['energy']['etf'],
                       tickers=list(m['energy']['tickers'])),
        'nuclear': dict(label=m['nuclear']['label'], short=m['nuclear']['short'], etf=m['nuclear']['etf'],
                        tickers=[t for t in m['nuclear']['tickers'] if t not in overlap]),
    }
    total = sum(len(g['tickers']) for g in groups.values())
    for g in groups.values():
        g['budget'] = len(g['tickers'])/total
    common = dict(region=REGION, window_start=mat['window_start'], cost_bps=us['cost_bps'])
    out = {
        'ALL': dict(common, universe='ALL', name='All US policies', baskets=groups),
        'ART': dict(common, universe='ART', name='CHIPS Act and IRA', baskets={
            k: dict(label=b['label'], short=b['label'], etf=b['etf'], tickers=list(b['tickers']), budget=b['budget'])
            for k, b in us['baskets'].items()}),
        'MAT': dict(common, universe='MAT', name='USMaterialsPilot', baskets={
            k: dict(label=b['label'], short=b['short'], etf=b['etf'], tickers=list(b['tickers']), budget=b['budget'])
            for k, b in m.items()}),
    }
    for spec in out.values():
        members = [t for b in spec['baskets'].values() for t in b['tickers']]
        assert len(members) == len(set(members))
        assert abs(sum(b['budget'] for b in spec['baskets'].values())-1) < 1e-12
    return out


def gate_rows(universe, gate, lag='same_month', materials_events=None):
    """Eligibility rows of one universe: the article's ledger, the materials ledger, or both.
    GE Vernova is admitted by a decision in either."""
    rows = []
    if universe in ('ALL', 'ART'):
        rows += E.gate_rows(REGION, gate, lag, 'article')
    if universe in ('ALL', 'MAT'):
        rows += M.gate_rows(gate, lag, events=M.load_events(M.earlier_study_ledger()) if materials_events is None else materials_events)
    return rows


ACCOUNTS = {'sec': 'accounts.csv',                              # annual and interim reports, each from its filing date
            'annual': 'accounts_annual.csv',                    # the annual reports alone: the table of the previous version
            'stockanalysis': 'accounts_stockanalysis.csv'}      # the first table, for the comparison case only


def load_accounts(source='sec'):
    with (M.MAT/ACCOUNTS[source]).open(encoding='utf-8') as f:
        return list(csv.DictReader(f))


def engine_record(r, min_lag_days=0):
    """One row of data/materials/accounts.csv as a replication financial observation. The record
    is usable from its filing date; `min_lag_days` holds it back until that many days after the
    period end, for the slower-reader sensitivity. The engine reads a record's kind from its
    period_type: a trailing record wins over an annual one of the same date and goes stale
    after 275 days, an annual one after 550."""
    available = r['availability_date']
    if min_lag_days:
        available = max(available, (dt.date.fromisoformat(r['period_end'])+dt.timedelta(days=min_lag_days)).isoformat())
    oid = f"MAT:{r['ticker']}:{r['period_end']}:{r['period_type']}"
    return dict(
        ticker=r['ticker'], period_end=r['period_end'], period_type=r['period_type'], panel=r['panel'],
        availability_date=available, evidenced_availability_date=available, publication_date=available,
        availability_basis=r['availability_basis'], observation_id=oid, component_ids=oid,
        fiscal_label=r['period_end'], currency=r['currency'], unit=r['unit'],
        total_assets=r['total_assets'], current_liabilities=r['current_liabilities'],
        operating_income=r['operating_income'], net_income=r['net_income'],
        operating_cash_flow=r['operating_cash_flow'], prior_total_assets='', prior_current_liabilities='',
        income_source=r['source'], balance_source=r['source'], cashflow_source=r['source'])


def inject(inp, tickers, min_lag_days=0, accounts='sec'):
    """Add materials companies, their prices and accounts, and the three materials ETFs."""
    universe, prices = M.load_universe(), M.collected_prices()
    added = []
    for t in tickers:
        u = universe[t]
        if u['price_source'] != 'digrin':                 # no price series: never ranked or held
            continue
        assert t not in inp.universe, t
        inp.universe[t] = dict(ticker=t, name=u['name'], region=REGION, price_currency='USD', financial_path='',
                               paper_ticker=t, listing_start=u['listing_start'] or None, delisting_date=None)
        inp.prices[t] = dict(prices[t])
        inp.raw[t] = dict(prices[t])
        inp.extension_daily[t], inp.quote_dates[t] = {}, []      # no daily closes: the run ends on a month-end
        added.append(t)
    # the engine marks its last month-ends on the trading day it observed; the ETFs added
    # here get a price on the same days, so that its calendar handling is unchanged
    recent = sorted({d for (_, d), r in inp.month_end_observations.items()
                     if d >= inp.extension_config['previous_complete_month_end']})
    for etf in MATERIALS_ETFS:
        inp.prices[etf] = dict(prices[etf])
        inp.extension_daily[etf] = {inp.month_end_observations['SOXX', label]['observation_date']: prices[etf][label]
                                    for label in recent}
        inp.quote_dates[etf] = sorted(inp.extension_daily[etf])
    records = [engine_record(r, min_lag_days) for r in load_accounts(accounts) if r['ticker'] in added]
    inp.annual.extend(records)
    for r in records:
        assert r['observation_id'] not in inp.observations
        inp.observations[r['observation_id']] = r
        inp.registry[r['observation_id']] = r
    return added


def make_inputs(spec, rows, min_lag_days=0, drop=None, accounts='sec'):
    """Replication inputs for one universe. `drop` leaves one company out."""
    members = [t for t in E.basket_of(spec) if t != drop]
    base = R.make_inputs(REGION)
    native = sorted(t for t in members if t in base.universe and base.universe[t]['region'] == REGION)
    inp = R.make_inputs(REGION, rows, native)
    inject(inp, [t for t in members if t not in native], min_lag_days, accounts)
    return inp


def run_rule(inp, row, rule, start, label, maximum=9):
    """One rule through the replication engine: a figure-1 row at Q50 or Q75, or 'equal'."""
    if rule == 'equal':
        inp.score_mode, policy = 'base', None
    else:
        score, exit_mode = R.FIGURE_ROWS[row]
        inp.score_mode, policy = score, R.RecoveryExitPolicy(exit_mode)
    return R.run(inp, REGION, f'{label}_{row}', rule, R.COST[REGION], gate=True, annual_lag=0, start=start,
                 maximum_holdings=maximum, selection_policy=policy)


def check(result, inp, rows, members, maximum=9):
    """The replication repository's own result checks (run_long_history.validate), for a
    run that ends on a month-end, plus: every holding has a usable decision."""
    from run_long_history import is_listed
    from run_research_corrections import close, source_date
    s = result['summary']
    assert s['start'] == s['requested_start'], 'run silently advanced its start'
    holdings, trades = {}, {}
    for h in result['holdings']:
        holdings.setdefault(h['date'], []).append(h)
    for t in result['trades']:
        trades.setdefault(t['date'], []).append(t)
    for m in result['monthly']:
        hs = holdings[m['date']]
        close(sum(h['value'] for h in hs), m['NAV'])
        close(sum(h['weight'] for h in hs), 1)
        close(sum(t['cost'] for t in trades.get(m['date'], [])), m['Cost'])
        close(m['PreTradeNAV']-m['Cost'], m['NAV'])
        if s['rule'] != 'equal':
            assert 1 <= m['Holdings'] <= maximum
        for h in hs:
            if h['ticker'] != 'CASH':
                assert is_listed(inp, h['ticker'], h['date'])
                assert h['ticker'] in members and E.active(rows, h['ticker'], h['date']), h
    for sc in result['scores']:
        r = inp.observations[sc['observation_id']]
        assert r['availability_date'] == sc['available_used'] < sc['information_cutoff']
        assert sc['report_age_days'] <= inp.freshness_days(r)
        for cid in r['component_ids'].split('|'):
            assert source_date(inp.registry[cid]) < sc['information_cutoff']
    close(result['monthly'][-1]['NAV'], [h for h in holdings[result['monthly'][-1]['date']]][0]['value']
          / [h for h in holdings[result['monthly'][-1]['date']]][0]['weight'])
    assert result['monthly'][-1]['date'] == END
    return dict(run=s['run'], status='PASS', months=len(result['monthly']), scores=len(result['scores']))


def monthly(result):
    """Month-end dates, strategy levels and ETF-mix levels of one run (100 before the first trade)."""
    rows = result['monthly']
    return [m['date'] for m in rows], [m['NAV'] for m in rows], [m['BenchmarkNAV'] for m in rows]


def contributions(inp, result):
    """Index points each holding earned over a run: its value after each month-end's trades
    times its price change over the next month. The sum, less trading costs, is the final
    level less 100."""
    held = {}
    for h in result['holdings']:
        if h['ticker'] != 'CASH':
            held.setdefault(h['date'], {})[h['ticker']] = h['value']
    dates = [m['date'] for m in result['monthly']]
    out = {}
    for a, b in zip(dates, dates[1:]):
        for t, value in held.get(a, {}).items():
            out[t] = out.get(t, 0.0)+value*(inp.price(t, b, REGION)/inp.price(t, a, REGION)-1)
    return out


def etf_levels(inp, etf, dates):
    return [100*inp.price(etf, d, REGION)/inp.price(etf, dates[0], REGION) for d in dates]


def group_weights(result, spec):
    """Post-trade weight of each policy group at each month-end, cash excluded."""
    group = E.basket_of(spec)
    out = {}
    for h in result['holdings']:
        if h['ticker'] != 'CASH':
            w = out.setdefault(h['date'], {})
            w[group[h['ticker']]] = w.get(group[h['ticker']], 0.0)+h['weight']
    return out


def matched_levels(inp, spec, result):
    """The groups' ETFs weighted each month as the strategy's holdings were."""
    dates, _, _ = monthly(result)
    etf = {g: b['etf'] for g, b in spec['baskets'].items()}
    legs = {e: etf_levels(inp, e, dates) for e in sorted(set(etf.values()))}
    w = group_weights(result, spec)
    weights = []
    for d in dates[:-1]:
        mix = {}
        for g, x in w.get(d, {}).items():
            mix[etf[g]] = mix.get(etf[g], 0.0)+x
        weights.append(mix)
    return M.mix_levels(legs, weights)


def carve(inp, result, tickers, etf, cost_bps=10):
    """One policy group's part of a finished run, accounted as a fund of its own.

    The run's weights inside the group are renormalised to 100% each month and traded at
    `cost_bps`; while the run holds nothing in the group the fund sits in cash. `etf` is
    held over the same invested months, so that the two are compared like for like.
    Carving out every company reproduces the run itself.
    """
    weights = {}
    for h in result['holdings']:
        if h['ticker'] in tickers:
            weights.setdefault(h['date'], {})[h['ticker']] = h['weight']
    dates = [m['date'] for m in result['monthly']]
    values, cash, etf_level, previous = {}, 100.0, 100.0, None
    nav, etf_levels_, invested, parent = [], [], [], []
    for date in dates:
        if previous:
            for t in values:
                values[t] *= inp.price(t, date, REGION)/inp.price(t, previous, REGION)
            if invested[-1]:
                etf_level *= inp.price(etf, date, REGION)/inp.price(etf, previous, REGION)
        w = weights.get(date, {})
        total = sum(w.values())
        target = {t: x/total for t, x in w.items()} if total > 0 else {}
        values, cash, _, _, _ = R.rebalance(values, cash, target, cost_bps/10000)
        nav.append(sum(values.values())+cash)
        etf_levels_.append(etf_level)
        invested.append(bool(target))
        parent.append(total)
        previous = date
    return dict(dates=dates, nav=nav, etf=etf_levels_, invested=invested, parent_weight=parent,
                held=sorted({t for w in weights.values() for t in w}))
