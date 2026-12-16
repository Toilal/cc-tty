from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, replace

from cc_tty import restore
from cc_tty.commands import _selection


def _as_shown(summary: restore.Summary) -> restore.Summary:
    """With the prompt and the reply cut as the text form cuts them."""
    return replace(
        summary,
        last_prompt=summary.last_prompt and _selection.excerpt(summary.last_prompt),
        last_reply=summary.last_reply and _selection.excerpt(summary.last_reply),
    )


def run(args: argparse.Namespace) -> int:
    try:
        candidates = _selection.candidates(args)
    except restore.NoMatch as missing:
        print(_selection.no_match(args, missing), file=sys.stderr)
        return 1
    summaries = _selection.summaries(args, candidates)
    if args.json:
        payload = [
            {
                **vars(c),
                "account": c.account,
                **(
                    {"summary": asdict(_as_shown(summaries[c.session_id]))}
                    if summaries is not None
                    else {}
                ),
            }
            for c in candidates
        ]
        print(json.dumps(payload, indent=2))
        return 0
    if not candidates:
        print("No interrupted session found.")
        return 0
    for c in candidates:
        print(
            f"{_selection.format_time(c.interrupted_at)}  {c.agent}  {c.session_id}  "
            f"{c.account or '?'}  {c.title or '-'}  {c.cwd}"
        )
        if summaries is not None:
            for line in _selection.summary_lines(summaries[c.session_id]):
                print(f"    {line}")
    return 0
