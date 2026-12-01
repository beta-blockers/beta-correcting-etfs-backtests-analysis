# Industrial-policy portfolio backtests

This repository contains the published report, the evidence behind its numbers, and a replay of the capped portfolios. The main series run through the October 30, 2026 close. CSV dates use calendar month-end labels.

[Interactive report](https://beta-blockers.github.io/beta-correcting-etfs-backtests-analysis/) · [Monthly charts and downloads](https://beta-blockers.github.io/beta-correcting-etfs-backtests-analysis/#s08) · [Monthly data in this repository](evidence/capped/selected_paths.csv)

| Location | Contents |
| --- | --- |
| [docs/index.html](docs/index.html) | Self-contained report for GitHub Pages. Opening the downloaded file gives the same charts and tables offline. |
| [evidence/capped](evidence/capped) | Monthly returns and matched baskets, stock rankings, issuer weights, disclosure dates, and sensitivity results behind the report. |
| [evidence/audit](evidence/audit) | Linked protocol audit with dated eligibility, matched controls, materials coverage and pooled US results. |
| [replay](replay) | Model code, frozen inputs and the pinned price and accounting dependency used to replay the main results. |
| [verify.py](verify.py) | Recalculates the report tables from the evidence and checks the embedded CSV. An optional full replay runs the trading model. |

## Verify locally

After cloning the repository, run these commands with Python 3.10 or newer.

    python3 verify.py
    git submodule update --init --depth 1
    python3 verify.py --replay

The first command checks all 17 HTML tables and the embedded CSV from the deposited evidence. The last command reconstructs the selected stock and allocation paths, holdings, issuer exclusions, matched-roster comparisons and ledger-date sensitivities using the frozen inputs. [Evidence and method notes](evidence/capped/README.md) · [Replay inputs and provenance](replay/README.md)

## GitHub Pages

GitHub Pages publishes the [report](https://beta-blockers.github.io/beta-correcting-etfs-backtests-analysis/) from `/docs` on `main`. Each run records the commit and the public URL in the [deployment history](https://github.com/beta-blockers/beta-correcting-etfs-backtests-analysis/actions/workflows/pages/pages-build-deployment).
