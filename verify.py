"""Verify the report's tables and optionally replay its portfolios from frozen inputs."""

import argparse
import base64
import csv
import json
from collections import defaultdict
from datetime import date
from hashlib import sha256
from html.parser import HTMLParser
from math import erfc, isclose, sqrt
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
EVIDENCE = ROOT / 'evidence' / 'capped'
REPLAY = ROOT / 'replay'
sys.path.insert(0, str(REPLAY / 'src'))
from bta.stats import active_tstat, summarise

SELECTED = {
    'CHIPS': 'improvement_q75', 'IRA': 'momentum_exit', 'MAT': 'momentum_q75',
    'EU': 'improvement_q50', 'US': 'R6',
}
BUDGETS = {'R6': 'Six-month sector tilt', 'fixed': 'Fixed thirds', 'R12': 'Twelve-month sector tilt',
           'Dvol': 'Volatility target', 'Dtrend': 'Broad-market trend', 'D75': '25% cash reserve'}
NAMES = {'CHIPS': 'CHIPS Act', 'IRA': 'IRA energy', 'MAT': 'US materials', 'EU': 'Europe',
         'EU-capacity': 'Europe · capacity sizing', 'US': 'Combined US'}


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as file:
        return list(csv.DictReader(file))


def evidence(file):
    return read_csv(EVIDENCE / f'{file}.csv')


def one(rows, **criteria):
    found, = [r for r in rows if all(r[k] == v for k, v in criteria.items())]
    return found


def fmt(number, places=1, signed=True):
    spec = f'+.{places}f' if signed else f'.{places}f'
    return format(float(number), spec).replace('-', '−')


def pct(number, places=1):
    return fmt(number, places) + '%'


def nominal(t):
    p = erfc(abs(float(t)) / sqrt(2))
    return '<0.001' if p < 0.001 else f'{p:.3f}'


def month(day):
    return date.fromisoformat(day).strftime('%b %Y')


class ReportTables(HTMLParser):
    def __init__(self, report):
        super().__init__()
        self.tables = {}
        self.rows = self.row = self.cell = self.download = None
        self.feed(report)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'table':
            self.rows = []
        elif tag == 'caption' and self.rows is not None:
            self.tables[a['id'].removeprefix('cap-')] = self.rows
        elif tag == 'tr' and self.rows is not None:
            self.row = []
        elif tag in ('th', 'td') and self.row is not None:
            self.cell = []
        elif tag == 'a' and a.get('download') == 'policy-monthly-levels.csv':
            self.download = base64.b64decode(a['href'].split(',', 1)[1], validate=True)

    def handle_data(self, value):
        if self.cell is not None:
            self.cell.append(value)

    def handle_endtag(self, tag):
        if tag in ('th', 'td') and self.cell is not None:
            self.row.append(' '.join(''.join(self.cell).split()))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == 'table':
            self.rows = None


class PathSeries:
    fields = ('nav', 'basket', 'sector', 'broad')

    def __init__(self, rows):
        self.dates = [r['date'] for r in rows]
        self.data = {k: [float(r[k]) if r[k] else None for r in rows] for k in self.fields}
        self.months = len(rows) - 1
        self.t = active_tstat(self.data['nav'], self.data['basket'])['t_nw']
        self.risk = summarise(self.dates, self.data['nav'])

    def return_pct(self, field='nav'):
        return self.data[field][-1] - 100

    def row(self, label):
        return comparison(label, self.months, self.return_pct(), self.return_pct('basket'), self.t)


def comparison(label, months, net, basket, t):
    return [label, str(months), pct(net), pct(basket), fmt(t, 2, False), nominal(t)]


