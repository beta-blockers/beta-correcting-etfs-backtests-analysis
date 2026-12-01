"""Step 4: the pillars added to the moving score (docs/METHOD.md, "Added pillars (step 4)").

Every run is the moving rule of an earlier study with only the score changed: exit at or below
the first quartile of the chosen score, re-entry after two quarters above it, the same weights.

    article   the article's universes, binding gate, through Criteria with dated inputs (step 3)
    all_us    all US policies, the article's 16 and the pilot's 26; binding and announced gates;
              group budgets and equal weights, through MovingCriteria (all-US moving study)

Scores: the moving score (reference), each added pillar alone, the moving score with each added
pillar, the moving score with all of them, and the added pillars together (src/bta/pillars.py);
then the same four for governance and lobbying (alone_gov, moving_gov, moving_all6, added_all6),
which leave the five-pillar scores unchanged.

Writes results/added_pillars/: summary.csv (one row per run with its controls), levels.csv
(monthly values), events.csv (every entry, exit and re-entry of every run, with the score and the
threshold it was judged on), scores.csv (every company at every review, binding gate), information.csv (rank
correlation of each pillar and score with the next quarter's price change), coverage.csv (share of
company-reviews where a pillar had no observation), leave_one_out.csv (every score with one company
removed, binding gate) and validation.json.
"""
import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bta import pillars as P                         # noqa: E402
from bta import replication as R                     # noqa: E402
from bta.criteria import Criteria                    # noqa: E402
from bta.dated_inputs import DatedInputs             # noqa: E402
from bta.engine import GOV_SCORES, PILLAR_SCORES, Rules, run_protocol  # noqa: E402
from bta.events import UNIVERSES, basket_of, gate_rows, load_baskets, load_events, universe_spec  # noqa: E402
from bta.paths import RESULTS, VENDOR_COMMIT         # noqa: E402
from bta.pillar_data import PillarCriteria, PillarData  # noqa: E402

from run_dated_inputs import MODES, spearman         # noqa: E402
from run_moving_all_us import SCHEMES, Setup, t_nw   # noqa: E402

SCORES = ('moving',)+PILLAR_SCORES+GOV_SCORES
ARTICLE = ('US', 'CHIPS', 'IRA', 'EU')
ALL_US = ('ALL', 'ART', 'MAT')
GATES = ('binding', 'announced')
IC = tuple(f'x_{k}' for k in P.ADDED)+('x_gov', 'moving')+PILLAR_SCORES+GOV_SCORES


def row_of(run, ref, hold):
    s = run['summary']
    return dict(start=s['start'], end=s['end'], years=s['years'], total_return=s['total_return'], CAGR=s['CAGR'],
                monthly_vol_annualized=s['monthly_vol_annualized'], max_drawdown_monthly=s['max_drawdown_monthly'],
                min_holdings=s['min_holdings'], max_holdings=s['max_holdings'], final_holdings=s['final_holdings'],
                exits=s['exits'], reentries=s['reentries'], max_weight=s['max_weight'],
                moving_return=ref['summary']['total_return'],
                excess_vs_moving_pp=100*(s['total_return']-ref['summary']['total_return']),
                t_vs_moving=t_nw(run['nav'], ref['nav']) if run is not ref else 0.0,
                hold_all_return=hold['summary']['total_return'],
                excess_vs_hold_all_pp=100*(s['total_return']-hold['summary']['total_return']),
                t_vs_hold_all=t_nw(run['nav'], hold['nav']))


def record(acc, key, runs, hold):
    ref = runs['moving']
    for score, run in runs.items():
        k = dict(**key, score=score)
        acc['summary'].append(dict(**k, **row_of(run, ref, hold)))
        for i, d in enumerate(run['dates']):
            acc['levels'].append(dict(**k, date=d, NAV=run['nav'][i], hold_all=hold['nav'][i]))
        for ev in run['events']:
            acc['events'].append(dict(**k, date=ev['date'], ticker=ev['ticker'], event=ev['event'], value=ev['score'],
                                      threshold=ev['threshold'], streak=ev['streak']))


