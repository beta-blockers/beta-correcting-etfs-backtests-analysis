#!/usr/bin/env python3
"""Step 3, extended: exits on moving inputs across all US policies.

    python3 scripts/run_moving_all_us.py [--output results/moving_all_us]

The article's protocol judged on its moving score alone (criteria.moving_score), on the
three universes of the all-US analysis (src/bta/allus.py):

  ALL  the article's CHIPS Act and IRA companies plus the USMaterialsPilot companies
  ART  the article's 16
  MAT  the pilot's 26

The moving score needs no article estimate, so it applies to the materials companies as it
does to the article's: return on capital against a dated cost of capital, capex execution
and consistency (the materials companies' from their SEC filings, data/materials/
investment.csv), the narrative proxy, the profit record, and award size and type from
the decisions in force. Exit in the bottom quartile; re-entry after two reviews above the
25th percentile or above the median. Weights: the groups' budgets of the all-US ETF mix
(by number of candidates) with equal weights inside each group, or equal weights across
all holdings. Entry, accounts, prices, costs and the end date (30 Oct 2026, the last
complete month of the materials series) are those of the all-US analysis.
"""
import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bta import allus as A                           # noqa: E402
from bta import replication as R                     # noqa: E402
from bta.criteria import Criteria, MovingCriteria    # noqa: E402
from bta.dated_inputs import DatedInputs             # noqa: E402
from bta.engine import Rules, run_protocol           # noqa: E402
from bta.events import active, basket_of, gate_rows, load_baskets, universe_spec  # noqa: E402
from bta.paths import RESULTS, VENDOR_COMMIT         # noqa: E402
from bta.stats import active_tstat, years_between    # noqa: E402

from run_dated_inputs import spearman                # noqa: E402

UNIVERSES = A.UNIVERSES
GATES = ('binding', 'announced')
REGION = 'US'
RULES = {'moving': dict(filter_score='moving'), 'moving_p1': dict(filter_score='p1_moving')}
REENTRY = {'q25': 25, 'median': 50}
SCHEMES = {'basket': 'equal_basket', 'equal': 'equal_pool'}
RANKED = ('baseline_q50', 'baseline_q75', 'trend_q50', 'trend_q75', 'momentum_q50', 'momentum_q75')
SENSITIVITY = {   # name -> (rule changes, criteria changes, gate-row changes, cost multiple)
    'main': ({}, {}, {}, 1),
    'market_beta': ({}, dict(market_beta=True), {}, 1),
    'cap_35': (dict(max_position=0.35), {}, {}, 1),
    'screened_entry': (dict(entry='screened'), {}, {}, 1),
    'quarterly_rebalance': (dict(rebalance='quarterly'), {}, {}, 1),
    'cost_x2': ({}, {}, {}, 2),
    'decision_next_month': ({}, {}, dict(lag='next_month'), 1),
    'from_first_admission': (dict(min_start=1), {}, {}, 1),
}
IC_SCORES = ('moving', 'p1_moving', 'p2_moving', 'p1b', 'p1c', 'p1d', 'p1e_moving')


def t_nw(a, b):
    v = active_tstat(a, b)['t_nw']
    return v if isinstance(v, float) else 0.0


def etf_mix(inp, spec, dates):
    legs = {b['etf']: A.etf_levels(inp, b['etf'], dates) for b in spec['baskets'].values()}
    weights = {b['etf']: b['budget'] for b in spec['baskets'].values()}
    return R.mix_path(legs, [weights]*(len(dates)-1))


class Setup:
    """Inputs, criteria and first review of one universe and gate."""

    def __init__(self, universe, gate, lag='same_month', drop=None, materials_events=None):
        us = load_baskets()['US']
        self.universe, self.gate = universe, gate
        self.spec = A.specs()[universe]
        self.rows = A.gate_rows(universe, gate, lag, materials_events)
        self.inp = A.make_inputs(self.spec, self.rows, drop=drop)
        with R.benchmark_of(self.spec):
            self.start, _ = R.first_start(self.inp, REGION, self.spec['window_start'])
        self.dated = DatedInputs(self.inp, REGION)
        self.inception, self.tax = us['inception'], us['tax_rate']

    def criteria(self, **kw):
        return MovingCriteria(self.dated, self.inception, self.tax, **kw)

    def run(self, rules, start=None, cost_multiple=1, criteria=None):
        crit = self.criteria() if criteria is None else criteria
        with R.benchmark_of(self.spec):
            return run_protocol(self.inp, REGION, self.spec, None if rules.hold_all else crit, rules,
                                start or self.start, R.COST[REGION]*cost_multiple, mark=False)