def report_checks():
    report = (ROOT / 'docs' / 'index.html').read_text(encoding='utf-8')
    parsed = ReportTables(report)
    assert parsed.download == (EVIDENCE / 'selected_paths.csv').read_bytes(), 'Embedded monthly CSV'
    evidence_targets = {
        'https://github.com/beta-blockers/beta-correcting-etfs-backtests-analysis/tree/main/evidence/capped',
        'https://github.com/beta-blockers/beta-correcting-etfs-backtests-analysis/tree/main/evidence/audit',
    }
    assert all(f'href="{url}"' in report for url in evidence_targets)
    assert 'https://github.com/nxyziggy/backtest-analysis' not in report

    def check(table, expected):
        got = parsed.tables.pop(table)[1:]
        assert got == expected, (table, got, expected)

    grouped = defaultdict(list)
    for row in evidence('selected_paths'):
        grouped[row['policy'], row['rule'], row['window']].append(row)
    paths = {k: PathSeries(rows) for k, rows in grouped.items()}
    selected = {p: paths[p, r, 'full'] for p, r in SELECTED.items()}
    sized = paths['EU', 'improvement_q50_capacity', 'full']
    monthly = {**selected, 'EU-capacity': sized}
    variants = evidence('variants')
    subsets = evidence('selected_checks')
    extra = evidence('additional_checks')

    def variant(policy, score, entry, label):
        row = one(variants, policy=policy, score=score, entry=entry)
        ref = selected[policy]
        return comparison(label, ref.months, 100 * float(row['net']), ref.return_pct('basket'), row['t_basket'])

    def subset(policy, excluded, months, label):
        row = one(subsets, policy=policy, rule=SELECTED[policy], excluded=excluded)
        return comparison(label, months, 100 * float(row['net']), 100 * float(row['basket']), row['hac_t'])

    def additional(policy, case):
        row = one(extra, family=policy, case=case)
        return comparison(case, row['months'], row['rule_pct'], row['basket_pct'], row['t_hac'])

    labels = (
        'CHIPS Act · Improving accounts, Q75', 'IRA energy · Buy on eligibility, exit on momentum',
        'US materials · Price momentum, Q75', 'Europe · Improving accounts, Q50',
        'Combined US policies fund· Six-month sector tilt',
    )
    search = evidence('family_search')
    check('headline', [[label, month(path.dates[0]), str(path.months), pct(path.return_pct()),
                        pct(path.return_pct('basket')), pct(path.return_pct('sector')), fmt(path.t, 2, False),
                        one(search, family=policy)['p_search']]
                       for label, (policy, path) in zip(labels, selected.items(), strict=True)])
    check('runner', [[NAMES[r['family']], r['months'], r['runner'], pct(selected[r['family']].return_pct(), 2),
                      pct(r['runner_pct'], 2), r['t_vs_runner'], nominal(r['t_vs_runner'])]
                     for r in evidence('runner_up')])
    # Match holdings by issuer because the table orders names by the prose example.
    display_names = {'Lam Research': 'LRCX', 'Micron': 'MU', 'TSMC': 'TSM', 'Texas Instruments': 'TXN'}
    holdings = [r for r in evidence('selected_holdings') if r['scope'] == 'standalone' and r['policy'] == 'CHIPS']
    expected_reviews = ('2024-12-31', '2025-03-31', '2026-09-30')
    for review, (label, weights, cash) in zip(expected_reviews, parsed.tables.pop('chip-holdings')[1:], strict=True):
        assert label == month(review), label
        book = {r['ticker']: float(r['weight']) for r in holdings if r['date'] == review}
        rest = book.pop('CASH')
        assert cash == (f'{100 * rest:.1f}%' if rest > 1e-8 else '–')
        displayed = {display_names[name]: weight for name, weight in (item.rsplit(' ', 1) for item in weights.split(', '))}
        assert displayed == {t: f'{100 * w:.1f}%' for t, w in book.items()}

    check('chips', [selected['CHIPS'].row('Improving accounts, Q75'),
                    variant('CHIPS', 'improvement', 'q50', 'Same score, Q50'),
                    subset('CHIPS', 'MU', 22, 'Remove Micron'), additional('CHIPS', 'Remove Lam Research')])
    check('energy', [selected['IRA'].row('Eight candidates'), additional('IRA', 'Remove Enphase'),
                     subset('IRA', 'BE', 28, 'Remove Bloom Energy')])
    materials = [
        selected['MAT'].row('January reporting date / momentum Q75'),
        variant('MAT', 'operating_award_momentum', 'q75', 'January reporting date / three-part Q75'),
        additional('MAT', 'September release / momentum Q75'),
        additional('MAT', 'September release / three-part Q75'),
        subset('MAT', '', 25, 'January date / momentum, September 2024 restart'),
    ]
    check('materials', materials)
    check('cabot-dates', [
        ['From January 22, 2025, the day after it was reported to the Treasury (used throughout)',
         materials[0][2], materials[0][4], materials[1][2], materials[1][4], 'momentum'],
        ['From September 17, 2026, the date of Cabot’s release',
         materials[2][2], materials[2][4], materials[3][2], materials[3][4], 'three-part'],
    ])
    check('europe', [selected['EU'].row('Improving accounts, Q50'),
                     variant('EU', 'improvement', 'q75', 'Same score, Q75'), sized.row('Q50 with capacity sizing')])
    sizing = [r for r in evidence('overlay_tests') if r['policy'] == 'EU']
    order = ('operating', 'capacity', 'execution', 'plan', 'output', 'milestone', 'network')
    check('europe-sizing', [[k, r['active_month_ends'], fmt(r['change_pp']), fmt(r['paired_t'], 2, False) if r['paired_t'] else '–']
                            for k in order for r in [one(sizing, overlay=k)]])
    budgets = []
    for rule, label in BUDGETS.items():
        a = paths['US', rule, 'full']
        b = paths['US', rule, 'last9']
        budgets.append([label, pct(a.return_pct(), 2), pct(a.return_pct('basket'), 2), fmt(a.t, 2, False),
                        nominal(a.t), pct(100 * a.risk['max_drawdown_monthly']), pct(b.return_pct(), 2),
                        pct(b.return_pct('basket'), 2)])
    check('budgets', budgets)

    for key, path in monthly.items():
        rows = []
        for i, day in enumerate(path.dates):
            mark = [path.data[k][i] for k in path.fields]
            changes = ['—', '—']
            if i:
                rule, basket = (100 * (path.data[k][i] / path.data[k][i - 1] - 1) for k in ('nav', 'basket'))
                changes = [pct(rule, 2), fmt(rule - basket, 2)]
            rows.append([month(day), *['—' if v is None else f'{v:.2f}' for v in mark], *changes])
        check(f'monthly-{key}', rows)

    risk = []
    for key in ('CHIPS', 'IRA', 'MAT', 'EU', 'EU-capacity', 'US'):
        path = monthly[key]
        nav = path.data['nav']
        peak = max(nav)
        risk.append([NAMES[key], str(path.months), month(path.dates[nav.index(peak)]), f'{peak:.2f}', f'{nav[-1]:.2f}',
                     pct(100 * (nav[-1] / peak - 1)), pct(100 * path.risk['max_drawdown_monthly']),
                     f'{100 * path.risk["monthly_vol_annualized"]:.1f}%'])
    check('risk', risk)
    assert not parsed.tables, parsed.tables.keys()
    print('Verified 17 HTML tables and the embedded monthly CSV.')


