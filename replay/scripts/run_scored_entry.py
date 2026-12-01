#!/usr/bin/env python3
"""Step 5. The protocol backtests again with scored entry: a company is bought only when its score
is above the median (Q50) or in the top quarter (Q75) of the companies scored at that review,
instead of at its first review whatever its score (the article's event-driven entry).

    python3 scripts/run_scored_entry.py [--output results/scored_entry]

Only entry changes. A company below the entry line waits on the watch list and is bought at the
first review at which its score is above the line. Exit stays in the bottom quarter of the same
score, and a sold company is bought back like a new one, at the first review above the entry line:
the replication's ranked rules work the same way. Universes, gates, scores, weights, costs and
controls are those of the study each run comes from:

  article_protocol  step 2: the article's four universes, three scoring modes, the composite score
  dated_inputs      step 3: dated inputs; exit on the composite, the moving score or its pillar-1 part
  moving_all_us     step 3 extended: all US policies on the moving score, group budgets or equal weights
  added_pillars     step 4: the moving score with each added pillar, 16 cases

Every case is also run with the article's entry (entry=all) and checked against the stored result
of its study. The controls are those of the studies: every eligible company held at the same
weights, and the ETF mix.

Each configuration of the first three studies is also launched afresh at every quarterly review
under the three entry rules, as steps 2 and 3 did for the article's entry.

Writes results/scored_entry/: summary.csv (one row per run), launches.csv (the same configurations
launched at every review), levels.csv (monthly values of the scored-entry runs with their controls),
events.csv (every purchase, sale and watch-list decision of
the scored-entry runs, with the score value and the line it was judged against) and validation.json.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bta import replication as R                     # noqa: E402
from bta.criteria import Criteria                    # noqa: E402
from bta.dated_inputs import DatedInputs             # noqa: E402
from bta.engine import Rules, benchmarks, run_protocol  # noqa: E402
from bta.events import gate_rows, load_baskets, load_events, universe_spec  # noqa: E402
from bta.paths import RESULTS, VENDOR_COMMIT         # noqa: E402
from bta.pillar_data import PillarCriteria, PillarData  # noqa: E402
from bta.stats import years_between                  # noqa: E402

import run_added_pillars as PL                       # noqa: E402
import run_article_protocol as AP                    # noqa: E402
import run_dated_inputs as DI                        # noqa: E402
import run_moving_all_us as MV                       # noqa: E402

ENTRY = {'all': {},
         'q50': dict(entry='quantile', entry_pct=50, reentry_pct=50, reentry_streak=1),
         'q75': dict(entry='quantile', entry_pct=75, reentry_pct=75, reentry_streak=1)}
ARTICLE = ('US', 'CHIPS', 'IRA', 'EU')
GATES = ('binding', 'announced')
DATED_RULES = ('composite', 'moving', 'moving_p1')    # step 3's rules that judge entry, exit and re-entry on one score
BUYS = ('ENTER', 'REENTER')


def stored(path, *key):
    with (RESULTS/path).open(encoding='utf-8') as f:
        return {tuple(r[k] for k in key): r for r in csv.DictReader(f)}


def first_review_exits(run):
    """Bottom-quarter sales made at the first review after the company's first purchase (the
    count of the exit research: 71 of the 95 sales of step 2's 24 runs)."""
    reviews = [d for d in run['dates'] if R.is_quarter_end(d)]
    last, n = {}, 0
    for e in run['events']:
        if e['event'] == 'EXIT_BOTTOM_QUARTILE':
            i = reviews.index(e['date'])
            n += int(i > 0 and last.get(e['ticker']) == ('ENTER', reviews[i-1]))
        if e['ticker']:
            last[e['ticker']] = (e['event'], e['date'])
    return n


def check_purchases(run, rules):
    """Under scored entry every purchase is above the entry line of its review."""
    if rules.entry != 'quantile':
        return
    for e in run['events']:
        if e['event'] in BUYS:
            assert e['threshold'] != '' and e['score'] > e['threshold'], e


