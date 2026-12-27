# ruff: noqa: F811 — pytest fixtures are named as parameters
"""A visitor's search (a public page's, a demo session's) is given so long in the database
(src/server/search/time_limit.py, LUMIVERB_VISITOR_SEARCH_SEC): past it the search is stopped and answered
400 search_took_too_long, where a signed-in person's runs on. And only so many of them run at once in an API
process (src/server/search/at_once.py, LUMIVERB_VISITOR_SEARCHES_AT_ONCE): one more is answered 503
search_busy at once. Through the real API, search and database: a search is made to take long by a lock on the
table it reads.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from urllib.parse import quote

import pytest
from sqlalchemy import create_engine, event, text
from sqlmodel import Session

from src.server.config import get_settings
from tests.made_keys import unasked
from tests.real_account import someone
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_text_search import _clip, _describe, _library

pytestmark = pytest.mark.slow
ANON = {"Authorization": ""}
TOO_LONG = "That search took too long. Try fewer words."
BUSY = {"code": "search_busy", "message": "Search is busy. Try again in a moment.", "details": {}}
HELD = 40.0  # longer than _until waits, shorter than the time a held search is given (_limit(…, 90))


@contextmanager
def _searches_wait(env, at_most: float = 6.0):
    """While this holds, a search of the clips' words waits in the database (a lock on what it reads); let
    go after at_most seconds whatever happens, so a search nothing stops is answered late, not never. A test
    that waits for something while it holds (_until) gives it longer than that wait (HELD)."""
    held, let_go = threading.Event(), threading.Event()

    def hold() -> None:
        engine = create_engine(env[5])
        try:
            with engine.connect() as conn:
                conn.execute(text("LOCK TABLE asset_search IN ACCESS EXCLUSIVE MODE"))
                held.set()
                let_go.wait(at_most)
        finally:
            engine.dispose()

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert held.wait(15)
    try:
        yield
    finally:
        let_go.set()
        holder.join(15)


def _public_library(env) -> str:
    client, headers, *_ = env
    lib = _library(env)
    _describe(env, _clip(env, lib, "harbor/IMG_0001.jpg"), "a red boat in the harbor")
    assert client.patch(f"/v1/libraries/{lib}", json={"is_public": True}, headers=unasked(headers)).status_code == 200
    return lib


def _asked(lib: str, *terms: str, path: str = "/v1/query") -> str:
    return f"{path}?" + "&".join(f"f=query:{quote(t)}" for t in terms) + f"&f=library:{lib}"


def _limit(monkeypatch, seconds: float) -> None:
    monkeypatch.setattr(get_settings(), "lumiverb_visitor_search_sec", seconds)


def _at_once(monkeypatch, places: int) -> None:
    monkeypatch.setattr(get_settings(), "lumiverb_visitor_searches_at_once", places)


def _until(happened, seconds: float = 15.0) -> None:
    ends = time.monotonic() + seconds
    while not happened():
        assert time.monotonic() < ends, "it never happened"
        time.sleep(0.02)


def test_a_visitors_search_that_takes_too_long_is_stopped_and_said_plainly(env, monkeypatch):
    client, headers, *_ = env
    lib = _public_library(env)
    _limit(monkeypatch, 0.3)
    with _searches_wait(env):
        for path in ("/v1/query", "/v1/assets/facets"):
            began = time.monotonic()
            r = client.get(_asked(lib, "boat", path=path), headers=ANON)
            assert r.status_code == 400, (path, r.text)
            assert r.json()["error"] == {"code": "search_took_too_long", "message": TOO_LONG,
                                         "details": {"max_seconds": 0.3}}, path
            assert time.monotonic() - began < 4, path  # stopped, not let through when the lock went
    # The next one, in time, is answered as ever: nothing of the stopped one is left on its connection.
    _limit(monkeypatch, 10)
    r = client.get(_asked(lib, "boat"), headers=ANON)
    assert r.status_code == 200 and len(r.json()["items"]) == 1, r.text
    assert client.get(_asked(lib, "boat", path="/v1/assets/facets"), headers=ANON).status_code == 200


def test_a_signed_in_persons_search_is_never_stopped(env, monkeypatch):
    client, headers, *_ = env
    lib = _public_library(env)
    _limit(monkeypatch, 0.3)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with _searches_wait(env):
            waiting = pool.submit(client.get, _asked(lib, "boat"), headers=headers)
            time.sleep(1.0)  # three times what a visitor's is given
            assert not waiting.done()
        r = waiting.result(timeout=60)
    assert r.status_code == 200 and len(r.json()["items"]) == 1, r.text


def test_a_demo_sessions_search_is_stopped_the_same(env, monkeypatch):
    client, headers, _, _, tenant_id, _ = env
    lib = _public_library(env)
    typed = someone(client, tenant_id, "viewer")
    monkeypatch.setattr(get_settings(), "lumiverb_demo_viewer", "viewer@example.com")
    r = client.post("/v1/auth/demo", headers=ANON)
    assert r.status_code == 200, r.text
    demo = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/v1/me", headers=demo).json()["demo"] is True
    assert len(client.get(_asked(lib, "boat"), headers=demo).json()["items"]) == 1

    _limit(monkeypatch, 0.3)
    with _searches_wait(env):
        for path in ("/v1/query", "/v1/assets/facets"):
            r = client.get(_asked(lib, "boat", path=path), headers=demo)
            assert (r.status_code, r.json()["error"]["code"], r.json()["error"]["message"]) == (
                400, "search_took_too_long", TOO_LONG), (path, r.text)
    # The same viewer signed in with their password is a person searching: no limit.
    with ThreadPoolExecutor(max_workers=1) as pool:
        with _searches_wait(env):
            waiting = pool.submit(client.get, _asked(lib, "boat"), headers=typed)
            time.sleep(1.0)
            assert not waiting.done()
        assert waiting.result(timeout=60).status_code == 200

    # A demo session's search is one of the visitors' that run at once: it takes a place, and with none left
    # it's told search is busy, as a public page's visitor is.
    from src.server.search import at_once

    _limit(monkeypatch, 90)
    _at_once(monkeypatch, 1)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with _searches_wait(env, at_most=HELD):
            held = pool.submit(client.get, _asked(lib, "boat"), headers=demo)
            _until(lambda: at_once.running() == 1)
            for who in (demo, ANON):
                for path in ("/v1/query", "/v1/assets/facets"):
                    r = client.get(_asked(lib, "boat", path=path), headers=who)
                    assert (r.status_code, r.json()["error"]) == (503, BUSY), (path, r.text)
        assert held.result(timeout=60).status_code == 200
    assert at_once.running() == 0


def test_the_limit_can_be_changed_or_taken_away(env, monkeypatch):
    """LUMIVERB_VISITOR_SEARCH_SEC: 10 unless the env file says, 0 for none."""
    from src.server.config import Settings

    assert Settings.model_fields["lumiverb_visitor_search_sec"].default == 10.0
    monkeypatch.setenv("LUMIVERB_VISITOR_SEARCH_SEC", "2.5")
    assert Settings().lumiverb_visitor_search_sec == 2.5
    for not_a_time in ("-1", "inf", "nan", "86401"):  # PostgreSQL would refuse it at every search
        monkeypatch.setenv("LUMIVERB_VISITOR_SEARCH_SEC", not_a_time)
        with pytest.raises(ValueError):
            Settings()

    client, headers, *_ = env
    lib = _public_library(env)
    _limit(monkeypatch, 0)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with _searches_wait(env):
            waiting = pool.submit(client.get, _asked(lib, "boat"), headers=ANON)
            time.sleep(1.0)
            assert not waiting.done()
        assert waiting.result(timeout=60).status_code == 200


def test_a_search_a_visitor_repeats_is_run_once(env, monkeypatch):
    """Sixteen copies of one search are one search to the database for a visitor, with or without a time
    limit; a person's own is sent as they typed it. What a search may hold is as it was: a seventeenth is
    refused."""
    from src.server.database import _engines
    from src.server.search.text_search import MAX_TERMS

    client, headers, *_ = env
    lib = _public_library(env)
    sent: list[int] = []

    def note(conn, cursor, statement, parameters, context, executemany) -> None:
        if "FROM asset_search" in statement:
            sent.append(sum(1 for name in parameters if name.startswith("w")))

    def words_sent(copies: int, who: dict, *more: str) -> int:
        sent.clear()
        r = client.get(_asked(lib, *["red boat harbor"] * copies, *more), headers=who)
        assert r.status_code == 200 and len(r.json()["items"]) == 1, r.text
        assert len(sent) == 1, sent
        return sent[0]

    client.get(_asked(lib, "boat"), headers=ANON)  # the account's engine is made by now
    engine = _engines[env[5]]
    event.listen(engine, "before_cursor_execute", note)
    try:
        once = words_sent(1, ANON)
        assert once > 0
        assert words_sent(MAX_TERMS, ANON) == once
        assert words_sent(MAX_TERMS, headers) == once * MAX_TERMS
        # Beside another search, the copies are one and the other is kept: both must still match.
        assert words_sent(3, ANON, "boat") == words_sent(1, ANON, "boat") > once
        _limit(monkeypatch, 0)
        assert words_sent(MAX_TERMS, ANON) == once
    finally:
        event.remove(engine, "before_cursor_execute", note)
    r = client.get(_asked(lib, *["red boat harbor"] * (MAX_TERMS + 1)), headers=ANON)
    assert r.status_code == 400 and r.json()["error"]["code"] == "search_too_long", r.text


def test_the_time_is_what_the_statements_take_together(env):
    """src/server/search/time_limit.py within: each statement is given what the ones before it left."""
    from src.server.search.time_limit import TookTooLongError, within

    engine = create_engine(env[5])
    try:
        with Session(engine) as session:
            def limit() -> str:
                return session.execute(text("SHOW statement_timeout")).scalar_one()

            assert limit() == "0"
            # Two that each fit, and don't together: the second is stopped.
            with pytest.raises(TookTooLongError), within(session, 0.5):
                session.execute(text("SELECT pg_sleep(0.3)"))
                session.execute(text("SELECT pg_sleep(0.3)"))
            assert session.execute(text("SELECT 1")).scalar_one() == 1  # rolled back: the session goes on
            assert limit() == "0"

            # Only the database's time counts: the server busy between two statements costs the search nothing.
            with within(session, 2):
                session.execute(text("SELECT pg_sleep(0.1)"))
                time.sleep(2.5)
                session.execute(text("SELECT pg_sleep(0.1)"))
                assert limit() != "0"
            # After it, statements are limited as before: not at all.
            assert limit() == "0"
            session.execute(text("SELECT pg_sleep(0.6)"))

            # A statement that streams its rows (a cursor that takes one statement) is limited like any other.
            with within(session, 5):
                streamed = session.execute(text("SELECT generate_series(1, 3)"),
                                           execution_options={"stream_results": True})
                assert [row[0] for row in streamed] == [1, 2, 3]
            with pytest.raises(TookTooLongError), within(session, 0.2):
                session.execute(text("SELECT pg_sleep(2)"), execution_options={"stream_results": True}).all()
            assert limit() == "0"

            # None and 0 are no limit.
            for none in (None, 0):
                with within(session, none):
                    assert limit() == "0"

            # Any other database error is its own.
            from sqlalchemy.exc import ProgrammingError

            with pytest.raises(ProgrammingError), within(session, 5):
                session.execute(text("SELECT * FROM no_such_table"))
    finally:
        engine.dispose()


def test_no_connection_free_is_a_503_not_a_500(env, monkeypatch):
    """Every connection the API keeps to the account's database in use: the next request waits its turn, and
    past the wait is told the database is unavailable for now (try again), as when it's away."""
    from src.server import database
    from src.server.database import _engines

    client, headers, *_ = env
    lib = _public_library(env)
    usual = _engines.pop(env[5])
    monkeypatch.setattr(database, "_engine_kwargs", lambda: {"pool_pre_ping": True, "pool_size": 1,
                                                             "max_overflow": 0, "pool_timeout": 0.3})
    try:
        assert client.get("/v1/libraries", headers=headers).status_code == 200  # makes the small pool
        small = _engines[env[5]]
        held = small.connect()
        try:
            for path, who in (("/v1/libraries", headers), (_asked(lib, "boat"), ANON)):  # a person, a visitor
                r = client.get(path, headers=who)
                assert (r.status_code, r.json()["error"]["code"]) == (503, "database_unavailable"), (path, r.text)
        finally:
            held.close()
        assert client.get("/v1/libraries", headers=headers).status_code == 200
    finally:
        small = _engines.pop(env[5], None)
        if small is not None:
            small.dispose()
        _engines[env[5]] = usual