def compare_rows(observed, recorded, keys, numeric_fields=()):
    def index(rows):
        return {tuple(str(r[k]) for k in keys): r for r in rows}
    actual = index(observed)
    expected = index(recorded)
    assert len(actual) == len(observed) == len(expected) == len(recorded)
    assert actual.keys() == expected.keys()
    for key, row in actual.items():
        assert row.keys() == expected[key].keys(), key
        for field, v in row.items():
            other = expected[key][field]
            if isinstance(v, float) or field in numeric_fields:
                assert isclose(float(v), float(other), rel_tol=5e-9, abs_tol=5e-9), (key, field, v, other)
            else:
                assert ('' if v is None else str(v)) == other, (key, field, v, other)


def replay_checks():
    sys.path.insert(0, str(REPLAY / 'studies' / 'industrial-policy-strategies' / 'comprehensive'))
    from matched_rosters import comparisons
    from return_choices import replay
    from vintage_checks import compare_vintages

    results = defaultdict(list)
    replay(results)
    for name, key in (
        ('selected_paths', ('policy', 'rule', 'window', 'date')),
        ('selected_holdings', ('scope', 'policy', 'rule', 'date', 'ticker')),
        ('selected_checks', ('policy', 'rule', 'start', 'excluded')),
    ):
        compare_rows(results[name], evidence(name), key)
    compare_rows(comparisons(), evidence('matched_rosters'), ('comparison',))
    with TemporaryDirectory() as scratch:
        dates = Path(scratch) / 'dates.csv'
        compare_vintages(dates)
        compare_rows(read_csv(dates), evidence('date_sensitivity'), ('vintage', 'portfolio'),
                     ('net', 'basket', 'paired_t', 'drawdown'))
    print('Replayed 385 monthly marks, 1,512 holdings, five selected checks, 12 matched comparisons and three ledger vintages.')


