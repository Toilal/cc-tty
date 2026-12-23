from __future__ import annotations

import argparse

from cc_tty import attention, registry, restore, runs

RECORD_RETENTION_SECONDS = 14 * 24 * 3600


def run(args: argparse.Namespace) -> int:
    if args.prune:
        registry.prune(RECORD_RETENTION_SECONDS)
        runs.prune(RECORD_RETENTION_SECONDS)
        attention.prune(RECORD_RETENTION_SECONDS)
    restore.settle()
    return 0
