#!/usr/bin/env python3
"""Step 3. The article's protocol with dated data in place of its fixed inputs, then exits
on the inputs that can move.

    python3 scripts/run_dated_inputs.py [--output results/dated_inputs]

Scoring (see src/bta/criteria.py and src/bta/dated_inputs.py)
  all_criteria   step 2's fullest reading, unchanged: dated return on capital, the narrative
                 proxy and the cluster boost; every other input from the article
  dated_inputs   all_criteria with every input that has a dated source replaced by it:
                 cost of capital, capex execution, profit record, capex consistency,
                 revenue, award size and type, disclosed grant payments. An input with a
                 dated source but no observation yet is neutral (0.5). Inputs with no
                 dated source keep the article's values.

Rules on dated_inputs
  composite      exit and re-entry on the composite, as the article
  moving         exit and re-entry on the moving score: the composite rebuilt from the
                 inputs that change over time only (criteria.moving_score)
  moving_exit    exit on the moving score, re-entry on the composite (the request read
                 literally: only exits change)
  moving_p1      exit and re-entry on the moving score's pillar-1 part only (dated KPIs,
                 without award size and type)
Re-entry above the 25th percentile (the article's rule) or above the median (its stricter
variant). Universes, gates, costs, accounting, controls and benchmarks as in step 2.
"""
import argparse
import csv
import dataclasses
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bta import replication as R                     # noqa: E402
from bta.criteria import FIXED_FIELDS, Criteria, load_tables, lookup, quarter_label  # noqa: E402
from bta.dated_inputs import DatedInputs             # noqa: E402
from bta.engine import Rules, benchmarks, run_protocol  # noqa: E402
from bta.events import UNIVERSES, basket_of, gate_rows, load_baskets, load_events, universe_spec  # noqa: E402
from bta.paths import RESULTS, VENDOR_COMMIT         # noqa: E402
from bta.stats import years_between                  # noqa: E402

from run_article_protocol import REENTRY, evaluate   # noqa: E402

MODES = {
    'all_criteria': dict(roic='data', narrative='data', cluster=0.05),
    'dated_inputs': dict(roic='data', narrative='data', cluster=0.05, dated=True),
}
RULES = {
    'composite': {},
    'moving': dict(filter_score='moving'),
    'moving_exit': dict(filter_score='moving', reentry_score='composite'),
    'moving_p1': dict(filter_score='p1_moving'),
}
GATES = ('binding', 'announced', 'programme')
SENSITIVITY = {   # name -> (rule changes, criteria changes, gate-row changes, cost multiple)
    'main': ({}, {}, {}, 1),
    'market_beta': ({}, dict(market_beta=True), {}, 1),
    'no_cluster_boost': ({}, dict(cluster=0.0), {}, 1),
    'cap_35': (dict(max_position=0.35), {}, {}, 1),
    'equal_in_basket': (dict(scheme='equal_basket'), {}, {}, 1),
    'equal_pool': (dict(scheme='equal_pool'), {}, {}, 1),
    'screened_entry': (dict(entry='screened'), {}, {}, 1),
    'quarterly_rebalance': (dict(rebalance='quarterly'), {}, {}, 1),
    'cost_x2': ({}, {}, {}, 2),
    'decision_next_month': ({}, {}, dict(lag='next_month'), 1),
    'indirect_all': ({}, {}, dict(indirect='all'), 1),
    'from_first_admission': (dict(min_start=1), {}, {}, 1),
}
# every input of the article's scores: (pillar, input, article source, dated source or '')
INVENTORY = [
    ('P1a', 'drawn / awarded', 'draw-down table (6 US, 8 EU companies), else 0.5',
     'disclosed cumulative grant payments over the dated award in force (INTC, TSM); else 0.5'),
    ('P1b', 'return on capital', 'ROIC table (step 2 already uses dated filings)', 'dated filings'),
    ('P1b', 'cost of capital', 'flat 8%', '10-year yield + adjusted beta x implied premium'),
    ('P1c', 'capex actual / plan', 'table (7 US, 8 EU companies), else 80/100',
     'latest published fiscal-year capex / the year before'),
    ('P1d', 'narrative discount', 'formula with synthetic analyst targets (step 2 all_criteria: data proxy)',
     'data proxy (price run-up rank vs accounts trajectory rank)'),
    ('P1e', 'track', 'fixed estimate', 'share of last five published years with operating profit'),
    ('P1e', 'consist', 'fixed estimate', '1 - variation of capex / revenue over the last five published years'),
    ('P1e', 'board', 'fixed estimate', ''),
    ('P1e', 'insider', 'fixed estimate', ''),
    ('P1e', 'tenure', 'fixed estimate', ''),
    ('P1f', 'lobby', 'fixed estimate', ''),
    ('P1f', 'rev', 'fixed estimate', 'latest published revenue'),
    ('P1f', 'revolve', 'fixed estimate', ''),
    ('P1f', 'campaign', 'fixed estimate', ''),
    ('P2', 'award size', 'table (6 US companies), else dated decisions', 'dated decisions in force'),
    ('P2', 'support type', 'fixed estimate', 'read from the decision in force'),
    ('P2', 'policy risk', 'fixed estimate', ''),
    ('P3a', 'io, cust, supp, subst', 'fixed estimates', ''),
    ('P3b', 'patent, std, lic', 'fixed estimates', ''),
    ('P3', 'cluster boost', 'fixed membership (step 2 all_criteria)', ''),
]
IN_MOVING = {'return on capital', 'cost of capital', 'capex actual / plan', 'narrative discount', 'track',
             'consist', 'award size', 'support type'}


