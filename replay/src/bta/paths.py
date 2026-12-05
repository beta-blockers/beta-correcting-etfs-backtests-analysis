"""Locate the replay and its frozen replication inputs."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT/'data'
RESULTS = ROOT/'results'
SNAPSHOT = ROOT/'vendor'/'replication'
VENDOR = Path(os.environ.get('REPLICATION_REPO', SNAPSHOT))
VENDOR_COMMIT = '50948d0afd2d8f0d8e8c689bcb7a6ef182d40860'


def use_vendor():
    """Put the replication engine and frozen data on the import path."""
    if not (VENDOR/'backtest.py').is_file():
        raise SystemExit(
            f'Replication engine not found at {VENDOR}.\n'
            'Use the snapshot bundled in this checkout or set REPLICATION_REPO to a compatible local copy.')
    if str(VENDOR) not in sys.path:
        sys.path.insert(0, str(VENDOR))
    return VENDOR
