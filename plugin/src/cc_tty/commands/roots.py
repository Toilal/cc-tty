from __future__ import annotations

import argparse
import json

from cc_tty import repos


def run(args: argparse.Namespace) -> int:
    found = []
    for path in args.paths:
        root = repos.repo_root(path)
        temporary = repos.is_temporary(repos.session_directory(path) or path)
        found.append({"root": str(root) if root else None, "temporary": temporary})
    print(json.dumps(found))
    return 0