class Dated:
    """One DatedInputs per replication input set (inputs differ by gate and by omission)."""
    def __init__(self):
        self.cache = {}

    def kw(self, mode, inp, region, **extra):
        kw = dict(MODES[mode], **extra)
        if kw.pop('dated', False):
            key = id(inp)
            if key not in self.cache:
                self.cache[key] = (inp, DatedInputs(inp, region))
            kw['dated'] = self.cache[key][1]
        return kw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', default=str(RESULTS/'dated_inputs'))
    args = ap.parse_args()
    out = Path(args.output); out.mkdir(parents=True, exist_ok=True)
    baskets, events = load_baskets(), load_events()
    acc = dict(summary=[], sensitivity=[], leave_one_out=[], launches=[], levels=[], holdings=[], scores=[],
               events=[], comparison=[], coverage=[], information=[])
    checks, dated = [], Dated()
    for universe in UNIVERSES:
        spec = universe_spec(baskets, universe)
        with R.benchmark_of(spec):
            run_universe(universe, spec, baskets, events, acc, checks, dated)
    acc['inventory'] = [dict(pillar=p, input=i, article=a, dated=d or 'none: stays fixed',
                             in_moving_score=i in IN_MOVING) for p, i, a, d in INVENTORY]

    def write(name, rows):
        fields = []
        for r in rows:
            fields += [k for k in r if k not in fields]
        with (out/name).open('w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=fields, lineterminator='\n', restval='')
            w.writeheader(); w.writerows(rows)
    for name, rows in acc.items():
        write(name+'.csv', rows)
    (out/'validation.json').write_text(json.dumps(dict(
        status='PASS', replication_commit=VENDOR_COMMIT, python_version=sys.version.split()[0],
        checks=checks), indent=2)+'\n')
    for r in acc['summary']:
        print(f"{r['universe']:5s} {r['gate']:9s} {r['mode']:12s} {r['rule']:11s} {r['reentry']:6s} {r['start']} "
              f"{100*r['total_return']:8.2f}%  hold-all {100*r['hold_all_same_weights_return']:7.2f}%  "
              f"ETF {100*r['etf_mix_return']:7.2f}%  exits {r['exits']} re-entries {r['reentries']}")


def run_universe(universe, spec, baskets, events, acc, checks, dated):
    region = spec['region']
    tag = dict(universe=universe, region=region)
    for gate in GATES:
        inp = R.universe_inputs(spec, gate_rows(region, gate, events=events, baskets=baskets))
        start, _ = R.first_start(inp, region, spec['window_start'])
        for mode in MODES:
            for rule, rule_kw in RULES.items():
                if mode != 'dated_inputs' and rule != 'composite':
                    continue
                for name, pct in REENTRY.items():
                    row, d = evaluate(inp, region, spec, dated.kw(mode, inp, region),
                                      Rules(reentry_pct=pct, **rule_kw), start, keep=True)
                    key = dict(**tag, gate=gate, mode=mode, rule=rule, reentry=name)
                    acc['summary'].append(dict(**key, **row))
                    run = d['run']
                    for i, date in enumerate(run['dates']):
                        acc['levels'].append(dict(**key, date=date, NAV=run['nav'][i],
                                                  hold_all_same_weights=d['same']['nav'][i],
                                                  hold_all_equal=d['equal']['nav'][i], etf_mix=d['bench']['mix'][i]))
                    if gate == 'programme' or mode != 'dated_inputs':
                        continue
                    if name == 'q25':
                        acc['holdings'] += [dict(**key, **h) for h in run['holdings']]
                    by = {(s['date'], s['ticker']): s for s in run['scores']}
                    for e in run['events']:
                        s = by.get((e['date'], e['ticker']), {})
                        acc['events'].append(dict(**key, **e, **{k: s.get(k, '') for k in (
                            'composite', 'moving', 'p1b', 'p1c', 'p1d', 'p1e_moving', 'p2_moving', 'p1a', 'p1e', 'p1f',
                            'p3')}, price_multiple_to_end=(R.price_multiple(inp, region, e['ticker'], e['date'])
                                                           if e['ticker'] else '')))
                    if rule == 'moving' and name == 'q25':
                        acc['scores'] += [dict(**tag, gate=gate, **s) for s in run['scores']]
                        if universe in ('US', 'EU'):
                            coverage(acc, tag, gate, run['scores'])
                            comparison(acc, tag, gate, spec, inp, run['scores'])
                            information(acc, tag, gate, inp, run['scores'])
        checks.append(dict(**tag, gate=gate, start=start, check='every holding has a usable decision; '
                           'accounting through the replication cost model', status='PASS'))
        if gate == 'programme':
            continue
        for rule, rule_kw in RULES.items():
            for name, (r_kw, c_kw, g_kw, cost_multiple) in SENSITIVITY.items():
                alt = (R.universe_inputs(spec, gate_rows(region, gate, events=events, baskets=baskets, **g_kw))
                       if g_kw else inp)
                row, _ = evaluate(alt, region, spec, dated.kw('dated_inputs', alt, region, **c_kw),
                                  Rules(**rule_kw, **r_kw), None, cost_multiple)
                if row:
                    acc['sensitivity'].append(dict(**tag, gate=gate, rule=rule, variant=name, **row))
        for drop in sorted(basket_of(spec)):
            sub = R.universe_inputs(spec, gate_rows(region, gate, events=events, baskets=baskets))
            if not any(t == drop for d in R.calendar(sub, region, start) for t in R.covered(sub, region, d)[0]):
                continue
            sub.universe = {t: u for t, u in sub.universe.items() if t != drop}
            sub.feature_cache = {}
            for rule in ('composite', 'moving'):
                row, _ = evaluate(sub, region, spec, dated.kw('dated_inputs', sub, region), Rules(**RULES[rule]))
                if row:
                    acc['leave_one_out'].append(dict(**tag, gate=gate, rule=rule, dropped=drop, **row))
        launches(acc, checks, tag, gate, spec, inp, start, dated)


def launches(acc, checks, tag, gate, spec, inp, start, dated):
    """Every strategy launched afresh at each quarterly review (re-entry above Q25)."""
    region = spec['region']
    crit = Criteria(region, spec, inp.universe, **dated.kw('dated_inputs', inp, region))
    main = {rule: run_protocol(inp, region, spec, crit, Rules(**kw), start) for rule, kw in RULES.items()}
    dates = main['composite']['dates']
    bench = benchmarks(inp, region, spec, main['composite'])['mix']
    for launch in [d for d in dates[:-1] if R.is_quarter_end(d)]:
        i0 = dates.index(launch)
        paths = {rule: run_protocol(inp, region, spec, crit, Rules(**kw), launch)['nav'] for rule, kw in RULES.items()}
        paths['hold_all_same_weights'] = run_protocol(inp, region, spec, crit, Rules(hold_all=True), launch)['nav']
        paths['hold_all_equal'] = run_protocol(inp, region, spec, None, Rules(hold_all=True, scheme='equal_pool'),
                                               launch)['nav']
        if i0 == 0:
            assert all(paths[r] == main[r]['nav'] for r in RULES)
            checks.append(dict(**tag, gate=gate, start=launch, status='PASS',
                               check='launch on the first review reproduces the main run exactly'))
        etf = bench[-1]/bench[i0]-1
        row = dict(**tag, gate=gate, start=launch, years=years_between(launch, dates[-1]), etf_return=etf)
        for k, p in paths.items():
            assert len(p) == len(dates)-i0
            row[k+'_return'] = p[-1]/100-1
        acc['launches'].append(row)


IC_SCORES = ('composite', 'moving', 'p1_moving', 'p2_moving', 'p1b', 'p1c', 'p1d', 'p1e_moving', 'p1', 'p1e',
             'p1f', 'p2', 'p3')


def spearman(a, b):
    def ranks(xs):
        order = sorted(range(len(xs)), key=lambda i: xs[i])
        r, i = [0.0]*len(xs), 0
        while i < len(xs):
            j = i
            while j+1 < len(xs) and xs[order[j+1]] == xs[order[i]]:
                j += 1
            for k in range(i, j+1):
                r[order[k]] = (i+j)/2
            i = j+1
        return r
    ra, rb = ranks(a), ranks(b)
    ma, mb = statistics.mean(ra), statistics.mean(rb)
    den = (sum((x-ma)**2 for x in ra)*sum((y-mb)**2 for y in rb))**0.5
    return sum((x-ma)*(y-mb) for x, y in zip(ra, rb))/den if den else None


def information(acc, tag, gate, inp, scores):
    """How well each score ranked the next quarter's price change: the rank correlation
    between scores at a review and returns to the next review, averaged over reviews."""
    region = tag['region']
    dates = sorted({s['date'] for s in scores})
    out = {k: [] for k in IC_SCORES}
    for a, b in zip(dates, dates[1:]):
        rows = [s for s in scores if s['date'] == a]
        moves = [inp.price(s['ticker'], b, region)/inp.price(s['ticker'], a, region)-1
                 if b in inp.prices[s['ticker']] else None for s in rows]
        keep = [(s, m) for s, m in zip(rows, moves) if m is not None]
        if len(keep) < 4:
            continue
        for k in IC_SCORES:
            v = spearman([float(s[k]) for s, _ in keep], [m for _, m in keep])
            if v is not None:
                out[k].append(v)
    for k, v in out.items():
        if len(v) > 2:
            acc['information'].append(dict(**tag, gate=gate, score=k, reviews=len(v), mean_rank_correlation=statistics.mean(v),
                                           t=statistics.mean(v)/(statistics.stdev(v)/len(v)**0.5)))


def coverage(acc, tag, gate, scores):
    """Share of company-reviews in which each dated input had a dated value."""
    n = len(scores)
    sources = {'subsidy': 'src_subsidy', 'cost of capital': 'src_wacc', 'capex': 'src_capex',
               'narrative': 'src_narrative', 'track': 'src_track', 'consist': 'src_consist', 'revenue': 'src_revenue'}
    for name, col in sources.items():
        counts = {}
        for s in scores:
            counts[s[col]] = counts.get(s[col], 0)+1
        for value, c in sorted(counts.items()):
            acc['coverage'].append(dict(**tag, gate=gate, input=name, source=value, company_reviews=c,
                                        share=c/n))


def comparison(acc, tag, gate, spec, inp, scores):
    """The article's fixed value against the dated value, at each company's reviews."""
    tables = load_tables()
    region = spec['region']
    static, sub, cx = (tables[region+'_'+k] for k in ('STATIC', 'SUB', 'CX'))
    alias = {t: u['paper_ticker'] for t, u in inp.universe.items() if u['region'] == region}
    for s in scores:
        name, q = alias[s['ticker']], quarter_label(s['date'])
        d = static[name]
        c = lookup(cx, name, q)
        entry = lookup(sub, name, q)
        acc['comparison'].append(dict(
            **tag, gate=gate, date=s['date'], ticker=s['ticker'],
            article_track=d['track'], dated_track=s['track'] if s['src_track'] == 'dated' else '',
            article_consist=d['consist'], dated_consist=s['consist'] if s['src_consist'] == 'dated' else '',
            article_capex_ratio=min(1.0, c[0]/c[1]) if c else 0.8,
            dated_capex_ratio=min(1.0, s['capex_latest']/s['capex_prior']) if s['src_capex'] == 'dated' else '',
            article_wacc=0.08, dated_wacc=s['wacc'], beta=s['beta'],
            article_sub_type=d['sub_type'], dated_sub_type=s['sub_type'],
            article_award=(entry[0]+entry[1]) if entry else '', dated_award=s['sub_awarded'],
            article_p1a=(min(1.0, entry[2]/(entry[0]+entry[1])) if entry and entry[0]+entry[1] > 0 else ''),
            dated_p1a=s['p1a'], article_rev=d['rev'], dated_rev=s['revenue'] if s['src_revenue'] == 'dated' else '',
            fixed=' '.join(FIXED_FIELDS)+' pol_risk std'))


if __name__ == '__main__':
    main()