def summary_row(S, run, scheme, ranked):
    """One run with its controls: hold all at the same weights, hold all equal, the ETF mix
    and the published ranked rules over the same months."""
    same = S.run(Rules(hold_all=True, scheme=SCHEMES[scheme], filter_score='moving'))
    equal = S.run(Rules(hold_all=True, scheme='equal_pool'))
    dates, nav = run['dates'], run['nav']
    mix = etf_mix(S.inp, S.spec, dates)
    s = run['summary']
    row = dict(start=s['start'], end=s['end'], years=s['years'], total_return=s['total_return'], CAGR=s['CAGR'],
               monthly_vol_annualized=s['monthly_vol_annualized'], max_drawdown_monthly=s['max_drawdown_monthly'],
               min_holdings=s['min_holdings'], max_holdings=s['max_holdings'], final_holdings=s['final_holdings'],
               exits=s['exits'], reentries=s['reentries'], max_weight=s['max_weight'],
               total_cost_NAV_units=s['total_cost_NAV_units'],
               hold_all_same_weights_return=same['summary']['total_return'],
               hold_all_equal_return=equal['summary']['total_return'], etf_mix_return=mix[-1]/100-1,
               t_vs_hold_all_same_weights=t_nw(nav, same['nav']), t_vs_hold_all_equal=t_nw(nav, equal['nav']),
               t_vs_etf_mix=t_nw(nav, mix))
    for k, path in ranked.items():
        assert len(path) == len(nav), k
        row[k+'_return'] = path[-1]/100-1
        row['t_vs_'+k] = t_nw(nav, path)
    return row, same, equal, mix


def stored_ranked(universe, gate):
    """Monthly levels of the published ranked rules and holding everything (results/all_us)."""
    out = {}
    with (RESULTS/'all_us'/'levels.csv').open(encoding='utf-8') as f:
        for r in csv.DictReader(f):
            if (r['universe'], r['gate']) == (universe, gate):
                out.setdefault(r['row'], []).append((r['date'], float(r['NAV']), float(r['etf_mix'])))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', default=str(RESULTS/'moving_all_us'))
    args = ap.parse_args()
    out = Path(args.output); out.mkdir(parents=True, exist_ok=True)
    acc = dict(summary=[], sensitivity=[], leave_one_out=[], launches=[], levels=[], holdings=[], scores=[],
               events=[], coverage=[], information=[])
    checks = []
    for universe in UNIVERSES:
        for gate in GATES:
            run_case(universe, gate, acc, checks)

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
        print(f"{r['universe']:4s} {r['gate']:9s} {r['rule']:9s} {r['scheme']:6s} {r['reentry']:6s} {r['start']} "
              f"{100*r['total_return']:7.1f}%  hold-all {100*r['hold_all_same_weights_return']:6.1f}%  "
              f"equal {100*r['hold_all_equal_return']:6.1f}%  ETF {100*r['etf_mix_return']:6.1f}%  "
              f"baseline {100*r['baseline_q50_return']:6.1f}%  exits {r['exits']}")


