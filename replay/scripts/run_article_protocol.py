#!/usr/bin/env python3
"""Step 2. The article's protocol with every criterion its text names, under strict entry.

    python3 scripts/run_article_protocol.py [--output results/article_protocol]

Scoring modes (what feeds the scores; see src/bta/criteria.py and docs/METHOD.md)
  article_inputs  every input from the tables printed in the article
  dated_roic      return on capital from dated filings; everything else from the article
  all_criteria    dated_roic, plus a dated narrative-discount proxy and the cluster boost

Rules: bottom-quartile exit; re-entry after two consecutive quarters above the 25th
percentile (the article's rule) or above the median (its stricter variant); basket budgets
(US 60/40, Europe 50/50); pillar-3 weights inside each basket; monthly accounting and costs
as in the replication engine. Gates: binding, announced, and programme (the article's
code: everyone in from the programme date) as the non-strict reference.

Universes: United States, CHIPS Act only, IRA only, Europe. A one-basket universe is a
standalone ETF: thresholds are taken among its own companies, the whole budget goes to
them, and its benchmark is that basket's ETF (SOXX or ICLN).
"""
import argparse
import csv
import dataclasses
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))

from bta import replication as R                     # noqa: E402
from bta.criteria import Criteria                    # noqa: E402
from bta.engine import Rules, benchmarks, run_protocol  # noqa: E402
from bta.events import (UNIVERSES, active, basket_of, gate_rows, load_baskets, load_events,  # noqa: E402
                        universe_spec)
from bta.paths import RESULTS, VENDOR_COMMIT         # noqa: E402
from bta.stats import active_tstat                   # noqa: E402

MODES = {
    'article_inputs': dict(roic='article', narrative='article', cluster=0.0),
    'dated_roic': dict(roic='data', narrative='article', cluster=0.0),
    'all_criteria': dict(roic='data', narrative='data', cluster=0.05),
}
EXTRA_MODES = {   # one added criterion at a time, for the sensitivity table
    'dated_roic_plus_narrative': dict(roic='data', narrative='data', cluster=0.0),
    'dated_roic_plus_cluster': dict(roic='data', narrative='article', cluster=0.05),
}
REENTRY = {'q25': 25, 'median': 50}
GATES = ('binding', 'announced', 'programme')
SENSITIVITY = {   # name -> (rule changes, criteria changes, gate-row changes, cost multiple)
    'main': ({}, {}, {}, 1),
    'cap_35': (dict(max_position=0.35), {}, {}, 1),
    'cap_25': (dict(max_position=0.25), {}, {}, 1),
    'equal_in_basket': (dict(scheme='equal_basket'), {}, {}, 1),
    'equal_pool': (dict(scheme='equal_pool'), {}, {}, 1),
    'equal_pool_tilt': (dict(scheme='equal_pool', overweight=0.015), {}, {}, 1),
    'screened_entry': (dict(entry='screened'), {}, {}, 1),
    'exit_on_p1': (dict(filter_score='p1'), {}, {}, 1),
    'quarterly_rebalance': (dict(rebalance='quarterly'), {}, {}, 1),
    'cost_x2': ({}, {}, {}, 2),
    'tables_one_quarter_late': ({}, dict(table_lag=1), {}, 1),
    'decision_next_month': ({}, {}, dict(lag='next_month'), 1),
    'indirect_all': ({}, {}, dict(indirect='all'), 1),
    'from_first_admission': (dict(min_start=1), {}, {}, 1),
}


def t_nw(a, b):
    return active_tstat(a[:-1], b[:-1])['t_nw']