def common(run, admit, t, hold_return, hold_nav, etf_return, etf_nav):
    s, ev = run['summary'], run['events']
    bought = {e['ticker'] for e in ev if e['event'] in BUYS}
    scored = {x['ticker'] for x in run['scores']}
    return dict(start=s['start'], end=s['end'], years=s['years'], total_return=s['total_return'], CAGR=s['CAGR'],
                monthly_vol_annualized=s['monthly_vol_annualized'], max_drawdown_monthly=s['max_drawdown_monthly'],
                min_holdings=s['min_holdings'], max_holdings=s['max_holdings'], final_holdings=s['final_holdings'],
                mean_cash_weight=s['mean_cash_weight'], entries=sum(e['event'] == 'ENTER' for e in ev),
                exits=s['exits'], reentries=s['reentries'], first_review_exits=first_review_exits(run),
                scored_companies=len(scored), never_bought=len(scored-bought),
                admit_all_return=admit['summary']['total_return'],
                excess_vs_admit_all_pp=100*(s['total_return']-admit['summary']['total_return']),
                t_vs_admit_all=t(run['nav'], admit['nav']) if run is not admit else 0.0,
                hold_all_return=hold_return, excess_vs_hold_all_pp=100*(s['total_return']-hold_return),
                t_vs_hold_all=t(run['nav'], hold_nav),
                etf_mix_return=etf_return, t_vs_etf_mix=t(run['nav'], etf_nav))


def keep(acc, key, run, admit, hold_nav, etf_nav, multiple):
    """Levels and events of a scored-entry run."""
    if key['entry'] == 'all':
        return
    for i, d in enumerate(run['dates']):
        acc['levels'].append(dict(**key, date=d, NAV=run['nav'][i], admit_all=admit['nav'][i],
                                  hold_all=hold_nav[i], etf_mix=etf_nav[i] if i < len(etf_nav) else ''))
    for e in run['events']:
        acc['events'].append(dict(**key, date=e['date'], ticker=e['ticker'], event=e['event'], value=e['score'],
                                  threshold=e['threshold'], note=e['note'],
                                  price_multiple_to_end=multiple(e['ticker'], e['date']) if e['ticker'] else ''))


def launch_rows(acc, key, dates, etf, run_at, rules_of, hold_rules, reference):
    """The configuration launched afresh at every quarterly review but the last, to the same end,
    under each entry rule, with holding everything and the ETF mix over the same months."""
    for launch in [d for d in dates[:-1] if R.is_quarter_end(d)]:
        i0 = dates.index(launch)
        row = dict(**key, start=launch, years=years_between(launch, dates[-1]))
        for e, e_kw in ENTRY.items():
            row[e+'_return'] = run_at(rules_of(e_kw), launch)['nav'][-1]/100-1
        row['hold_all_return'] = run_at(hold_rules, launch)['nav'][-1]/100-1
        row['etf_return'] = etf[-1]/etf[i0]-1
        if i0 == 0:
            assert abs(row['all_return']-reference) < 1e-9, key
        acc['launches'].append(row)


