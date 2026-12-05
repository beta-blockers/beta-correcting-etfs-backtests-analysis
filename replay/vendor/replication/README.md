# Frozen replication snapshot

The engine modules and data here are exact copies of the files needed by `verify.py --replay`, taken from the pinned [replication revision](https://github.com/beta-blockers/beta_correcting_ETFs_backtests/tree/50948d0afd2d8f0d8e8c689bcb7a6ef182d40860). The inputs are tracked in this repository. The original [MIT license](LICENSE) and a [SHA-256 manifest](SHA256SUMS) accompany the snapshot. The verifier checks the manifest before running the models.

`data/daily`, `data/prices_monthly.csv` and the extension and FX files supply adjusted-price and currency marks. The annual, interim and restoration files supply dated accounting inputs and source registries. `data/pillar2` contains the historical eligibility research and listing dates. `data/vendor` contains archived statement inputs used in the capped-policy study. Sources and publication dates are recorded in the underlying rows and registries.
