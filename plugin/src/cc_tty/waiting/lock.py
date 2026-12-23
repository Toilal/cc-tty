"""The lock the running watcher holds, in a module of its own: the hooks ask after it at
each turn, without importing the watcher."""

from __future__ import annotations

import fcntl
import time
from collections.abc import Iterator
from contextlib import contextmanager

from cc_tty import state
from cc_tty.waiting import files

LOCK_POLL_SECONDS = 0.1


@contextmanager
def watch_lock(wait: float = 0.0, shared: bool = False) -> Iterator[bool]:
    """The watcher's lock, tried for `wait` seconds; `shared` to ask whether a
    watcher holds it, which keeps no other process from asking the same."""
    how = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    deadline = time.monotonic() + wait
    with state.open_append(files.state_dir() / "watch.lock") as lock:
        while True:
            try:
                fcntl.flock(lock, how | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(LOCK_POLL_SECONDS)
        try:
            yield True
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def is_watching() -> bool:
    with watch_lock(shared=True) as free:
        return not free