def article_protocol(acc, checks):
    """Step 2: the article's protocol with every criterion, its three scoring modes."""
    ref = stored('article_protocol/summary.csv', 'universe', 'gate', 'mode', 'reentry')
    baskets, events = load_baskets(), load_events()
    for universe in ARTICLE:
        spec = universe_spec(baskets, universe)
        region = spec['region']
        with R.benchmark_of(spec):
            for gate in GATES:
                inp = R.universe_inputs(spec, gate_rows(region, gate, events=events, baskets=baskets))
                start, _ = R.first_start(inp, region, spec['window_start'])
                for mode, kw in AP.MODES.items():
                    out = {e: AP.evaluate(inp, region, spec, kw, Rules(**e_kw), start, keep=True) for e, e_kw in ENTRY.items()}
                    old = float(ref[universe, gate, mode, 'q25']['total_return'])
                    assert abs(out['all'][0]['total_return']-old) < 1e-9, (universe, gate, mode)
                    admit = out['all'][1]['run']
                    for e, (row, d) in out.items():
                        assert d['same']['nav'] == out['all'][1]['same']['nav']
                        check_purchases(d['run'], Rules(**ENTRY[e]))
                        key = dict(study='article_protocol', universe=universe, gate=gate, mode=mode, score='composite',
                                   scheme='pillar 3', entry=e)
                        acc['summary'].append(dict(**key, **common(
                            d['run'], admit, AP.t_nw, row['hold_all_same_weights_return'], d['same']['nav'],
                            row['etf_mix_return'], d['bench']['mix'])))
                        keep(acc, key, d['run'], admit, d['same']['nav'], d['bench']['mix'],
                             lambda t, date: R.price_multiple(inp, region, t, date))
                    crit = Criteria(region, spec, inp.universe, **kw)
                    launch_rows(acc, dict(study='article_protocol', universe=universe, gate=gate, mode=mode,
                                          score='composite', scheme='pillar 3'), admit['dates'], out['all'][1]['bench']['mix'],
                                lambda rules, at: run_protocol(inp, region, spec, crit, rules, at),
                                lambda e_kw: Rules(**e_kw), Rules(hold_all=True), old)
                checks.append(dict(study='article_protocol', universe=universe, gate=gate, status='PASS',
                                   check='the article\'s entry reproduces step 2 (re-entry above Q25) in every mode'))
        print('article_protocol', universe, flush=True)


def dated_inputs(acc, checks):
    """Step 3: dated inputs; exit and entry judged on the composite, the moving score or its pillar-1 part."""
    ref = stored('dated_inputs/summary.csv', 'universe', 'gate', 'mode', 'rule', 'reentry')
    baskets, events = load_baskets(), load_events()
    dated = DI.Dated()
    for universe in ARTICLE:
        spec = universe_spec(baskets, universe)
        region = spec['region']
        with R.benchmark_of(spec):
            for gate in GATES:
                inp = R.universe_inputs(spec, gate_rows(region, gate, events=events, baskets=baskets))
                start, _ = R.first_start(inp, region, spec['window_start'])
                kw = dated.kw('dated_inputs', inp, region)
                for rule in DATED_RULES:
                    out = {e: AP.evaluate(inp, region, spec, kw, Rules(**DI.RULES[rule], **e_kw), start, keep=True)
                           for e, e_kw in ENTRY.items()}
                    old = float(ref[universe, gate, 'dated_inputs', rule, 'q25']['total_return'])
                    assert abs(out['all'][0]['total_return']-old) < 1e-9, (universe, gate, rule)
                    admit = out['all'][1]['run']
                    for e, (row, d) in out.items():
                        check_purchases(d['run'], Rules(**ENTRY[e]))
                        key = dict(study='dated_inputs', universe=universe, gate=gate, mode='dated_inputs', score=rule,
                                   scheme='pillar 3', entry=e)
                        acc['summary'].append(dict(**key, **common(
                            d['run'], admit, AP.t_nw, row['hold_all_same_weights_return'], d['same']['nav'],
                            row['etf_mix_return'], d['bench']['mix'])))
                        keep(acc, key, d['run'], admit, d['same']['nav'], d['bench']['mix'],
                             lambda t, date: R.price_multiple(inp, region, t, date))
                    crit = Criteria(region, spec, inp.universe, **kw)
                    launch_rows(acc, dict(study='dated_inputs', universe=universe, gate=gate, mode='dated_inputs',
                                          score=rule, scheme='pillar 3'), admit['dates'], out['all'][1]['bench']['mix'],
                                lambda rules, at: run_protocol(inp, region, spec, crit, rules, at),
                                lambda e_kw, rule=rule: Rules(**DI.RULES[rule], **e_kw), Rules(hold_all=True), old)
                checks.append(dict(study='dated_inputs', universe=universe, gate=gate, status='PASS',
                                   check='the article\'s entry reproduces step 3 (re-entry above Q25) for every rule'))
        print('dated_inputs', universe, flush=True)


