"""Locate this repository and the pinned replication repository it runs on."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT/'data'
RESULTS = ROOT/'results'
VENDOR = Path(os.environ.get('REPLICATION_REPO', ROOT/'vendor'/'replication'))
VENDOR_COMMIT = '50948d0afd2d8f0d8e8c689bcb7a6ef182d40860'


def use_vendor():
    """Put the replication repository (engine and frozen data) on the import path."""
    if not (VENDOR/'backtest.py').is_file():
        raise SystemExit(
            f'Replication repository not found at {VENDOR}.\n'
            'Run: git submodule update --init --depth 1   (or set REPLICATION_REPO)')
    if str(VENDOR) not in sys.path:
        sys.path.insert(0, str(VENDOR))
    return VENDOR