def information(acc, key, inp, region, scores):
    """Rank correlation between each pillar or score at a review and the price change to the next."""
    dates = sorted({s['date'] for s in scores})
    out = {k: [] for k in IC}
    for a, b in zip(dates, dates[1:]):
        rows = [s for s in scores if s['date'] == a]
        moves = [inp.price(s['ticker'], b, region)/inp.price(s['ticker'], a, region)-1
                 if b in inp.prices[s['ticker']] else None for s in rows]
        keep = [(s, m) for s, m in zip(rows, moves) if m is not None]
        if len(keep) < 4:
            continue
        for k in IC:
            v = spearman([float(s[k]) for s, _ in keep], [m for _, m in keep])
            if v is not None:
                out[k].append(v)
    for k, v in out.items():
        if len(v) > 2:
            sd = statistics.stdev(v)
            acc['information'].append(dict(**key, score=k, reviews=len(v), mean_rank_correlation=statistics.mean(v),
                                           t=statistics.mean(v)/(sd/len(v)**0.5) if sd else ''))


def coverage(acc, key, scores):
    """Share of company-reviews with an observation; financing and governance count as observed
    when any of their three parts is, and each part is shown too."""
    n = len(scores)
    parts = ('fin_runway', 'fin_solvency', 'fin_dilution')
    gov = tuple(f'gov_{k}' for k in P.GOV_PARTS)
    for k in P.ADDED+parts+('gov',)+gov:
        if k == 'fin':
            missing = sum(all(s[p] == '' for p in parts) for s in scores)
        elif k == 'gov':
            missing = sum(all(s[p] == '' for p in gov) for s in scores)
        elif k in parts+gov:
            missing = sum(s[k] == '' for s in scores)
        else:
            missing = sum(f'{k} neutral' in s['src_pillars'] for s in scores)
        name = 'governance and lobbying' if k == 'gov' else P.NAMES.get(
            k, k.replace('fin_', 'financing: ').replace('gov_', 'governance: '))
        acc['coverage'].append(dict(**key, pillar=k, name=name, company_reviews=n, neutral=missing,
                                    observed_share=1-missing/n if n else ''))


def loo_rows(acc, key, drop, runs):
    ref = runs['moving']['summary']['total_return']
    for score, run in runs.items():
        acc['leave_one_out'].append(dict(**key, dropped=drop, score=score, start=run['summary']['start'],
                                         total_return=run['summary']['total_return'], moving_return=ref,
                                         excess_vs_moving_pp=100*(run['summary']['total_return']-ref)))


def article_leave_one_out(acc, universe, spec, inp, start, kw, baskets, events):
    region = spec['region']
    for drop in sorted(basket_of(spec)):
        if not any(t == drop for d in R.calendar(inp, region, start) for t in R.covered(inp, region, d)[0]):
            continue
        sub = R.universe_inputs(spec, gate_rows(region, 'binding', events=events, baskets=baskets))
        sub.universe = {t: u for t, u in sub.universe.items() if t != drop}
        sub.feature_cache = {}
        first, _ = R.first_start(sub, region, spec['window_start'])
        if not first:
            continue
        dated = DatedInputs(sub, region)
        crit = PillarCriteria(Criteria(region, spec, sub.universe, dated=dated, **kw), PillarData(sub, region, dated))
        runs = {s: run_protocol(sub, region, spec, crit, Rules(filter_score=s), first, R.COST[region]) for s in SCORES}
        loo_rows(acc, dict(study='article', universe=universe, gate='binding', scheme='pillar 3'), drop, runs)


def all_us_leave_one_out(acc, universe, S, scored):
    for drop in sorted(basket_of(S.spec)):
        if drop not in scored:
            continue
        sub = Setup(universe, 'binding', drop=drop)
        crit = PillarCriteria(sub.criteria(), PillarData(sub.inp, 'US', sub.dated))
        runs = {s: sub.run(Rules(filter_score=s, scheme=SCHEMES['basket']), criteria=crit) for s in SCORES}
        loo_rows(acc, dict(study='all_us', universe=universe, gate='binding', scheme='basket'), drop, runs)