def moving_all_us(acc, checks):
    """All US policies on the moving score, group budgets or equal weights."""
    ref = stored('moving_all_us/summary.csv', 'universe', 'gate', 'rule', 'scheme', 'reentry')
    for universe in MV.UNIVERSES:
        for gate in GATES:
            S = MV.Setup(universe, gate)
            ranked = {k: [v for _, v, _ in path] for k, path in MV.stored_ranked(universe, gate).items() if k in MV.RANKED}
            end = None
            for rule, rule_kw in MV.RULES.items():
                for scheme, name in MV.SCHEMES.items():
                    runs = {e: S.run(Rules(scheme=name, **rule_kw, **e_kw)) for e, e_kw in ENTRY.items()}
                    old = float(ref[universe, gate, rule, scheme, 'q25']['total_return'])
                    assert abs(runs['all']['summary']['total_return']-old) < 1e-9, (universe, gate, rule, scheme)
                    admit = runs['all']
                    end = admit['dates'][-1]
                    for e, run in runs.items():
                        check_purchases(run, Rules(**ENTRY[e]))
                        row, same, _, mix = MV.summary_row(S, run, scheme, ranked)
                        key = dict(study='moving_all_us', universe=universe, gate=gate, mode='dated_inputs', score=rule,
                                   scheme=scheme, entry=e)
                        acc['summary'].append(dict(**key, **common(
                            run, admit, MV.t_nw, row['hold_all_same_weights_return'], same['nav'],
                            row['etf_mix_return'], mix)))
                        keep(acc, key, run, admit, same['nav'], mix,
                             lambda t, date: S.inp.price(t, end, MV.REGION)/S.inp.price(t, date, MV.REGION))
                    launch_rows(acc, dict(study='moving_all_us', universe=universe, gate=gate, mode='dated_inputs',
                                          score=rule, scheme=scheme), admit['dates'],
                                MV.etf_mix(S.inp, S.spec, admit['dates']), lambda rules, at: S.run(rules, at),
                                lambda e_kw, rule_kw=rule_kw, name=name: Rules(scheme=name, **rule_kw, **e_kw),
                                Rules(hold_all=True, scheme=name, filter_score='moving'), old)
            checks.append(dict(study='moving_all_us', universe=universe, gate=gate, status='PASS',
                               check='the article\'s entry reproduces the all-US moving study for both rules and weightings'))
            print('moving_all_us', universe, gate, flush=True)


def pillar_rows(acc, base, runs, hold, etf, multiple):
    """The added-pillar scores of one case under one entry rule, against the moving score under the same rule."""
    for e in ENTRY:
        ref = runs['moving', e]
        for score in PL.SCORES:
            run, admit = runs[score, e], runs[score, 'all']
            check_purchases(run, Rules(**ENTRY[e]))
            key = dict(**base, score=score, entry=e)
            row = common(run, admit, MV.t_nw, hold['summary']['total_return'], hold['nav'], etf[-1]/100-1, etf)
            row.update(moving_return=ref['summary']['total_return'],
                       excess_vs_moving_pp=100*(run['summary']['total_return']-ref['summary']['total_return']),
                       t_vs_moving=MV.t_nw(run['nav'], ref['nav']) if run is not ref else 0.0)
            acc['summary'].append(dict(**key, **row))
            keep(acc, key, run, admit, hold['nav'], etf, multiple)


