"""Nonblocking notification of atomic state publications during a focus check."""

from __future__ import annotations

import ctypes
import os
import select
import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path


@contextmanager
def watch(directories: list[Path]) -> Iterator[Callable[[], bool]]:
    """Each poll reports changes since the preceding poll, without a file scan."""
    with ExitStack() as stack:
        if sys.platform == "darwin":
            queue = select.kqueue()
            stack.callback(queue.close)
            events = []
            for directory in directories:
                fd = os.open(directory, os.O_RDONLY)
                stack.callback(os.close, fd)
                events.append(
                    select.kevent(
                        fd,
                        filter=select.KQ_FILTER_VNODE,
                        flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                        fflags=select.KQ_NOTE_WRITE
                        | select.KQ_NOTE_DELETE
                        | select.KQ_NOTE_RENAME,
                    )
                )
            queue.control(events, 0, 0)
            yield lambda: bool(queue.control(None, len(events), 0))
        else:
            libc = ctypes.CDLL(None, use_errno=True)
            if not hasattr(libc, "inotify_init1") or not hasattr(
                libc, "inotify_add_watch"
            ):
                raise OSError("inotify unavailable")
            fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if fd < 0:
                raise OSError(ctypes.get_errno(), "inotify_init1")
            stack.callback(os.close, fd)
            # Moved from/to, create, delete, delete self and move self.
            for directory in directories:
                if libc.inotify_add_watch(fd, os.fsencode(directory), 0xFC0) < 0:
                    raise OSError(ctypes.get_errno(), "inotify_add_watch")

            def changed() -> bool:
                try:
                    return bool(os.read(fd, 65536))
                except BlockingIOError:
                    return False

            yield changed