def article(acc, checks):
    baskets, events = load_baskets(), load_events()
    step3 = {(r['universe'], r['gate'], r['rule'], r['reentry']): r for r in csv.DictReader(
        (RESULTS/'dated_inputs'/'summary.csv').open(encoding='utf-8')) if r['mode'] == 'dated_inputs'}
    kw = {k: v for k, v in MODES['dated_inputs'].items() if k != 'dated'}
    for universe in ARTICLE:
        assert universe in UNIVERSES
        spec = universe_spec(baskets, universe)
        region = spec['region']
        with R.benchmark_of(spec):
            inp = R.universe_inputs(spec, gate_rows(region, 'binding', events=events, baskets=baskets))
            start, _ = R.first_start(inp, region, spec['window_start'])
            dated = DatedInputs(inp, region)
            crit = PillarCriteria(Criteria(region, spec, inp.universe, dated=dated, **kw), PillarData(inp, region, dated))
            cost = R.COST[region]
            runs = {s: run_protocol(inp, region, spec, crit, Rules(filter_score=s), start, cost) for s in SCORES}
            hold = run_protocol(inp, region, spec, crit, Rules(hold_all=True), start, cost)
        old = float(step3[(universe, 'binding', 'moving', 'q25')]['total_return'])
        assert abs(runs['moving']['summary']['total_return']-old) < 1e-9, (universe, old)
        checks.append(dict(study='article', universe=universe, check='moving score reproduces step 3', status='PASS'))
        key = dict(study='article', universe=universe, gate='binding', scheme='pillar 3')
        record(acc, key, runs, hold)
        scores = runs['moving']['scores']
        acc['scores'] += [dict(study='article', universe=universe, gate='binding', **s) for s in scores]
        information(acc, key, inp, region, scores)
        coverage(acc, key, scores)
        if universe in ('US', 'EU'):
            with R.benchmark_of(spec):
                article_leave_one_out(acc, universe, spec, inp, start, kw, baskets, events)
        print(universe, ' '.join(f"{s}={100*r['summary']['total_return']:.1f}" for s, r in runs.items()), flush=True)


def all_us(acc, checks):
    step = {(r['universe'], r['gate'], r['scheme'], r['rule'], r['reentry']): r for r in csv.DictReader(
        (RESULTS/'moving_all_us'/'summary.csv').open(encoding='utf-8'))}
    for universe in ALL_US:
        for gate in GATES:
            S = Setup(universe, gate)
            crit = PillarCriteria(S.criteria(), PillarData(S.inp, 'US', S.dated))
            for scheme, name in SCHEMES.items():
                runs = {s: S.run(Rules(filter_score=s, scheme=name), criteria=crit) for s in SCORES}
                hold = S.run(Rules(hold_all=True, scheme=name, filter_score='moving'))
                old = float(step[(universe, gate, scheme, 'moving', 'q25')]['total_return'])
                assert abs(runs['moving']['summary']['total_return']-old) < 1e-9, (universe, gate, scheme, old)
                checks.append(dict(study='all_us', universe=universe, gate=gate, scheme=scheme,
                                   check='moving score reproduces the all-US moving study', status='PASS'))
                key = dict(study='all_us', universe=universe, gate=gate, scheme=scheme)
                record(acc, key, runs, hold)
                if scheme == 'basket':
                    scores = runs['moving']['scores']
                    if gate == 'binding':
                        acc['scores'] += [dict(study='all_us', universe=universe, gate=gate, **s) for s in scores]
                    information(acc, dict(study='all_us', universe=universe, gate=gate), S.inp, 'US', scores)
                    coverage(acc, dict(study='all_us', universe=universe, gate=gate), scores)
                    if gate == 'binding':
                        all_us_leave_one_out(acc, universe, S, {x['ticker'] for x in scores})
                print(universe, gate, scheme, ' '.join(f"{s}={100*r['summary']['total_return']:.1f}"
                                                       for s, r in runs.items()), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', default=str(RESULTS/'added_pillars'))
    args = ap.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    acc = dict(summary=[], levels=[], scores=[], information=[], coverage=[], leave_one_out=[], events=[])
    checks = []
    article(acc, checks)
    all_us(acc, checks)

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
    (out/'validation.json').write_text(json.dumps(dict(
        status='PASS', replication_commit=VENDOR_COMMIT, python_version=sys.version.split()[0], checks=checks),
        indent=2)+'\n')


if __name__ == '__main__':
    main()
