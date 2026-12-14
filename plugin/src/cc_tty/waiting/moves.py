"""The moves the user makes from a session's band (`cc-tty waiting back`,
`forward`, `to`): round the band's list, or straight to one session, which leaves
the queue once reached, whether the user acts there or not.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from cc_tty import attention, sessions
from cc_tty.waiting import files, roster

if TYPE_CHECKING:
    from cc_tty.terminals import Backend


def put_back(session_id: str) -> None:
    """A session a switch took the user to, left before they came back to the
    keyboard, goes back in the queue."""
    found = attention.recorded(session_id)
    if found is None or found.state == attention.WORKING:
        return
    attention.mark_served(session_id, found, served=False)


def walk(
    backend: Backend,
    step: int,
    from_session: str | None = None,
    pause: bool = False,
) -> str | None:
    """Go `step` sessions back (-1) or forth (1) round the band's list, from
    `from_session`, the one whose band was used, else from the session with the
    keyboard. The name gone to, or None."""
    live = sessions.live()
    in_supported_terminal = {s.session_id for s in live if s.in_supported_terminal}
    ids = [i for i in roster.listed_ids() if i in in_supported_terminal] or [
        e.session.session_id
        for e in roster.roster(live, attention.all_recorded(), roster.order())
    ]
    start = from_session or roster.focused_session(backend.focused_title(), live)
    if start not in ids:
        return None
    if len(ids) < 2:
        return None
    index = (ids.index(start) + step) % len(ids)
    return go(backend, ids[index], start, pause)


def go(
    backend: Backend,
    to_session: str,
    from_session: str,
    pause: bool = False,
    answer: bool = False,
) -> str | None:
    """Bring a session of the band's list to the front, from the one whose band
    picked it, and take it out of the queue: the user chose to see it; with
    `answer`, to answer its question, coming back once answered. The name gone to,
    or None."""
    live = sessions.live()
    target = next((s for s in live if s.session_id == to_session), None)
    if target is None or not backend.focus(target):
        return None
    attention.mark_served(to_session, attention.recorded(to_session))
    left = next((s for s in live if s.session_id == from_session), None)
    name = target.name or to_session[:8]
    left_name = (left.name if left else None) or from_session[:8]
    files.write_trail(
        files.Trail(
            [from_session, to_session], [left_name, name], 1, time.time(), False
        )
    )
    if pause:
        files.take_over()
    files.write_answering(
        files.Answering(to_session, from_session, time.time()) if answer else None
    )
    return name
