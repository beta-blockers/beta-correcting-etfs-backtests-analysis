"""Replay the pooled regional accounts in the Public Invest report."""

from collections import defaultdict
from csv import DictWriter
from math import erfc, isclose, sqrt

from . import allus, events, materials, replication
from .stats import active_tstat, summarise

WINDOWS = {
    'US': {'long': '2019-06-30', 'article': '2022-09-30'},
    'EU': {'long': '2019-06-30', 'article': '2021-09-30'},
}
SWITCHES = {'CHIPS': '2024-12-31', 'IRA': '2024-06-30', 'MAT': '2023-06-30', 'EU': '2022-12-31'}
EXAMPLES = {'US': ('MU', 'INTC', 'GFS', 'TXN'), 'EU': ('NXPI', 'IFX.DE')}
SERIES = tuple(allus.row_key(row, rule) for row, rule in allus.ROWS) + ('bench',)


def phase_row(row, policy, phase):
    """Limit a gate row to the part of the timeline where that policy applies."""
    first, last = row['start_date'], row['end_date']
    if phase == 'historical':
        cutoff = events.month_floor(SWITCHES[policy])
        last = min(last, cutoff) if last else cutoff
    else:
        first = max(first, events.usable_from(SWITCHES[policy], 'same_month'))
    if not last or first < last:
        return dict(row, start_date=first, end_date=last, policy=policy, phase=phase)


def phased_inputs(region):
    """Keep the legacy roster, add materials to the US pool, and apply dated gates."""
    inp = replication.make_inputs(region)
    basket_policy = {'chips': 'CHIPS', 'ira': 'IRA'}
    policy_of = {ticker: 'EU' if region == 'EU' else basket_policy[basket]
                 for ticker, basket in events.basket_of(events.load_baskets()[region]).items()}
    assert policy_of.keys() == {t for t, u in inp.universe.items() if u['region'] == region}, region
    rows = [phase_row(r, policy_of[r['ticker']], 'historical')
            for r in inp.policy if r['ticker'] in policy_of]
    rows += [phase_row(r, policy_of[r['ticker']], 'binding')
             for r in events.gate_rows(region, 'binding') if r['ticker'] in policy_of]
    if region == 'US':
        members = set(materials.universe_members(materials.load_spec(), 'MAT'))
        allus.inject(inp, sorted(members - inp.universe.keys()))
        rows += [phase_row(r, 'MAT', 'binding') for r in materials.gate_rows('binding')
                 if r['ticker'] in members]
    inp.policy = [r for r in rows if r is not None and r['ticker'] in inp.universe]
    inp.extension_config = {**inp.extension_config, 'as_of': allus.LAST_CLOSE}
    return inp


def account_audit(result, inp, region, window):
    """Check eligible holdings and dated records, then reconcile the NAV at every review."""
    check = allus.check(result, inp, inp.policy, inp.universe)
    assert not result['recent_daily']
    holdings = defaultdict(dict)
    for row in result['holdings']:
        holdings[row['date']][row['ticker']] = row['value']
    trades = defaultdict(float)
    for row in result['trades']:
        trades[row['date']] += abs(row['trade_value'])
    previous = None
    for row in result['monthly']:
        day = row['date']
        if previous is None:
            before_trade = 100.0
        else:
            before_trade = sum(value if ticker == 'CASH' else
                               value * inp.price(ticker, day, region) / inp.price(ticker, previous, region)
                               for ticker, value in holdings[previous].items())
        for actual, expected in ((row['PreTradeNAV'], before_trade),
                                 (row['TradedNotional'], trades[day]),
                                 (row['Cost'], trades[day] * replication.COST[region] / 10_000)):
            assert isclose(actual, expected, rel_tol=1e-12, abs_tol=2e-9), (region, window, day, actual, expected)
        previous = day
    return check


def compare_before_switch(legacy, regional, first_switch):
    """Reconcile continuity against a fresh run under the historical eligibility rules."""
    marks = 0
    for old, new in zip(legacy['monthly'], regional['monthly'], strict=True):
        assert (old['date'], old['BenchmarkNAV']) == (new['date'], new['BenchmarkNAV'])
        if old['date'] < first_switch:
            for field in ('NAV', 'PreTradeNAV', 'Cost', 'TradedNotional', 'CoveredUniverse', 'Holdings'):
                assert isclose(old[field], new[field], rel_tol=1e-12, abs_tol=2e-9), (old['date'], field, old, new)
            marks += 1
    return marks