def added_pillars(acc, checks):
    """Step 4: the moving score with each added pillar, on the article's universes and all US policies."""
    ref = stored('added_pillars/summary.csv', 'study', 'universe', 'gate', 'scheme', 'score')
    baskets, events = load_baskets(), load_events()
    kw = {k: v for k, v in DI.MODES['dated_inputs'].items() if k != 'dated'}
    for universe in PL.ARTICLE:
        spec = universe_spec(baskets, universe)
        region = spec['region']
        with R.benchmark_of(spec):
            inp = R.universe_inputs(spec, gate_rows(region, 'binding', events=events, baskets=baskets))
            start, _ = R.first_start(inp, region, spec['window_start'])
            dated = DatedInputs(inp, region)
            crit = PillarCriteria(Criteria(region, spec, inp.universe, dated=dated, **kw), PillarData(inp, region, dated))
            runs = {(s, e): run_protocol(inp, region, spec, crit, Rules(filter_score=s, **e_kw), start, R.COST[region])
                    for s in PL.SCORES for e, e_kw in ENTRY.items()}
            hold = run_protocol(inp, region, spec, crit, Rules(hold_all=True), start, R.COST[region])
            etf = benchmarks(inp, region, spec, runs['moving', 'all'])['mix']
            for s in PL.SCORES:
                old = float(ref['article', universe, 'binding', 'pillar 3', s]['total_return'])
                assert abs(runs[s, 'all']['summary']['total_return']-old) < 1e-9, (universe, s)
            pillar_rows(acc, dict(study='added_pillars', universe=universe, gate='binding', mode='article',
                                  scheme='pillar 3'), runs, hold, etf, lambda t, date: R.price_multiple(inp, region, t, date))
        checks.append(dict(study='added_pillars', universe=universe, gate='binding', status='PASS',
                           check='the article\'s entry reproduces step 4 for every score'))
        print('added_pillars', universe, flush=True)
    for universe in PL.ALL_US:
        for gate in GATES:
            S = MV.Setup(universe, gate)
            crit = PillarCriteria(S.criteria(), PillarData(S.inp, 'US', S.dated))
            for scheme, name in MV.SCHEMES.items():
                runs = {(s, e): S.run(Rules(filter_score=s, scheme=name, **e_kw), criteria=crit)
                        for s in PL.SCORES for e, e_kw in ENTRY.items()}
                hold = S.run(Rules(hold_all=True, scheme=name, filter_score='moving'))
                dates = runs['moving', 'all']['dates']
                etf = MV.etf_mix(S.inp, S.spec, dates)
                for s in PL.SCORES:
                    old = float(ref['all_us', universe, gate, scheme, s]['total_return'])
                    assert abs(runs[s, 'all']['summary']['total_return']-old) < 1e-9, (universe, gate, scheme, s)
                end = dates[-1]
                pillar_rows(acc, dict(study='added_pillars', universe=universe, gate=gate, mode='all_us', scheme=scheme),
                            runs, hold, etf, lambda t, date: S.inp.price(t, end, 'US')/S.inp.price(t, date, 'US'))
            checks.append(dict(study='added_pillars', universe=universe, gate=gate, status='PASS',
                               check='the article\'s entry reproduces step 4 for every score and weighting'))
            print('added_pillars', universe, gate, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', default=str(RESULTS/'scored_entry'))
    args = ap.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    acc = dict(summary=[], launches=[], levels=[], events=[])
    checks = []
    article_protocol(acc, checks)
    dated_inputs(acc, checks)
    moving_all_us(acc, checks)
    added_pillars(acc, checks)

    def write(name, rows):
        fields = []
        for r in rows:
            fields += [k for k in r if k not in fields]
        with (out/name).open('w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=fields, lineterminator='\n', restval='')
            w.writeheader()
            w.writerows(rows)
    for name, rows in acc.items():
        write(name+'.csv', rows)
    step2 = [r for r in acc['summary'] if r['study'] == 'article_protocol' and r['entry'] == 'all']
    assert len(step2) == 24 and sum(r['exits'] for r in step2) == 95 and sum(r['first_review_exits'] for r in step2) == 71
    checks.append(dict(study='article_protocol', status='PASS', check='the article\'s entry: 71 of the 95 bottom-quarter '
                       'sales of the 24 runs come at the first review after admission, as the exit research found'))
    checks.append(dict(study='all', status='PASS', check='every purchase under scored entry is above its review\'s entry line'))
    checks.append(dict(study='all', status='PASS', check=f"{len(acc['launches'])} launches; the first review "
                       'reproduces each main run'))
    (out/'validation.json').write_text(json.dumps(dict(
        status='PASS', replication_commit=VENDOR_COMMIT, python_version=sys.version.split()[0], checks=checks),
        indent=2)+'\n')


if __name__ == '__main__':
    main()
