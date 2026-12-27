"""How many visitors' searches run at once in this API process.

A visitor's search (a public page's, a demo session's) is anyone's to send, and each holds one of the
connections the process keeps to the account's database for as long as it runs (up to its time:
time_limit.py). Enough of them at once would hold them all, and everyone else's requests would wait for one.
So they have so many places (LUMIVERB_VISITOR_SEARCHES_AT_ONCE), and one more is refused at once
(routers/query.py: 503 search_busy), never left waiting: it takes no place and no connection. A person signed
in as themselves is never counted or refused.

A place is held for the search itself, the part that can take long: what a request reads before and after it
(the page of clips it found, their filters' counts) is not counted. Each API process counts its own (the count
is this module's, in memory), as each has its own connections, and counts every account's visitors together.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

# What a refused search is told to wait before asking again (Retry-After): most searches are done well within it.
RETRY_AFTER_SEC = 2

_lock = threading.Lock()
_running = 0


class BusyError(Exception):
    """Every place is taken."""


def running() -> int:
    """How many visitors' searches hold a place now."""
    return _running


@contextmanager
def place(at_most: int | None) -> Iterator[None]:
    """One of `at_most` places for as long as the block runs, given back however it ends. BusyError at
    once, the block not run, when they're all taken. 0: counted, and never refused. None: no visitor's, so
    nothing is counted."""
    global _running
    if at_most is None:
        yield
        return
    with _lock:
        if at_most > 0 and _running >= at_most:
            raise BusyError
        _running += 1
    try:
        yield
    finally:
        with _lock:
            _running -= 1
