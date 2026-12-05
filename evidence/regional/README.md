# Public Invest regional backtests

The regional replay applies dated policy eligibility to the original regional ranking and accounting model. The U.S. replay ranks eligible CHIPS, IRA and materials companies together in one account. That account supplies the U.S. stock examples. The six allocation budgets shown under Combined U.S. use the separate [capped-policy files](../capped/README.md).

## Recompute from a plain clone

Run from the repository root with Python 3.10 or newer. The code uses the standard library and the frozen files in this checkout, and can run offline.

```sh
python3 verify.py --regional
python3 verify.py --regional-output ./regional-output
```

`--regional` verifies the committed tables below, checks dates and costs for every account, and compares the rerun against the rounded levels and statistics in the published Public Invest report. The export command runs the same checks and writes the complete monthly NAV, eligibility, coverage, holdings, trades, scores, events and selection audit CSVs. `--replay` checks both the regional and capped-policy results. [Replay implementation](../../replay/src/bta/regional.py) · [Verifier](../../verify.py)

| File | Contents |
| --- | --- |
| [monthly.csv](monthly.csv) | Unrounded portfolio and ETF benchmark NAVs with pre-trade value, costs, turnover, cash weight and coverage counts. |
| [statistics.csv](statistics.csv) | Cumulative and annualized returns, volatility, drawdown, and Newey–West statistics against the equal-weight account. Returns and risk measures are fractions. |
| [stock_reviews.csv](stock_reviews.csv) | Score, percentile thresholds, ranked accounting components, observation ID, date of availability, post-trade weight and decision for each featured stock and month. |
| [holding_periods.csv](holding_periods.csv) | Entry review, last month held after trading, and the date of exit or the final trading close. |
| [audit.csv](audit.csv) | Audited run IDs, NAV marks, scored rows and counts of month-end marks reconciled to the historical screen before the first switch. |
| [published_reference.json](published_reference.json) | European Figure 2 levels and Table 2 display values, plus the stock claims and holding dates in the published page. This is a verification target. |

## Eligibility, costs and inference

| Account | Long start | Substack start | First review under the new policy screen |
| --- | --- | --- | --- |
| Pooled U.S. | June 2019 | September 2022 | Materials June 2023, IRA June 2024, CHIPS December 2024 |
| Europe | June 2019 | September 2021 | December 2022 |

Before a switch, the affected companies use the historical public-support screen. From the switch, the code uses binding decisions in the corresponding frozen ledger. A company eligible under multiple U.S. policies has one score and one position. Binding policy disclosures can count in the review month. Financial observations and their components must be available before the first day of that month. The audit carries the previous holdings and cash through every switch, marks them at the next review and reconciles the subsequent trades. [Policy decisions](../../replay/data/policy_events.csv) · [Materials decisions](../../replay/data/materials/policy_events.csv) · [Replication inputs](../../replay/vendor/replication)

The baseline ranks operating return on capital employed and cash earnings quality among the covered companies at each review. The alternatives give that score and either the improvement rank or the price momentum rank equal weight when the added signal is available. Q50 and Q75 refer to the entry percentile. The baseline exits at or below the first quartile at a quarterly review and can also exit on loss of coverage, loss of eligibility or the nine-stock cap. The equal-weight control uses the same regional screen and holds all covered companies at quarterly reviews. The engine marks and reweights monthly. The U.S. account charges 10 basis points per dollar traded and uses 60% SOXX and 40% ICLN as its ETF comparison. Europe charges 15 basis points per euro traded and uses 50% EXV3.DE and 50% IQQH.DE. The ETF comparisons carry zero modeled trading costs. [Regional scoring and trading wrapper](../../replay/src/bta/replication.py) · [Rank and selection engine](../../replay/vendor/replication/recovery_rules.py)

Each window starts with 100 before the first trade. The final CSV mark is labeled October 31, 2026 and represents the October 30 trading close used in the charts and annualization. The t-statistic uses monthly log-return differences against the equal-weight control, calculated from unrounded NAVs with a Newey–West covariance estimate and Bartlett weights. Nominal p-values use a two-sided normal approximation. [Return and inference formulas](../../replay/src/bta/stats.py) · [Newey and West (1987)](https://doi.org/10.2307/1913610)

## The cited U.S. company reviews

| Company and review | Score | Relevant threshold and result |
| --- | ---: | --- |
| Micron, June 2023 | 0.436 | Above the 0.311 first quartile. The nine-stock capacity limit triggered the exit. |
| Micron, June 2024 | 0.383 | Below the 0.404 median. Micron remained out. |
| Intel, June 2024 | 0.505 | Above the 0.404 median. Intel re-entered at the June review. |
| Intel, September 2024 | 0.495 | The nine-stock capacity limit triggered the exit at the September review. |
| GlobalFoundries, March 2024 to December 2025 | | Re-entered in March 2024 and exited in March 2025. It re-entered in September 2025 and exited in December 2025. |

A holding period ends at the close on which the account sells the stock, so the exit can appear in that month's timeline label even though the post-trade weight is zero. [Monthly review ledger](stock_reviews.csv) · [Holding periods](holding_periods.csv) · [Published Public Invest report](https://beta-blockers.github.io/beta-correcting-invest-public/)
