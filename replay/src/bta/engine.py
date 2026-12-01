"""Monthly accounting engine for the article's protocol.

Calendar, prices, FX, information cut-off, cost model and end-of-sample marking are the
replication engine's (vendor/replication/backtest.py). Membership and weights follow the
article: event-driven entry, six-KPI and three-pillar scores, bottom-quartile exit,
two-quarter re-entry, basket budgets and pillar-3 weights.

tests/test_engine.py checks that the "hold every eligible company at equal weight"
control produced here equals the replication engine's own equal-weight run.
"""
from dataclasses import dataclass

from . import replication as R
from .criteria import quarter_label
from .events import basket_of
from .protocol import apply_quarter, percentile, target_weights
from .stats import summarise


PILLAR_SCORES = (tuple(f'{p}_{k}' for p in ('alone', 'moving') for k in ('fin', 'mom', 'dur', 'inn', 'hype'))
                 + ('moving_all', 'added_all'))          # step 4 (src/bta/pillars.combine)
GOV_SCORES = ('alone_gov', 'moving_gov', 'moving_all6', 'added_all6')   # step 4, governance (pillars.combine_gov)
SCORES = ('composite', 'p1', 'moving', 'p1_moving')+PILLAR_SCORES+GOV_SCORES   # scores an exit or re-entry can be judged on
# extra score columns written when the criteria use dated inputs (criteria.score_dated)
DATED_COLUMNS = ('moving', 'p1_moving', 'p2_moving', 'p1e_moving', 'sub_drawn', 'sub_type', 'wacc', 'beta',
                 'risk_free', 'premium', 'capex_latest', 'capex_prior', 'track', 'consist', 'revenue',
                 'src_wacc', 'src_track', 'src_consist', 'src_revenue')
PILLAR_COLUMNS = (('x_fin', 'x_mom', 'x_dur', 'x_inn', 'x_hype', 'fin_runway', 'fin_solvency', 'fin_dilution',
                   'dur_events', 'inn_ratio', 'hype_h', 'src_pillars')+PILLAR_SCORES)   # step 4
GOV_COLUMNS = (('x_gov', 'gov_lobbying', 'gov_insider', 'gov_turnover', 'gov_spend', 'gov_revenue', 'gov_reports')
               + GOV_SCORES)


@dataclass(frozen=True)
class Rules:
    exit_pct: float = 25
    reentry_pct: float = 25          # 25: the article's rule. 50: its stricter variant (median)
    reentry_streak: int = 2
    min_universe: int = 4            # below this a quartile is undefined and no rule action is taken
    scheme: str = 'p3'               # 'p3', 'equal_basket' or 'equal_pool' (see protocol.target_weights)
    overweight: float = 0.0          # added to holdings at or above the 75th percentile, then rescaled
    max_position: float = None       # optional cap per company; the excess stays in cash
    entry: str = 'direct'            # 'direct': a new candidate is bought at its first review.
    #                                  'screened': unless it is in the bottom quartile at that review
    #                                  'quantile': only when its score is above the entry_pct
    #                                  percentile of the filter score; until then, or while too few
    #                                  companies are scored to set the line, it waits on the watch
    #                                  list. Buying back after a sale needs the same line
    #                                  (reentry_pct == entry_pct), as in the replication's ranked rules
    entry_pct: float = None          # with entry='quantile': 50 (above the median) or 75 (top quarter)
    filter_score: str = 'composite'  # score used for exit and re-entry: 'composite', 'p1', or with
    #                                  dated criteria 'moving' (inputs that change over time only)
    #                                  or 'p1_moving' (its pillar-1 part)
    reentry_score: str = None        # None: re-entry judged on filter_score; else that score
    rebalance: str = 'monthly'       # 'monthly' (as the replication engine) or 'quarterly'
    hold_all: bool = False           # control: no exit rule; every eligible company is held
    min_start: int = 4               # companies needed at the first review


def final_mark(inp, region, values, cash, anchor, also=()):
    """Mark holdings from the last complete month-end to the as-of date, as the replication
    engine does: last common daily close of every instrument, with FX on that day."""
    as_of = inp.extension_config['as_of']
    needed = set(values) | set(also)
    if not values:
        return as_of, cash
    days = set.intersection(*(set(inp.extension_daily[t]) for t in needed))
    assert all(inp.daily_price(t, anchor, False) is not None for t in needed)
    last = None
    for date in sorted(d for d in days if anchor < d <= as_of):
        if region == 'EU' and any(date not in inp.fx[s] for s in inp.fx):
            continue
        last = date
    assert last == as_of, ('No common close on the as-of date', last)
    nav = cash+sum(v*inp.daily_price(t, last)/inp.daily_price(t, anchor)
                   * inp.conversion(t, last, region)/inp.conversion(t, anchor, region)
                   for t, v in values.items())
    return last, nav