def evaluate(inp, region, spec, kw, rules, start=None, cost_multiple=1, keep=False):
    """One configuration with its two hold-all controls and its two ETF benchmarks."""
    crit = Criteria(region, spec, inp.universe, **kw)
    cost = R.COST[region]*cost_multiple
    if start is None:
        start, _ = R.first_start(inp, region, spec['window_start'], rules.min_start)
    if not start:
        return None, None
    run = run_protocol(inp, region, spec, crit, rules, start, cost)
    same = run_protocol(inp, region, spec, crit, dataclasses.replace(rules, hold_all=True), start, cost)
    equal = run_protocol(inp, region, spec, None,
                         Rules(hold_all=True, scheme='equal_pool', min_start=rules.min_start), start, cost)
    b = benchmarks(inp, region, spec, run)
    s = run['summary']
    for h in run['holdings']:                         # every holding has a published decision behind it
        assert h['ticker'] == 'CASH' or active(inp.gate_rows, h['ticker'], h['date']), h
    tot = lambda x: x[-1]/100-1
    row = dict(start=s['start'], end=s['end'], years=s['years'], total_return=s['total_return'], CAGR=s['CAGR'],
               monthly_vol_annualized=s['monthly_vol_annualized'], max_drawdown_monthly=s['max_drawdown_monthly'],
               min_holdings=s['min_holdings'], max_holdings=s['max_holdings'], final_holdings=s['final_holdings'],
               exits=s['exits'], reentries=s['reentries'], max_weight=s['max_weight'],
               mean_cash_weight=s['mean_cash_weight'], total_cost_NAV_units=s['total_cost_NAV_units'],
               hold_all_same_weights_return=same['summary']['total_return'],
               hold_all_equal_return=equal['summary']['total_return'],
               etf_mix_return=tot(b['mix']), matched_etf_return=tot(b['matched']),
               excess_vs_hold_all_same_weights_pp=100*(s['total_return']-same['summary']['total_return']),
               excess_vs_hold_all_equal_pp=100*(s['total_return']-equal['summary']['total_return']),
               excess_vs_etf_mix_pp=100*(s['total_return']-tot(b['mix'])),
               t_vs_hold_all_same_weights=t_nw(run['nav'], same['nav']),
               t_vs_hold_all_equal=t_nw(run['nav'], equal['nav']),
               t_vs_etf_mix=t_nw(run['nav'], b['mix']),
               t_hold_all_equal_vs_etf_mix=t_nw(equal['nav'], b['mix']))
    detail = dict(run=run, same=same, equal=equal, bench=b) if keep else None
    return row, detail


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', default=str(RESULTS/'article_protocol'))
    args = ap.parse_args()
    out = Path(args.output); out.mkdir(parents=True, exist_ok=True)
    baskets, events = load_baskets(), load_events()
    acc = dict(summary=[], sensitivity=[], leave_one_out=[], levels=[], holdings=[], scores=[], events=[])
    checks, figure = [], {}
    for universe in UNIVERSES:
        spec = universe_spec(baskets, universe)
        with R.benchmark_of(spec):
            run_universe(universe, spec, baskets, events, acc, checks, figure)

    def write(name, rows):
        with (out/name).open('w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
            w.writeheader(); w.writerows(rows)
    for name, rows in acc.items():
        write(name+'.csv', rows)
    (out/'figure_data.json').write_text(json.dumps(figure, separators=(',', ':'))+'\n')
    (out/'validation.json').write_text(json.dumps(dict(
        status='PASS', replication_commit=VENDOR_COMMIT, python_version=sys.version.split()[0],
        checks=checks), indent=2)+'\n')
    for r in acc['summary']:
        print(f"{r['universe']:5s} {r['gate']:9s} {r['mode']:14s} {r['reentry']:6s} {r['start']} "
              f"{100*r['total_return']:8.2f}%  hold-all {100*r['hold_all_same_weights_return']:7.2f}% / "
              f"{100*r['hold_all_equal_return']:7.2f}%  ETF {100*r['etf_mix_return']:7.2f}%  "
              f"n={r['min_holdings']}-{r['max_holdings']} maxw={r['max_weight']:.2f}")


def run_universe(universe, spec, baskets, events, acc, checks, figure):
    """All runs of one universe. Call inside R.benchmark_of(spec)."""
    region = spec['region']
    tag = dict(universe=universe, region=region)
    for gate in GATES:
        inp = R.universe_inputs(spec, gate_rows(region, gate, events=events, baskets=baskets))
        start, _ = R.first_start(inp, region, spec['window_start'])
        fig = figure.setdefault(f'{universe}_{gate}', dict(rows={}))
        for mode, kw in MODES.items():
            for name, pct in REENTRY.items():
                row, d = evaluate(inp, region, spec, kw, Rules(reentry_pct=pct), start, keep=True)
                acc['summary'].append(dict(**tag, gate=gate, mode=mode, reentry=name, **row))
                run = d['run']
                fig['d'] = run['dates']
                fig['rows'][f'{mode}_{name}'] = run['nav']
                fig['rows'][f'hold_all_same_weights_{mode}'] = d['same']['nav']
                fig['rows']['hold_all_equal'] = d['equal']['nav']
                fig['rows']['etf_mix'] = d['bench']['mix']
                key = dict(**tag, gate=gate, mode=mode, reentry=name)
                for i, date in enumerate(run['dates']):
                    acc['levels'].append(dict(**key, date=date, NAV=run['nav'][i],
                                              hold_all_same_weights=d['same']['nav'][i],
                                              hold_all_equal=d['equal']['nav'][i], etf_mix=d['bench']['mix'][i],
                                              matched_etf_mix=d['bench']['matched'][i]))
                if gate != 'programme':
                    acc['holdings'] += [dict(**key, **h) for h in run['holdings']]
                    acc['events'] += [dict(**key, **e, price_multiple_to_end=(
                        R.price_multiple(inp, region, e['ticker'], e['date']) if e['ticker'] else ''))
                        for e in run['events']]
                    if name == 'q25':
                        acc['scores'] += [dict(**tag, gate=gate, mode=mode, **s) for s in run['scores']]
        checks.append(dict(**tag, gate=gate, start=start, runs=len(MODES)*len(REENTRY),
                           check='every holding has a usable decision; accounting through the replication cost model',
                           status='PASS'))
        if gate == 'programme':
            continue
        # one change at a time around the main configuration (re-entry above the 25th percentile)
        for mode, kw in {**MODES, **EXTRA_MODES}.items():
            for name, (rule_kw, crit_kw, gate_kw, cost_multiple) in SENSITIVITY.items():
                if mode in EXTRA_MODES and name != 'main':
                    continue
                alt = (R.universe_inputs(spec, gate_rows(region, gate, events=events, baskets=baskets, **gate_kw))
                       if gate_kw else inp)
                row, _ = evaluate(alt, region, spec, dict(kw, **crit_kw), Rules(**rule_kw), None, cost_multiple)
                acc['sensitivity'].append(dict(**tag, gate=gate, mode=mode, variant=name, **row))
        # leave one company out at a time
        for drop in sorted(basket_of(spec)):
            sub = R.universe_inputs(spec, gate_rows(region, gate, events=events, baskets=baskets))
            if not any(t == drop for d in R.calendar(sub, region, start) for t in R.covered(sub, region, d)[0]):
                continue
            sub.universe = {t: u for t, u in sub.universe.items() if t != drop}
            sub.feature_cache = {}
            for mode in ('dated_roic', 'all_criteria'):
                row, _ = evaluate(sub, region, spec, MODES[mode], Rules())
                if row:
                    acc['leave_one_out'].append(dict(**tag, gate=gate, mode=mode, dropped=drop, **row))


if __name__ == '__main__':
    main()
