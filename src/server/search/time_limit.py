"""How long a search's statements may run in the database, together.

A visitor's search (a public page's, a demo session's) is anyone's to send, and the biggest one a search may
be (text_search.MAX_WORDS, MAX_TERMS) runs for seconds on a library of thousands of clips, longer as it grows:
a few at once would hold every connection the API has. So a visitor's search is given so long in the database
and stopped past it (routers/query.py: 400 search_took_too_long). A person signed in as themselves searches
without a limit.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event, text
from sqlmodel import Session

_STOPPED = "57014"  # query_canceled: PostgreSQL stopped a statement at its statement_timeout


class TookTooLongError(Exception):
    """What ran took more than its time in the database, and was stopped."""


@contextmanager
def within(session: Session, seconds: float | None) -> Iterator[None]:
    """The statements the block runs on the session share `seconds` in the database: each is given what the
    ones before it left (PostgreSQL's statement_timeout, set for this transaction only), so the block's
    statements never run for more together, however many they are. Only their time counts, not the server's
    own between them. TookTooLongError once one is stopped for it, the transaction rolled back (PostgreSQL
    takes nothing more in it). After the block, statements have the limit the connection starts with (none,
    unless the database or its role sets one). None or 0: no limit.

    The limit is the transaction's: nothing in the block may commit, and after any other error raised in it
    the limit ends with the transaction (a request's ends there)."""
    if not seconds or seconds <= 0:
        yield
        return
    connection = session.connection()
    left = float(seconds)
    began = 0.0

    def give_what_is_left(conn, cursor, statement, parameters, context, executemany) -> None:
        nonlocal began
        began = time.monotonic()
        # On a cursor of its own: one that streams its rows takes a single statement. Never less than a
        # millisecond: 0 would be no limit at all.
        with cursor.connection.cursor() as own:
            own.execute(f"SET LOCAL statement_timeout = {max(math.ceil(left * 1000), 1)}")

    def take_what_it_used(conn, cursor, statement, parameters, context, executemany) -> None:
        nonlocal left
        left -= time.monotonic() - began

    event.listen(connection, "before_cursor_execute", give_what_is_left)
    event.listen(connection, "after_cursor_execute", take_what_it_used)
    try:
        try:
            yield
        finally:
            event.remove(connection, "before_cursor_execute", give_what_is_left)
            event.remove(connection, "after_cursor_execute", take_what_it_used)
        # Still under the last statement's limit, so within the same handling.
        session.execute(text("SET LOCAL statement_timeout TO DEFAULT"))
    except Exception as exc:
        # SQLAlchemy's error (its `orig` the driver's), or the driver's own from setting the limit.
        if getattr(getattr(exc, "orig", exc), "pgcode", None) != _STOPPED:
            raise
        session.rollback()
        raise TookTooLongError(f"more than {seconds:g} s in the database") from None
