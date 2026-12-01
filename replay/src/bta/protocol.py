"""Membership and weighting rules of the article's protocol.

Exit        a holding at or below the 25th percentile of composite scores leaves at the
            quarterly review. "No exceptions, no overrides."
Re-entry    an exited company above the threshold for two consecutive quarterly reviews
            returns. The article's base rule uses the 25th percentile; its stricter
            variant, and the pbt-etf pilot, use the median.
Entry       a newly eligible company is added at its first review (event-driven entry).
Weights     basket budgets first (US 60/40, Europe 50/50); inside a basket, weights
            proportional to pillar 3, kept within 0.5x to 1.5x of equal weight.

The percentile, streak and weighting logic mirrors nxyziggy/pbt-etf
(scoring/rules.py, portfolio/construction.py), which encodes the same article.
"""
import math
from dataclasses import dataclass, field


def percentile(xs, p):
    """Linear interpolation at (n - 1) x p, as numpy and the replication engine do."""
    xs = sorted(xs)
    pos = (len(xs)-1)*p
    a, b = math.floor(pos), math.ceil(pos)
    return xs[a]+(xs[b]-xs[a])*(pos-a)


def prev_quarter(q):
    year, n = q.split('-Q')
    y, n = int(year), int(n)
    return f'{y-1}-Q4' if n == 1 else f'{y}-Q{n-1}'


@dataclass
class Decision:
    quarter: str
    exit_threshold: float = float('nan')
    reentry_threshold: float = float('nan')
    frozen: bool = False
    exits: list = field(default_factory=list)
    reentries: list = field(default_factory=list)
    watches: dict = field(default_factory=dict)        # exited company -> current streak
    pass_quarters: dict = field(default_factory=dict)  # exited company -> quarter it passed


def apply_quarter(quarter, composites, held, exited, streaks, last_pass,
                  exit_pct=25, reentry_pct=25, reentry_streak=2, min_universe=4, reentry_scores=None):
    """One quarterly review over the threshold universe (everything scored this quarter).

    Below `min_universe` scored companies a quartile is not defined: no exits and no
    re-entries are taken and streaks are kept. `reentry_scores`, when given, are the scores
    (of the same companies) that re-entry is judged on; by default the exit scores.
    """
    d = Decision(quarter, watches=dict(streaks))
    values = list(composites.values())
    if len(values) < min_universe:
        d.frozen = True
        return d
    again = composites if reentry_scores is None else reentry_scores
    assert set(again) == set(composites)
    d.exit_threshold = percentile(values, exit_pct/100)
    d.reentry_threshold = percentile(list(again.values()), reentry_pct/100)
    for t in sorted(held):
        if t in composites and composites[t] <= d.exit_threshold:
            d.exits.append(t)
    for t in sorted(exited):
        if t in held or t not in again:
            continue
        if again[t] > d.reentry_threshold:
            last = last_pass.get(t)
            if last == quarter:
                streak = streaks.get(t, 0)
            elif last == prev_quarter(quarter):
                streak = streaks.get(t, 0)+1
            else:
                streak = 1                      # first pass, or a gap: start again
            d.pass_quarters[t] = quarter
            if streak >= reentry_streak:
                d.reentries.append(t)
                d.watches[t] = 0
            else:
                d.watches[t] = streak
        else:
            d.watches[t] = 0                    # any failing quarter resets the streak
    return d


def project_bounded_simplex(base, lo, hi, max_iters=100):
    """Project weights onto {lo <= w_i <= hi, sum(w) = 1} by iterated clipping."""
    w = dict(base)
    for _ in range(max_iters):
        clipped = {t: min(hi, max(lo, x)) for t, x in w.items()}
        residual = 1.0-sum(clipped.values())
        if abs(residual) < 1e-12:
            return clipped
        free = [t for t in clipped if (residual > 0 and clipped[t] < hi-1e-15)
                or (residual < 0 and clipped[t] > lo+1e-15)]
        if not free:
            return {t: 1.0/len(clipped) for t in clipped}
        adj = residual/len(free)
        w = {t: clipped[t]+(adj if t in free else 0.0) for t in clipped}
    clipped = {t: min(hi, max(lo, x)) for t, x in w.items()}
    s = sum(clipped.values())
    return {t: x/s for t, x in clipped.items()}


def target_weights(holdings, p3, basket_of, budgets, scheme='p3', floor=0.5, cap=1.5,
                   max_position=None, eps=0.01):
    """Target weights for the post-review holdings.

    scheme       'p3'            basket budgets, pillar-3 proportional inside each basket
                 'equal_basket'  basket budgets, equal weights inside each basket
                 'equal_pool'    equal weights across all holdings, no baskets
    A basket with no holding passes its budget to the others pro rata.
    max_position caps a single company; the excess stays in cash inside its basket.
    """
    assert scheme in ('p3', 'equal_basket', 'equal_pool')
    holdings = sorted(holdings)
    if not holdings:
        return {}
    if scheme == 'equal_pool':
        return {t: 1.0/len(holdings) for t in holdings}
    by_basket = {}
    for t in holdings:
        by_basket.setdefault(basket_of[t], []).append(t)
    total = sum(budgets[b] for b in by_basket)
    weights = {}
    for basket, members in by_basket.items():
        budget = budgets[basket]/total
        eq = 1.0/len(members)
        if scheme == 'p3' and len(members) > 1:
            raw = {t: max(eps, p3.get(t, 0.0)) for t in members}
            s = sum(raw.values())
            base = project_bounded_simplex({t: raw[t]/s for t in members}, floor*eq, cap*eq)
        else:
            base = {t: eq for t in members}
        w = {t: budget*base[t] for t in members}
        if max_position is not None and max_position < 1 and any(x > max_position+1e-12 for x in w.values()):
            if len(members)*max_position <= budget+1e-12:
                w = {t: max_position for t in members}
            else:
                shares = project_bounded_simplex({t: x/budget for t, x in w.items()}, 0.0, max_position/budget)
                w = {t: budget*x for t, x in shares.items()}
        weights.update(w)
    return weights
