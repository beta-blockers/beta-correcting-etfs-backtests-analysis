"""Replay the return-leading stock rules and combine their actual U.S. holdings."""
from collections import defaultdict

from data import hac, risk
from issuer_replay import BASKET, model, single
from matched_rosters import screened
from measure import bench

STOCK_RULES = {
    "CHIPS": ("improvement", "q75"),
    "MAT": ("momentum", "q75"),
    "EU": ("improvement", "q50"),
}
RULE_NAMES = {"CHIPS": "improvement_q75", "IRA": "momentum_exit",
              "MAT": "momentum_q75", "EU": "improvement_q50"}


def stock_accounts(policy, start, *, drop="", overlay=""):
    index = model.index(policy, "binding", drop)
    if policy == "IRA":
        return screened(index, "alone_mom", start=start), screened(index, start=start)
    strategy = single(policy, "binding", STOCK_RULES[policy], start, drop=drop, overlay=overlay)
    basket = single(policy, "binding", BASKET, start, drop=drop)
    return strategy, basket


def record_paths(evidence, policy, rule, window, strategy, basket, sector, broad):
    for a, b, etf in zip(strategy, basket, sector, strict=True):
        date = a["date"]
        assert date == b["date"] == etf["date"]
        evidence["selected_paths"].append(dict(
            policy=policy, rule=rule, window=window, date=date, nav=a["nav"],
            basket=b["nav"], sector=etf["nav"], broad=broad.get(date)))


def record_holdings(evidence, book, scope, policy, rule):
    for month in book:
        weights = month["weights"]
        cash = 1 - sum(weights.values())
        assert cash >= -1e-10 and max(weights.values(), default=0) <= .35 + 1e-10
        for ticker, weight in [*sorted(weights.items()), ("CASH", max(0, cash))]:
            evidence["selected_holdings"].append(dict(
                scope=scope, policy=policy, rule=rule, date=month["date"], ticker=ticker, weight=weight))


def replay(evidence):
    for policy in ("CHIPS", "IRA", "MAT", "EU"):
        index = model.index(policy)
        sector = []
        nav = 100.
        for date, ret in model.calendar_sector(index, index.start).items():
            nav *= 1 + ret
            sector.append(dict(date=date, nav=nav))
        market = bench(policy)
        broad = {d: 100 * value / market[index.start] for d, value in market.items() if d >= index.start}
        for overlay in (("", "capacity") if policy == "EU" else ("",)):
            strategy, basket = stock_accounts(policy, index.start, overlay=overlay)
            rule = RULE_NAMES[policy] + ("_capacity" if overlay else "")
            record_paths(evidence, policy, rule, "full", strategy, basket, sector, broad)
            record_holdings(evidence, strategy, "standalone", policy, rule)

    # Restart all three membership rules together. Earlier gains and prior holdings
    # of the older standalone funds do not enter the combined account.
    study = model.study
    books = defaultdict(dict)
    for policy in study.policies:
        selected, _ = stock_accounts(policy, study.dates[0])
        assert [r["date"] for r in selected] == study.dates
        record_holdings(evidence, selected, "combined sleeve", policy, RULE_NAMES[policy])
        for row in selected:
            books[row["date"]][policy] = row["weights"]

    for window, dates in (("full", study.dates), ("last9", [d for d in study.dates if d >= study.test_start])):
        broad = {r["date"]: r["nav"] for r in study.simulate("spy", dates)}
        for rule in study.candidate_keys:
            strategy = study.simulate(rule, dates, stock_books=books)
            basket = study.simulate(rule, dates, basket="eligible")
            sector = study.simulate(rule, dates, basket="sector")
            record_paths(evidence, "US", rule, window, strategy, basket, sector, broad)

    # Each exclusion reranks both portfolios on the same roster and dates.
    for policy, ticker, start, overlay in [
        ("CHIPS", "MU", model.index("CHIPS").start, ""),
        ("IRA", "BE", model.index("IRA").start, ""),
        ("MAT", "", "2024-09-30", ""),
        ("EU", "ENR.DE", model.index("EU").start, ""),
        ("EU", "ENR.DE", model.index("EU").start, "capacity"),
    ]:
        a, b = stock_accounts(policy, start, drop=ticker, overlay=overlay)
        assert [r["date"] for r in a] == [r["date"] for r in b]
        nav, basket = ([r["nav"] for r in book] for book in (a, b))
        evidence["selected_checks"].append(dict(
            policy=policy, rule=RULE_NAMES[policy] + ("_capacity" if overlay else ""),
            excluded=ticker, start=start, end=a[-1]["date"], net=nav[-1]/100-1,
            basket=basket[-1]/100-1, drawdown=risk(nav), hac_t=hac(nav,basket)))
