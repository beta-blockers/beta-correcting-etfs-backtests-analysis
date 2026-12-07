# Industrial-policy portfolio backtests

This repository contains the published report, the evidence behind its numbers, and reproducible capped-policy and regional portfolios. The main series run through the October 30, 2026 close. CSV dates use calendar month-end labels.

[Interactive report](https://beta-blockers.github.io/beta-correcting-etfs-backtests-analysis/) · [Monthly charts and downloads](https://beta-blockers.github.io/beta-correcting-etfs-backtests-analysis/#s08) · [Monthly data in this repository](evidence/capped/selected_paths.csv)

| Location | Contents |
| --- | --- |
| [docs/index.html](docs/index.html) | Self-contained report for GitHub Pages. Opening the downloaded file gives the same charts and tables offline. |
| [evidence/capped](evidence/capped) | Monthly returns and matched baskets, stock rankings, issuer weights, disclosure dates, and sensitivity results behind the report. |
| [evidence/regional](evidence/regional) | Pooled U.S. and European replays, including the December 2022 European switch and the Micron, Intel and GlobalFoundries reviews in [“beta-correcting” ETFs](https://beta-blockers.github.io/beta-correcting-invest-public/). |
| [evidence/audit](evidence/audit) | Linked protocol audit with dated eligibility, matched controls, materials coverage and pooled US results. |
| [replay](replay) | Model code, frozen inputs and the bundled price and accounting engine. |
| [verify.py](verify.py) | Recalculates the report tables from the evidence and checks the embedded CSV. An optional full replay runs the trading model. |

## Verify locally

Clone this repository and run these commands with Python 3.10 or newer. The replay uses the standard library and the frozen files in this checkout.

    python3 verify.py
    python3 verify.py --regional
    python3 verify.py --replay

The first command checks all 17 HTML tables and the embedded CSV. `--regional` reruns the pooled accounts and checks their returns, charts and stock examples. `--replay` also reconstructs the selected stock and allocation paths, holdings, issuer exclusions, matched-roster comparisons and ledger-date sensitivities. To export the complete regional holdings, trades, scores and coverage ledgers, run `python3 verify.py --regional-output ./regional-output`. [Regional evidence and method](evidence/regional/README.md) · [Capped evidence and method](evidence/capped/README.md) · [Replay inputs and provenance](replay/README.md)

## GitHub Pages

GitHub Pages publishes the [report](https://beta-blockers.github.io/beta-correcting-etfs-backtests-analysis/) from `/docs` on `main`. Each run records the commit and the public URL in the [deployment history](https://github.com/beta-blockers/beta-correcting-etfs-backtests-analysis/actions/workflows/pages/pages-build-deployment).