def check_replication_snapshot():
    from bta.paths import SNAPSHOT, VENDOR

    if VENDOR.resolve() == SNAPSHOT:
        manifest = (SNAPSHOT / 'SHA256SUMS').read_text(encoding='utf-8').splitlines()
        for line in manifest:
            expected, path = line.split('  ', 1)
            assert sha256((SNAPSHOT / path).read_bytes()).hexdigest() == expected, path


def check_published_regional(reference, accounts, statistics, reviews, periods):
    """Verify the rounded levels, returns and examples against the published article."""
    from bta.regional import display_date

    marks = 0
    stats = {(r['region'], r['window'], r['portfolio']): r for r in statistics}
    for window, chart in reference['europe_chart'].items():
        for portfolio, levels in chart['s'].items():
            account = 'equal' if portfolio == 'bench' else portfolio
            field = 'BenchmarkNAV' if portfolio == 'bench' else 'NAV'
            rows = accounts['EU', window, account]['monthly']
            assert chart['start'] == rows[0]['date'], (window, portfolio)
            assert chart['d'] == [display_date(r['date']) for r in rows], (window, portfolio)
            assert levels == [round(r[field], 2) for r in rows], (window, portfolio)
            marks += len(levels)

            record = stats['EU', window, portfolio]
            t = record['t_nw']
            observed = dict(cumulative_pct=f'{record["total_return"] * 100:.2f}',
                            annualized_pct=f'{record["CAGR"] * 100:.2f}',
                            t_nw=f'{t:.2f}' if t != '' else '', p_nominal=nominal(t) if t != '' else '')
            assert observed == reference['europe_table'][window][portfolio], (window, portfolio, observed)

    by_review = {(r['ticker'], r['date']): r for r in reviews}
    for expected in reference['stock_reviews']:
        row = by_review[expected['ticker'], expected['date']]
        for field, value in expected.items():
            observed = f'{row[field]:.3f}' if field in ('score', 'q25', 'q50') else row[field]
            assert observed == value, (row['ticker'], row['date'], field, observed, value)
    spans = defaultdict(list)
    for row in periods:
        spans[row['ticker']].append([row['entry_review'], row['end_date']])
    assert dict(spans) == reference['holding_periods'], spans
    return marks


def regional_checks(output=None):
    from bta.regional import export_ledgers, monthly_ledger, return_metrics, run_accounts, stock_examples

    directory = ROOT / 'evidence' / 'regional'
    accounts, gate, audit = run_accounts()
    reviews, periods = stock_examples(accounts)
    statistics = return_metrics(accounts)
    tables = dict(monthly=monthly_ledger(accounts), statistics=statistics, stock_reviews=reviews,
                  holding_periods=periods, audit=audit)
    for name, key in (
        ('monthly', ('region', 'window', 'portfolio', 'date')),
        ('statistics', ('region', 'window', 'portfolio')),
        ('stock_reviews', ('region', 'ticker', 'date')),
        ('holding_periods', ('region', 'ticker', 'entry_review')),
        ('audit', ('region', 'window', 'portfolio')),
    ):
        compare_rows(tables[name], read_csv(directory / f'{name}.csv'), key)

    reference = json.loads((directory / 'published_reference.json').read_text(encoding='utf-8'))
    marks = check_published_regional(reference, accounts, statistics, reviews, periods)
    print(f'Replayed {len(accounts)} regional accounts ({len(tables["monthly"]):,} monthly ledger rows).')
    print(f'Matched {marks:,} published European chart levels and both sets of Table 2 statistics, '
          f'and verified {len(periods)} stock holding periods and the cited reviews.')
    if output is not None:
        export_ledgers(output, accounts, gate, tables)
        print(f'Wrote the regional ledgers to {output}.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', action='store_true', help='also replay the capped and regional accounts')
    parser.add_argument('--regional', action='store_true', help='also replay the regional accounts and stock examples')
    parser.add_argument('--regional-output', type=Path, metavar='DIRECTORY',
                        help='replay the regional accounts and export the full ledgers')
    args = parser.parse_args()
    report_checks()
    if args.replay or args.regional or args.regional_output is not None:
        check_replication_snapshot()
    if args.replay:
        replay_checks()
    if args.replay or args.regional or args.regional_output is not None:
        regional_checks(args.regional_output)