def run_case(universe, gate, acc, checks):
    S = Setup(universe, gate)
    tag = dict(universe=universe, gate=gate)
    stored = stored_ranked(universe, gate)
    dates_stored = [d for d, _, _ in stored['equal']]
    ranked = {k: [v for _, v, _ in stored[k]] for k in RANKED}
    first = {}
    for rule, rule_kw in RULES.items():
        for scheme in SCHEMES:
            for name, pct in REENTRY.items():
                rules = Rules(reentry_pct=pct, scheme=SCHEMES[scheme], **rule_kw)
                run = S.run(rules)
                assert run['dates'] == dates_stored, (universe, gate)
                row, same, equal, mix = summary_row(S, run, scheme, ranked)
                key = dict(**tag, rule=rule, scheme=scheme, reentry=name)
                acc['summary'].append(dict(**key, **row))
                for i, d in enumerate(run['dates']):
                    acc['levels'].append(dict(**key, date=d, NAV=run['nav'][i], hold_all_same_weights=same['nav'][i],
                                              hold_all_equal=equal['nav'][i], etf_mix=mix[i]))
                for h in run['holdings']:                # every holding has a usable decision
                    assert h['ticker'] == 'CASH' or active(S.rows, h['ticker'], h['date']), h
                if name == 'q25':
                    acc['holdings'] += [dict(**key, **h) for h in run['holdings']]
                    by = {(s['date'], s['ticker']): s for s in run['scores']}
                    end = run['dates'][-1]
                    for e in run['events']:
                        s = by.get((e['date'], e['ticker']), {})
                        mult = (S.inp.price(e['ticker'], end, REGION)/S.inp.price(e['ticker'], e['date'], REGION)
                                if e['ticker'] else '')
                        acc['events'].append(dict(**key, **e, **{k: s.get(k, '') for k in (
                            'moving', 'p1_moving', 'p2_moving', 'p1b', 'p1c', 'p1d', 'p1e_moving')},
                            group=basket_of(S.spec).get(e['ticker'], ''), price_multiple_to_end=mult,
                            etf_multiple_to_end=mix[-1]/mix[run['dates'].index(e['date'])] if e['ticker'] else ''))
                if (rule, scheme, name) == ('moving', 'basket', 'q25'):
                    first['run'] = run
                    acc['scores'] += [dict(**tag, group=basket_of(S.spec)[s['ticker']], **s) for s in run['scores']]
                    coverage(acc, tag, S, run['scores'])
                    information(acc, tag, S, run['scores'])
    # controls reproduce the stored all-US runs
    eq = S.run(Rules(hold_all=True, scheme='equal_pool'))
    assert all(abs(a-b) < 1e-9 for a, b in zip(eq['nav'], [v for _, v, _ in stored['equal']])), (universe, gate)
    mix = etf_mix(S.inp, S.spec, dates_stored)
    assert all(abs(a-b) < 1e-9 for a, b in zip(mix, [m for _, _, m in stored['equal']])), (universe, gate)
    checks.append(dict(**tag, start=S.start, status='PASS', check='holding every covered company equally and the ETF '
                       'mix reproduce the all-US runs month for month; every holding has a usable decision'))
    if universe == 'ART':
        same_as_step3(S, gate, checks)
    for name, (r_kw, c_kw, g_kw, cost_multiple) in SENSITIVITY.items():
        for scheme in SCHEMES:
            alt = Setup(universe, gate, **g_kw) if g_kw else S
            rules = Rules(filter_score='moving', scheme=SCHEMES[scheme], **r_kw)
            crit = alt.criteria(**c_kw)
            start = None
            if rules.min_start != 4:
                with R.benchmark_of(alt.spec):
                    start, _ = R.first_start(alt.inp, REGION, alt.spec['window_start'], rules.min_start)
            run = alt.run(rules, start, cost_multiple, criteria=crit)
            same = alt.run(Rules(hold_all=True, scheme=SCHEMES[scheme], filter_score='moving', min_start=rules.min_start),
                           start or alt.start, cost_multiple, criteria=crit)
            s = run['summary']
            acc['sensitivity'].append(dict(**tag, variant=name, scheme=scheme, start=s['start'],
                                           total_return=s['total_return'], exits=s['exits'], reentries=s['reentries'],
                                           hold_all_same_weights_return=same['summary']['total_return'],
                                           t_vs_hold_all_same_weights=t_nw(run['nav'], same['nav'])))
    for drop in sorted(basket_of(S.spec)):
        if not any(s['ticker'] == drop for s in first['run']['scores']):
            continue
        sub = Setup(universe, gate, drop=drop)
        if sub.start is None:
            continue
        for scheme in SCHEMES:
            run = sub.run(Rules(filter_score='moving', scheme=SCHEMES[scheme]))
            same = sub.run(Rules(hold_all=True, scheme=SCHEMES[scheme], filter_score='moving'))
            acc['leave_one_out'].append(dict(**tag, dropped=drop, scheme=scheme, start=run['summary']['start'],
                                             total_return=run['summary']['total_return'],
                                             hold_all_same_weights_return=same['summary']['total_return']))
    launches(acc, tag, S, stored, checks)


