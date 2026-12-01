# Evidence for the capped portfolios

The portfolios hold US semiconductors, US IRA energy companies, US materials companies and European companies. The combined US fund restarts the three US rules on the same date and applies a monthly sleeve budget. The cap is 35% per issuer after rebalancing. The accounts start at 100 before trading costs. European amounts are in euros and the US amounts are in dollars.

| Question | Evidence |
| --- | --- |
| What did the fund and its comparisons earn each month? | [Monthly charts in the report](https://beta-blockers.github.io/beta-correcting-etfs-backtests-analysis/#s08) and [monthly levels (CSV)](selected_paths.csv) for the selected rules, their eligible baskets, sector funds and broad market. The US rows also include all six budgets and the nine-month restarts. |
| Which stocks qualified and what did the rules own? | [Company scores and prices at quarterly reviews](issuer_quarters.csv), [month-end issuer and cash targets](selected_holdings.csv), and the [materials decision register](materials_decisions.csv). |
| How did nearby rules and other rosters perform? | [Rule variants](variants.csv), [runner-up comparisons](runner_up.csv), [matched rosters](matched_rosters.csv), and [selected omissions and restart](selected_checks.csv). [Additional checks](additional_checks.csv) include the later Cabot date. |
| How sensitive were results to a company or start date? | [CHIPS omissions](chips_omissions.csv), [IRA omissions](ira_omissions.csv), [materials restarts](materials_restarts.csv) and [omissions](materials_omissions.csv), [Europe omissions](europe_omissions.csv), and combined-fund [restarts](combined_restarts.csv) and [omissions](combined_omissions.csv). |
| How did the study handle award dates and capacity? | [Three materials register versions](date_sensitivity.csv), [original Cabot transaction](../../replay/data/materials/cabot-transaction.csv), [dated project disclosures](../../replay/studies/industrial-policy-strategies/execution_and_supply_chains/ledger.json) and [sizing tests](overlay_tests.csv). |
| What statistics account for monthly dependence and rule selection? | [Quarterly rank correlations](rank_by_quarter.csv), [rank test summary](rank_summary.csv), and [published family bootstrap](family_search.csv). |

## Reading the files

- Monthly levels use adjusted source prices where available. The October 2026 calendar mark represents the October 30 close. An empty broad-market value means the matched observation was unavailable. US `last9` rows start fresh at the January 2026 close with the existing sleeve targets.
- The paired Newey–West statistic compares monthly log returns of the rule with the named control. Cumulative returns use the initial capital of 100. Nominal p-values use a two-sided normal reference. Family search p-values come from the research edition's shared-month resampling. [Statistical functions](../../replay/src/bta/stats.py)
- The narrow IRA headline uses momentum for exits, with a 0.001 operations-and-award tie-breaker. A 50/50 current-quality and momentum score is a distinct variant. The rule acts after the public evidence and market data satisfy the eligibility check. [Selected rules](../../replay/studies/industrial-policy-strategies/comprehensive/return_choices.py) · [Momentum formula](../../replay/src/bta/pillars.py#L153-L167)
- The matched eligible-company baskets in the opening table finish above their sector ETFs in all five rows on this sample. The reported search p-values test the stock rules against their eligible-company baskets. A significance claim about a basket relative to sector ETFs needs its own paired test.

## Snapshot provenance

Issuer evidence and the selected replay code come from the research revision `544926e8fce1d7ec5d363ea6065a886430c1c677`. The `selected_paths.csv` bytes are the report's embedded download. Its rows match the pinned research CSV, with LF line endings. The report release `7b97490feb9daef48739fe8b5a130a32a2f55257` supplies the published family probabilities, runner-up rows and additional checks.

The separate restart and omission CSVs archive the reported precision of the supporting research tables. The repository includes the published bootstrap outputs. The original resample draws and random seed were unavailable in the source revision. `verify.py --replay` recomputes the main portfolios and selected sensitivities from local inputs.
