# Trading-protocol audit evidence

The [report’s references](https://beta-blockers.github.io/beta-correcting-etfs-backtests-analysis/#s09) link to this audit. This snapshot comes from revision `2648c4ebe3123398ef40ee622b8fc33282d7659b`. It covers a separate trading protocol with its own start dates, policy gates and weighting assumptions. Use [the capped results](../capped) to verify the main HTML tables.

| Check | Evidence |
| --- | --- |
| Which companies had a public decision, and when could they enter? | [Policy register](data/policy_events.csv), [eligibility](results/strict_gate/eligibility.csv) and [coverage gaps](results/strict_gate/coverage_gaps.csv). |
| How did named recipients and supplier-inclusive lists compare? | [Strict-gate summary](results/strict_gate/summary.csv) and [monthly marks](results/strict_gate/levels.csv). |
| What did the filing-dated rule earn against its hold-all controls? | [Matched dates and controls](results/article_protocol/dated_gate_comparison.csv) and [monthly marks](results/article_protocol/levels.csv). |
| How did extra evidence change materials eligibility? | [Materials register](data/materials/policy_events.csv), [verified decisions](data/materials/policy_verification.json), [comparison summary](results/materials_evidence/summary.csv) and [monthly marks](results/materials_evidence/levels.csv). |
| How did the pooled US universe perform? | [Pooled US summary](results/all_us/summary.csv) and [monthly marks](results/all_us/levels.csv). |

The register in this snapshot retains the original audit’s evidence categories. The later capped analysis uses the reviewed [materials decision register](../capped/materials_decisions.csv).