def same_as_step3(S, gate, checks):
    """The article's 16 through this path equal step 3's US universe, month for month."""
    baskets = load_baskets()
    spec = universe_spec(baskets, 'US')
    with R.benchmark_of(spec):
        inp = R.universe_inputs(spec, gate_rows('US', gate, baskets=baskets))
        crit = Criteria('US', spec, inp.universe, roic='data', narrative='data', cluster=0.05,
                        dated=DatedInputs(inp, 'US'))
        start, _ = R.first_start(inp, 'US', spec['window_start'])
        ref = run_protocol(inp, 'US', spec, crit, Rules(filter_score='moving', scheme='equal_basket'), start)
    mine = S.run(Rules(filter_score='moving', scheme='equal_basket'))
    n = len(mine['nav'])
    assert ref['dates'][:n] == mine['dates'] and all(abs(a-b) < 1e-9 for a, b in zip(ref['nav'][:n], mine['nav']))
    assert [(e['date'], e['ticker'], e['event']) for e in ref['events'] if e['date'] <= mine['dates'][-1]] == \
        [(e['date'], e['ticker'], e['event']) for e in mine['events']]
    checks.append(dict(universe='ART', gate=gate, status='PASS', check='the moving rule on the article\'s 16 equals '
                       'step 3 (scores from Criteria with dated inputs, equal weights in basket) month for month'))


def launches(acc, tag, S, stored, checks):
    """The moving rule launched afresh at each quarterly review, next to holding everything
    and the ETF mix over the same months."""
    dates = [d for d, _, _ in stored['equal']]
    for launch in [d for d in dates[:-1] if R.is_quarter_end(d)]:
        i0 = dates.index(launch)
        row = dict(**tag, start=launch, years=years_between(launch, dates[-1]))
        for scheme in SCHEMES:
            run = S.run(Rules(filter_score='moving', scheme=SCHEMES[scheme]), launch)
            same = S.run(Rules(hold_all=True, scheme=SCHEMES[scheme], filter_score='moving'), launch)
            row[f'moving_{scheme}_return'] = run['nav'][-1]/100-1
            row[f'hold_all_{scheme}_return'] = same['nav'][-1]/100-1
        mix = [m for _, _, m in stored['equal']]
        row['etf_return'] = mix[-1]/mix[i0]-1
        acc['launches'].append(row)
    checks.append(dict(**tag, status='PASS', check=f"{sum(1 for r in acc['launches'] if r['universe'] == tag['universe'] and r['gate'] == tag['gate'])} launch dates"))


def coverage(acc, tag, S, scores):
    """Share of company-reviews with a dated value, for the materials and the article's companies."""
    pilot = {t for b in A.specs()['MAT']['baskets'].values() for t in b['tickers']}
    for who, keep in (('materials', lambda t: t in pilot and t != 'GEV'), ('article', lambda t: t not in pilot or t == 'GEV')):
        rows = [s for s in scores if keep(s['ticker'])]
        if not rows:
            continue
        for name, col, value in (('capex execution', 'src_capex', 'dated'), ('capex consistency', 'src_consist', 'dated'),
                                 ('profit record', 'src_track', 'dated'), ('narrative proxy', 'src_narrative', 'data proxy'),
                                 ('estimated beta', 'src_wacc', 'dated; beta estimated')):
            acc['coverage'].append(dict(**tag, companies=who, input=name, company_reviews=len(rows),
                                        share=sum(s[col] == value for s in rows)/len(rows)))


def information(acc, tag, S, scores):
    """Rank correlation between each score at a review and the price change to the next review."""
    dates = sorted({s['date'] for s in scores})
    out = {k: [] for k in IC_SCORES}
    for a, b in zip(dates, dates[1:]):
        rows = [s for s in scores if s['date'] == a and b in S.inp.prices[s['ticker']]]
        if len(rows) < 4:
            continue
        moves = [S.inp.price(s['ticker'], b, REGION)/S.inp.price(s['ticker'], a, REGION)-1 for s in rows]
        for k in IC_SCORES:
            v = spearman([float(s[k]) for s in rows], moves)
            if v is not None:
                out[k].append(v)
    for k, v in out.items():
        if len(v) > 2:
            acc['information'].append(dict(**tag, score=k, reviews=len(v), mean_rank_correlation=statistics.mean(v),
                                           t=statistics.mean(v)/(statistics.stdev(v)/len(v)**0.5)))


if __name__ == '__main__':
    main()
