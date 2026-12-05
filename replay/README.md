# Replay the capped-policy and regional portfolios

Run `python3 verify.py --replay` from the repository root with Python 3.10 or newer. The calculation uses the standard library and the tracked frozen inputs. To run just the two regional replays, use `python3 verify.py --regional`. To write their detailed ledgers, use `python3 verify.py --regional-output ./regional-output`. [Regional method and audit](../evidence/regional/README.md)

| Location | What it supplies |
| --- | --- |
| [data](data) | Financial statements, dated policy decisions, rates, award terms and materials prices used by the replay. |
| [src/bta](src/bta) | As-of filtering, score calculations, portfolio accounting and return statistics. |
| [Regional replay](src/bta/regional.py) | Switch dates, phased eligibility, both account windows, statistics and stock-review ledgers for Public Invest. |
| [Selected rules](studies/industrial-policy-strategies/comprehensive/return_choices.py) | The four capped policy accounts, combined US budgets and five selected sensitivity checks. The [portfolio rules section](https://beta-blockers.github.io/beta-correcting-etfs-backtests-analysis/#s02) explains how stocks enter and leave the portfolios. |
| [US allocation engine and inputs](studies/industrial-policy-strategies/us_allocations) | Frozen market prices, all-eligible targets and sector benchmarks used to trade and compare the six budgets. |
| [vendor/replication](vendor/replication) | Tracked subset of replication engine and frozen input files from commit `50948d0afd2d8f0d8e8c689bcb7a6ef182d40860`, with the original license and a SHA-256 manifest. |

The selected replay preserves the layout of the relevant modules from revision `544926e8fce1d7ec5d363ea6065a886430c1c677` so their input paths resolve locally. The paired t and drawdown formulas were extracted from the old report builder. The mandate module loads earlier scored-entry results only when its earlier-edition validation function is called. The supported entry point for this repository is [verify.py](../verify.py). It checks the tables without generating or editing the HTML.

Sources for the original inputs are recorded in the decision registers, in the raw files where available, and in the pinned replication dependency. The trial uses a historical candidate list. The monthly observations, exclusion tests, and simulated transaction costs describe the observed sample.