def run_accounts():
    accounts, gate, checks = {}, [], []
    for region, windows in WINDOWS.items():
        inp = phased_inputs(region)
        legacy = replication.make_inputs(region)
        gate.extend(dict(region=region, **r) for r in inp.policy)
        first_switch = SWITCHES['MAT' if region == 'US' else 'EU']
        for window, start in windows.items():
            for row, rule in allus.ROWS:
                key = allus.row_key(row, rule)
                result = replication.run_rule(inp, region, row, rule, start, label='regional')
                check = account_audit(result, inp, region, window)
                old = replication.run_rule(legacy, region, row, rule, start, label='historical')
                before = compare_before_switch(old, result, first_switch)
                checks.append(dict(region=region, window=window, portfolio=key,
                                   pre_switch_marks=before, **check))
                accounts[region, window, key] = result
    return accounts, gate, checks


def display_date(day):
    return allus.LAST_CLOSE if day == allus.END else day


def monthly_ledger(accounts):
    return [dict(region=region, window=window, portfolio=key, display_date=display_date(row['date']), **row)
            for (region, window, key), result in accounts.items() for row in result['monthly']]


def return_metrics(accounts):
    metrics = []
    for region, windows in WINDOWS.items():
        for window in windows:
            equal = accounts[region, window, 'equal']['monthly']
            dates = [r['date'] for r in equal]
            basket = [r['NAV'] for r in equal]
            bench = [r['BenchmarkNAV'] for r in equal]
            for key in SERIES:
                if key == 'bench':
                    navs = bench
                else:
                    monthly = accounts[region, window, key]['monthly']
                    assert [(r['date'], r['BenchmarkNAV']) for r in monthly] == list(zip(dates, bench))
                    navs = [r['NAV'] for r in monthly]
                stats = summarise(dates, navs, end_date=allus.LAST_CLOSE)
                test = active_tstat(navs, basket)
                t = test['t_nw']
                metrics.append(dict(region=region, window=window, portfolio=key,
                                    **stats, final_nav=navs[-1], **test,
                                    p_nominal=erfc(abs(t) / sqrt(2)) if t != '' else ''))
    return metrics


def stock_examples(accounts):
    """Join the regional Q50 score, eligibility, holdings and event ledgers by review."""
    reviews, periods = [], []
    for region, tickers in EXAMPLES.items():
        result = accounts[region, 'long', 'baseline_q50']
        scores = {(r['ticker'], r['date']): r for r in result['scores']}
        weights = {(r['ticker'], r['date']): r['weight'] for r in result['holdings']}
        coverage = {(r['ticker'], r['date']): r['reason'] for r in result['coverage']}
        decisions = defaultdict(list)
        for row in result['events']:
            decisions[row['ticker'], row['date']].append(row['event'])
        for ticker in tickers:
            first = last = None
            for row in result['monthly']:
                day = row['date']
                at = ticker, day
                score, weight = scores.get(at, {}), weights.get(at, 0.0)
                if score:
                    assert score['held_after_trade'] == (weight > 0), at
                reviews.append(dict(region=region, ticker=ticker, date=day, display_date=display_date(day),
                                    scored=bool(score), coverage=coverage[at], score=score.get('composite_reduced', ''),
                                    q25=score.get('q25', ''), q50=score.get('q50', ''), q75=score.get('q75', ''),
                                    covered_universe=row['CoveredUniverse'], holdings=row['Holdings'],
                                    held_before_trade=first is not None, held_after_trade=weight > 0,
                                    weight=weight, event='|'.join(decisions[at]),
                                    roce=score.get('P1_ROCE', ''), cash_accruals=score.get('P1_cash_accruals', ''),
                                    rank_roce=score.get('rank_ROCE', ''), rank_quality=score.get('rank_quality', ''),
                                    report_period=score.get('report_period', ''), available_used=score.get('available_used', ''),
                                    observation_id=score.get('observation_id', '')))
                if weight > 0:
                    first = first or day
                    last = day
                elif first is not None:
                    periods.append(dict(region=region, ticker=ticker, entry_review=first, last_held_month=last,
                                        end_date=display_date(day), end_status='exited', exit_event='|'.join(decisions[at])))
                    first = last = None
            if first is not None:
                periods.append(dict(region=region, ticker=ticker, entry_review=first, last_held_month=last,
                                    end_date=allus.LAST_CLOSE, end_status='held_through_close', exit_event=''))
    return reviews, periods


def write_csv(path, rows):
    fields = list(dict.fromkeys(field for row in rows for field in row))
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = DictWriter(stream, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def export_ledgers(output, accounts, gate, tables):
    """Write full unrounded regional ledgers to a directory chosen by the reader."""
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        write_csv(output / f'{name}.csv', rows)
    write_csv(output / 'eligibility.csv', gate)
    for name in ('holdings', 'trades', 'scores', 'events', 'coverage', 'selection_audit'):
        rows = [dict(region=region, window=window, portfolio=key, **row)
                for (region, window, key), result in accounts.items() for row in result[name]]
        write_csv(output / f'{name}.csv', rows)