def test_one_visitors_search_too_many_is_told_at_once_that_search_is_busy(env, monkeypatch):
    """With every place taken (LUMIVERB_VISITOR_SEARCHES_AT_ONCE), one more visitor's search is answered at
    once: it doesn't wait, and keeps no place and no database connection. A person's own search isn't
    counted or refused, and a search that's done gives its place back."""
    from src.server.database import _engines
    from src.server.search import at_once

    client, headers, *_ = env
    lib = _public_library(env)
    assert client.get(_asked(lib, "boat"), headers=ANON).status_code == 200
    connections = _engines[env[5]].pool  # the API's own, to the account's database
    _limit(monkeypatch, 90)
    _at_once(monkeypatch, 2)
    with ThreadPoolExecutor(max_workers=3) as threads:
        with _searches_wait(env, at_most=HELD):
            held = [threads.submit(client.get, _asked(lib, "boat", path=path), headers=ANON)
                    for path in ("/v1/query", "/v1/assets/facets")]
            _until(lambda: (at_once.running(), connections.checkedout()) == (2, 2))
            for path in ("/v1/query", "/v1/assets/facets"):
                began = time.monotonic()
                r = client.get(_asked(lib, "harbor", path=path), headers=ANON)
                assert (r.status_code, r.json()["error"]) == (503, BUSY), (path, r.text)
                assert r.headers["Retry-After"] == "2", path
                assert time.monotonic() - began < 3, path  # at once: no wait for a place, nor for the lock
            assert (at_once.running(), connections.checkedout()) == (2, 2)  # nothing kept by those refused
            # A visitor's page that searches for nothing takes no place: it's answered.
            assert client.get(f"/v1/query?f=library:{lib}", headers=ANON).status_code == 200
            # Nor is a person's own search a visitor's: it waits here for the lock, as the held ones do.
            person = threads.submit(client.get, _asked(lib, "boat"), headers=headers)
            _until(lambda: connections.checkedout() == 3)
            assert not person.done() and at_once.running() == 2
        assert [r.result(timeout=60).status_code for r in (*held, person)] == [200, 200, 200]
    # Done, each gave its place back: the next ones are answered.
    assert at_once.running() == 0
    for path in ("/v1/query", "/v1/assets/facets"):
        assert client.get(_asked(lib, "harbor", path=path), headers=ANON).status_code == 200, path