def run_protocol(inp, region, spec, criteria=None, rules=Rules(), start=None, cost_bps=None, mark=True):
    """Run one configuration. `inp` must carry the gate rows (replication.make_inputs).

    mark=True marks the last month-end's holdings to the as-of date on daily closes, as the
    replication engine does. mark=False ends the run on the last complete month-end, for
    companies with monthly prices only (the materials series); the result then has no
    extra final point."""
    assert rules.scheme in ('p3', 'equal_basket', 'equal_pool')
    assert rules.entry in ('direct', 'screened', 'quantile') and rules.filter_score in SCORES
    assert rules.reentry_score is None or rules.reentry_score in SCORES
    assert (rules.entry == 'quantile') == (rules.entry_pct is not None)
    assert rules.entry != 'quantile' or (rules.reentry_pct == rules.entry_pct and rules.reentry_score is None)
    scored_entry = rules.entry == 'quantile' and not rules.hold_all
    assert rules.rebalance in ('monthly', 'quarterly')
    assert criteria is not None or (rules.hold_all and rules.scheme != 'p3' and not rules.overweight)
    rows = getattr(inp, 'gate_rows', None)
    cost_rate = (R.COST[region] if cost_bps is None else cost_bps)/10000
    if start is None:
        start, _ = R.first_start(inp, region, spec['window_start'], rules.min_start)
    assert start and R.is_quarter_end(start), start
    dates = R.calendar(inp, region, start)
    baskets = basket_of(spec)
    budgets = {name: b['budget'] for name, b in spec['baskets'].items()}

    values, cash = {}, 100.0
    held, exited, streaks, last_pass = set(), {}, {}, {}
    ever_held = set()                                           # labels a first purchase from the watch list ENTER
    p3, top, target = {}, set(), {}
    monthly, holdings, events, scores = [], [], [], []
    previous = None

    def log(date, ticker, event, **extra):
        events.append(dict(date=date, ticker=ticker, event=event, score=extra.get('score', ''),
                           threshold=extra.get('threshold', ''), streak=extra.get('streak', ''),
                           note=extra.get('note', '')))

    for date in dates:
        current, reasons = R.covered(inp, region, date)
        review = R.is_quarter_end(date)
        old_nav = sum(values.values())+cash
        if previous:
            for t in list(values):
                values[t] *= inp.price(t, date, region)/inp.price(t, previous, region)
                if t == 'EDF.PA' and date == '2023-06-30':      # documented cash consideration
                    cash += values.pop(t)
                    held.discard(t)
                    log(date, t, 'CASH_DELIST')
        pre = sum(values.values())+cash
        changed = previous is None
        for t in sorted(held-set(current)):                     # eligibility or coverage lost
            held.discard(t)
            changed = True
            log(date, t, 'EXIT_COVERAGE_OR_ELIGIBILITY', note=reasons.get(t, ''))

        if review:
            quarter = quarter_label(date)
            sc = ({t: criteria.score(t, date, current[t], rows) for t in sorted(current)}
                  if criteria is not None else {})
            ranked = {t: r[rules.filter_score] for t, r in sc.items()}
            again = {t: r[rules.reentry_score] for t, r in sc.items()} if rules.reentry_score else ranked
            newcomers = {t for t in current if t not in held and t not in exited}
            q25 = reentry = q75 = ''
            line = None                                         # entry line (entry='quantile')
            frozen = len(ranked) < rules.min_universe
            if not frozen:
                q25, q75 = (percentile(list(ranked.values()), p/100) for p in (rules.exit_pct, 75))
                reentry = percentile(list(again.values()), rules.reentry_pct/100)
            if not rules.hold_all:
                d = apply_quarter(quarter, ranked, held, exited, streaks, last_pass, rules.exit_pct,
                                  rules.reentry_pct, rules.reentry_streak, rules.min_universe,
                                  again if rules.reentry_score else None)
                if d.frozen:
                    log(date, '', 'RULES_FROZEN', note=f'{len(ranked)} companies scored')
                for t in d.exits:
                    held.discard(t)
                    exited[t] = quarter
                    log(date, t, 'EXIT_BOTTOM_QUARTILE', score=ranked[t], threshold=d.exit_threshold)
                for t in d.reentries:
                    del exited[t]
                    held.add(t)
                    first = scored_entry and t not in ever_held
                    log(date, t, 'ENTER' if first else 'REENTER', score=again[t], threshold=d.reentry_threshold,
                        streak=rules.reentry_streak, note='from the watch list' if first else '')
                for t, n in d.watches.items():
                    if n and t in exited and d.pass_quarters.get(t) == quarter:
                        log(date, t, 'RECOVERY_WATCH', score=again[t], threshold=d.reentry_threshold, streak=n)
                streaks = {t: n for t, n in d.watches.items() if t in exited}
                last_pass.update(d.pass_quarters)
                if rules.entry == 'screened' and not d.frozen:
                    for t in sorted(t for t in newcomers if ranked[t] <= d.exit_threshold):
                        newcomers.discard(t)
                        exited[t] = quarter
                        streaks[t] = 0
                        log(date, t, 'WATCH_ON_ENTRY', score=ranked[t], threshold=d.exit_threshold)
                if scored_entry:
                    line = None if d.frozen else percentile(list(ranked.values()), rules.entry_pct/100)
                    for t in sorted(t for t in newcomers if line is None or ranked[t] <= line):
                        newcomers.discard(t)
                        exited[t] = quarter
                        streaks[t] = 0
                        log(date, t, 'WATCH_ON_ENTRY', score=ranked[t], threshold='' if line is None else line)
            for t in sorted(newcomers):
                held.add(t)
                log(date, t, 'ENTER', score=ranked.get(t, ''), **({'threshold': line} if scored_entry else {}))
            ever_held |= held
            p3 = {t: r['p3'] for t, r in sc.items()}
            top = {t for t in ranked if not frozen and ranked[t] >= q75}
            changed = True
            for t, r in sc.items():
                scores.append(dict(date=date, quarter=quarter, ticker=t, basket=baskets[t],
                                   **{k: r[k] for k in ('p1a', 'p1b', 'p1c', 'p1d', 'p1e', 'p1f', 'p1', 'p2',
                                                         'p3a', 'p3b', 'p3', 'composite', 'w_p1', 'w_p2', 'w_p3',
                                                         'roic', 'sub_awarded', 'cluster_boost', 'src_subsidy',
                                                         'src_capex', 'src_narrative')},
                                   **({k: r[k] for k in DATED_COLUMNS} if 'moving' in r else {}),
                                   **({k: r[k] for k in PILLAR_COLUMNS} if 'moving_all' in r else {}),
                                   **({k: r[k] for k in GOV_COLUMNS} if 'moving_all6' in r else {}),
                                   exit_threshold=q25, reentry_threshold=reentry, q75=q75,
                                   held_after_review=t in held, on_watch_list=t in exited))

        if changed:
            assert rules.scheme != 'p3' or all(isinstance(v, float) for v in p3.values()), 'no pillar 3 to weight by'
            target = target_weights(held, p3, baskets, budgets, rules.scheme, max_position=rules.max_position)
            if rules.overweight and target:
                total = sum(target.values())
                bumped = {t: w+(rules.overweight if t in top else 0.0) for t, w in target.items()}
                scale = total/sum(bumped.values())
                target = {t: w*scale for t, w in bumped.items()}
        cost = traded = 0.0
        if changed or rules.rebalance == 'monthly':
            values, cash, cost, traded, _ = R.rebalance(values, cash, target, cost_rate)
        nav = sum(values.values())+cash
        weights = {}
        for t, v in sorted(values.items()):
            holdings.append(dict(date=date, ticker=t, basket=baskets[t], value=v, weight=v/nav))
            weights[baskets[t]] = weights.get(baskets[t], 0.0)+v/nav
        holdings.append(dict(date=date, ticker='CASH', basket='', value=cash, weight=cash/nav))
        monthly.append(dict(date=date, NAV=nav, PeriodReturn=nav/old_nav-1, PreTradeNAV=pre, Cost=cost,
                            TradedNotional=traded, Holdings=len(values), Covered=len(current),
                            CashWeight=cash/nav, basket_weights=weights))
        assert set(values) == {t for t in held if target.get(t, 0) > 0}, (date, sorted(values), sorted(held))
        previous = date

    etfs = [b['etf'] for b in spec['baskets'].values()]
    navs = [m['NAV'] for m in monthly]
    if mark:
        end_date, end_nav = final_mark(inp, region, values, cash, dates[-1], etfs)
    else:
        end_date, end_nav = dates[-1], navs[-1]
    stats = summarise(dates, navs, end_date, end_nav)
    summary = dict(region=region, **stats, final_NAV=end_nav,
                   min_holdings=min(m['Holdings'] for m in monthly), max_holdings=max(m['Holdings'] for m in monthly),
                   final_holdings=len(values),
                   exits=sum(e['event'] == 'EXIT_BOTTOM_QUARTILE' for e in events),
                   reentries=sum(e['event'] == 'REENTER' for e in events),
                   total_cost_NAV_units=sum(m['Cost'] for m in monthly),
                   total_traded_NAV_units=sum(m['TradedNotional'] for m in monthly),
                   max_weight=max((h['weight'] for h in holdings if h['ticker'] != 'CASH'), default=0.0),
                   mean_cash_weight=sum(m['CashWeight'] for m in monthly)/len(monthly))
    return dict(summary=summary, dates=dates+[end_date] if mark else list(dates), nav=navs+[end_nav] if mark else navs,
                monthly=monthly, holdings=holdings, events=events, scores=scores)


def benchmarks(inp, region, spec, result):
    """ETF legs, the published ETF mix and a mix carrying the run's own basket weights."""
    dates = result['dates'][:-1]
    etf = {name: b['etf'] for name, b in spec['baskets'].items()}
    legs = {e: R.etf_path(inp, region, e, dates) for e in etf.values()}
    fixed = {etf[name]: b['budget'] for name, b in spec['baskets'].items()}
    mix = R.mix_path(legs, [fixed]*len(dates))
    matched = R.mix_path(legs, [{etf[b]: w for b, w in m['basket_weights'].items()} for m in result['monthly']])
    return dict(legs=legs, mix=mix, matched=matched)