def test_a_stopped_search_gives_its_place_back(env, monkeypatch):
    from src.server.search import at_once

    client, *_ = env
    lib = _public_library(env)
    _limit(monkeypatch, 0.3)
    _at_once(monkeypatch, 1)
    with _searches_wait(env):
        for _ in range(2):  # had the first kept the only place, the second would be told search is busy
            r = client.get(_asked(lib, "boat"), headers=ANON)
            assert (r.status_code, r.json()["error"]["code"]) == (400, "search_took_too_long"), r.text
    assert at_once.running() == 0


def test_the_places_can_be_changed_or_taken_away(env, monkeypatch):
    """LUMIVERB_VISITOR_SEARCHES_AT_ONCE: a third of the connections an API process keeps to a database
    unless the env file says, 0 for no cap."""
    from sqlalchemy.pool import QueuePool

    from src.server import database
    from src.server.config import Settings
    from src.server.search import at_once

    # The pool as the API makes its own (nothing connects): the default is a third of it, 2 at least.
    monkeypatch.delenv("SQLALCHEMY_NULLPOOL", raising=False)
    pool = create_engine("postgresql+psycopg2://nowhere.invalid/none", **database._engine_kwargs()).pool
    assert isinstance(pool, QueuePool)
    assert Settings.model_fields["lumiverb_visitor_searches_at_once"].default == 5 == max(
        2, (pool.size() + pool._max_overflow) // 3)
    monkeypatch.setenv("LUMIVERB_VISITOR_SEARCHES_AT_ONCE", "3")
    assert Settings().lumiverb_visitor_searches_at_once == 3
    for not_a_count in ("-1", "2.5", "many"):
        monkeypatch.setenv("LUMIVERB_VISITOR_SEARCHES_AT_ONCE", not_a_count)
        with pytest.raises(ValueError):
            Settings()

    # 0: as many as come, nobody told search is busy.
    client, *_ = env
    lib = _public_library(env)
    _limit(monkeypatch, 90)
    _at_once(monkeypatch, 0)
    with ThreadPoolExecutor(max_workers=3) as threads:
        with _searches_wait(env, at_most=HELD):
            held = [threads.submit(client.get, _asked(lib, "boat"), headers=ANON) for _ in range(3)]
            _until(lambda: at_once.running() == 3)
        assert [r.result(timeout=60).status_code for r in held] == [200, 200, 200]
    assert at_once.running() == 0
