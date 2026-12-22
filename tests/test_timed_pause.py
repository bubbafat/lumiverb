# ruff: noqa: F811 — pytest fixtures are named as parameters
"""Pauses that end (Robert, Dec 21: "There is full, permanent, pause and
timed pause. Kind of like Google Drive.").

A switch's work, Pause all or a library's scans is paused until someone
resumes it, or for so many minutes (1 to a week), and then it ends by
itself: every reader asks lineage.pauses(), which leaves an ended pause out,
so nothing runs at the end. Pausing again takes the latest choice, as Drive
does, with no need to resume first ("Do I have to bounce through active to
say 'we're fully paused now but I want to start in 2 hours'"). Pause all's
end is its own: what was paused on its own before keeps its own pause and
end, and what Pause all becomes when one part of it is resumed keeps Pause
all's end and is Pause all's again at the next Pause all. A reader device
is told how long each pause has left and ends it by its own clock
(tests/test_device_client.py).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, text

from src.shared.producers import FOREVER
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_library_scans_pause import PAUSE, _listed, _row
from tests.test_processing_pause_api import _producers, _queue, _switches
from tests.test_reconciler import _library

pytestmark = pytest.mark.slow

DESCRIBE, CAPTURE, PROXY = "lumiverb.image.description", "lumiverb.capture_time", "lumiverb.video.analysis_proxy"
UNTIL_RESUMED = {"scope": "work", "minutes": FOREVER}
WORK = {"scope": "work"}  # resuming says no minutes
START = {"scope": "", "media_type": "all", "moves": "skip"}  # a scan


def _for(minutes: int) -> dict:
    return {"scope": "work", "minutes": minutes}


def move_clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """This server's clock, moved on so many minutes at each call: what
    reads it then (lineage.pauses, a route's now) sees the later time."""
    import src.server.repository.lineage as lineage
    import src.shared.utils as utils

    real, ahead = utils.utcnow, [timedelta()]

    def now() -> datetime:
        return real() + ahead[0]

    def move(minutes: float) -> None:
        ahead[0] += timedelta(minutes=minutes)

    monkeypatch.setattr(utils, "utcnow", now)
    monkeypatch.setattr(lineage, "utcnow", now)
    return move


@pytest.fixture
def later(monkeypatch):
    return move_clock(monkeypatch)


@pytest.fixture
def resumed(env):
    """Every switch and every library's scans running again after the test."""
    yield
    client, headers, *_ = env
    client.post("/v1/producers/all/resume", json=WORK, headers=headers)


def _about(seconds: int, minutes: int) -> bool:
    """An ends_in the API said is a pause of so many minutes, just made."""
    return (minutes - 1) * 60 < seconds <= minutes * 60


def _rows(env) -> list[tuple]:
    """The work pauses stored: each target, whether it has an end, and whether it's part of Pause all's."""
    engine = create_engine(env[5])
    try:
        with engine.connect() as c:
            return [tuple(r) for r in c.execute(text(
                "SELECT target, paused_until IS NOT NULL, of_all FROM producer_pauses"
                " WHERE scope = 'work' ORDER BY target"))]
    finally:
        engine.dispose()


def _scan_columns(env, library_id: str) -> tuple:
    """A library's Scans pause as stored: paused, with an end, part of Pause all's."""
    engine = create_engine(env[5])
    try:
        with engine.connect() as c:
            return tuple(c.execute(text(
                "SELECT scans_paused_at IS NOT NULL, scans_paused_until IS NOT NULL, scans_paused_of_all"
                " FROM libraries WHERE library_id = :i"), {"i": library_id}).one())
    finally:
        engine.dispose()


def _paused(q: dict) -> tuple[list[str], list[str]]:
    """The switches and libraries a queue read says are paused."""
    return ([s["target"] for s in q["switches"] if s["paused"]],
            [lib["library_id"] for lib in q["libraries"] if lib["paused"]])


def test_a_switch_paused_for_a_while_resumes_by_itself_everywhere(env, later, resumed):
    from src.server.scheduler.service import _on_hold_in_database

    client, headers, *_ = env
    assert client.post(f"/v1/producers/{DESCRIBE}/pause", json=_for(30), headers=headers).status_code == 204
    sw = _switches(env)[DESCRIBE]
    assert sw["paused"] is True and _about(sw["ends_in"], 30)
    assert abs(_producers(env)[DESCRIBE]["ends_in"] - sw["ends_in"]) <= 2
    q = _queue(env)
    assert q["state"] == "partly" and q["paused_all"] is False and q["ends_in"] == 0  # Pause all isn't on
    assert _switches(env)[CAPTURE]["ends_in"] == 0  # running
    assert DESCRIBE in _on_hold_in_database(env[4]).work

    later(29)
    sw = _switches(env)[DESCRIBE]
    assert sw["paused"] is True and 0 < sw["ends_in"] <= 60
    later(2)
    sw = _switches(env)[DESCRIBE]
    assert sw["paused"] is False and sw["paused_at"] is None and sw["ends_in"] == 0
    assert _producers(env)[DESCRIBE]["paused"] is False and _producers(env)[DESCRIBE]["ends_in"] == 0
    assert _queue(env)["state"] == "running"
    assert _on_hold_in_database(env[4]).work == {}
    # Nothing ran at the end: the row stays until the next pause or resume, which drops it first.
    assert _rows(env) == [(DESCRIBE, True, False)]
    assert client.post("/v1/producers/upkeep/pause", json=UNTIL_RESUMED, headers=headers).status_code == 204
    assert _rows(env) == [("upkeep", False, False)]


def test_pausing_again_takes_the_latest_choice_and_keeps_who_and_when(env, resumed):
    """As in Google Drive: until resumed, then for 2 hours, then for 30
    minutes, then until resumed again, each without resuming first."""
    client, headers, *_ = env
    a = _library(env, "LatestChoice")[2]

    def latest_choice_wins(post: Callable[[int], None], read: Callable[[], tuple]) -> None:
        post(FOREVER)
        at, left = read()
        assert at and left == FOREVER
        for minutes in (120, 30):  # a shorter one too
            post(minutes)
            assert read()[0] == at and _about(read()[1], minutes)
        post(FOREVER)
        assert read() == (at, FOREVER)

    def switch(minutes):
        r = client.post(f"/v1/producers/{DESCRIBE}/pause", json=_for(minutes), headers=headers)
        assert r.status_code == 204, r.text

    def everything(minutes):
        r = client.post("/v1/producers/all/pause", json=_for(minutes), headers=headers)
        assert r.status_code == 204, r.text

    def scans(minutes):
        r = client.post(PAUSE, json={"library_ids": [a], "minutes": minutes}, headers=headers)
        assert r.status_code == 204, r.text

    def all_read() -> tuple:
        q = _queue(env)
        sw = {s["target"]: s for s in q["switches"]}
        assert q["paused_all"] is True and sw[CAPTURE]["ends_in"] == q["ends_in"]
        return sw[CAPTURE]["paused_at"], q["ends_in"]

    latest_choice_wins(switch, lambda: (_switches(env)[DESCRIBE]["paused_at"], _switches(env)[DESCRIBE]["ends_in"]))
    latest_choice_wins(everything, all_read)
    assert client.post("/v1/producers/all/resume", json=WORK, headers=headers).status_code == 204
    latest_choice_wins(scans, lambda: (_row(env, a)["paused_at"], _row(env, a)["ends_in"]))


def test_how_long_is_always_said_a_minute_to_a_week_or_forever(env, resumed):
    """Never inferred from a missing value, and no flag beside the number
    (Robert, Dec 21: "if forever==true" bugs). 0 isn't "don't wait": to not
    wait, resume."""
    from src.server.scheduler.service import _on_hold_in_database

    client, headers, *_ = env
    a = _library(env, "HowLong")[2]
    pauses = ((f"/v1/producers/{DESCRIBE}/pause", WORK), ("/v1/producers/all/pause", WORK),
              (PAUSE, {"library_ids": [a]}))
    for path, body in pauses:
        r = client.post(path, json=body, headers=headers)
        assert r.status_code == 422 and r.json()["error"]["code"] == "minutes_required", (path, r.text)
        assert str(FOREVER) in r.json()["error"]["message"]
        # A whole number only: true is no number (and never "forever"), nor "60" or 60.0.
        for minutes in (0, -5, 7 * 24 * 60 + 1, FOREVER - 1, FOREVER + 1, 1.5, "soon", None, True, False, "60", 60.0):
            r = client.post(path, json={**body, "minutes": minutes}, headers=headers)
            assert r.status_code == 422, (path, minutes, r.text)
        r = client.post(path, json={**body, "minutes": 0}, headers=headers)
        assert r.json()["error"]["message"] == (
            f"minutes: 1 to {7 * 24 * 60} for a while, or {FOREVER} until someone resumes it"), r.text
    # A redo is stopped until someone resumes it: it takes no minutes, FOREVER either.
    for minutes in (30, FOREVER):
        r = client.post(f"/v1/producers/{DESCRIBE}/pause", json={"scope": "redo", "minutes": minutes}, headers=headers)
        assert r.status_code == 422, r.text
    held = _on_hold_in_database(env[4])
    assert held.work == {} and DESCRIBE not in held.redo and not held.everything
    assert _row(env, a)["paused"] is False

    for minutes in (1, 7 * 24 * 60):  # the shortest and the longest
        assert client.post(f"/v1/producers/{DESCRIBE}/pause", json=_for(minutes), headers=headers).status_code == 204
        assert _about(_switches(env)[DESCRIBE]["ends_in"], minutes)
    assert client.post(f"/v1/producers/{DESCRIBE}/pause", json=UNTIL_RESUMED, headers=headers).status_code == 204
    assert _switches(env)[DESCRIBE]["ends_in"] == FOREVER

    # Resuming resumes now: minutes there is refused, never ignored.
    assert client.post(PAUSE, json={"library_ids": [a], "minutes": FOREVER}, headers=headers).status_code == 204
    for path, body in ((f"/v1/producers/{DESCRIBE}/resume", WORK), ("/v1/producers/all/resume", WORK),
                       ("/v1/libraries/scans/resume", {"library_ids": [a]})):
        for minutes in (60, FOREVER):
            r = client.post(path, json={**body, "minutes": minutes}, headers=headers)
            assert r.status_code == 422 and "resuming takes none" in r.json()["error"]["message"], (path, r.text)
    assert _switches(env)[DESCRIBE]["ends_in"] == FOREVER and _row(env, a)["paused"] is True


def test_pause_all_for_a_while_leaves_what_was_paused_on_its_own(env, later, resumed):
    from src.server.scheduler.service import _on_hold_in_database

    client, headers, *_ = env
    a = _library(env, "OwnScansPause")[2]
    b = _library(env, "UnderPauseAll")[2]
    assert client.post("/v1/producers/upkeep/pause", json=UNTIL_RESUMED, headers=headers).status_code == 204
    assert client.post(PAUSE, json={"library_ids": [a], "minutes": 10}, headers=headers).status_code == 204
    assert client.post(f"/v1/producers/{CAPTURE}/pause", json=_for(10), headers=headers).status_code == 204
    assert client.post(f"/v1/producers/{PROXY}/pause", json=_for(90), headers=headers).status_code == 204
    assert client.post("/v1/producers/all/pause", json=_for(60), headers=headers).status_code == 204
    q = _queue(env)
    assert q["state"] == "paused" and q["paused_all"] is True and _about(q["ends_in"], 60)
    sw = {s["target"]: s for s in q["switches"]}
    assert sw["upkeep"]["ends_in"] == FOREVER  # its own pause: until someone resumes it
    assert _about(sw[PROXY]["ends_in"], 90)  # its own, which ends later
    assert sw[DESCRIBE]["ends_in"] == q["ends_in"]
    # Its own ends sooner, but Pause all holds it until its end: that's when it resumes (Gemini).
    assert sw[CAPTURE]["ends_in"] == q["ends_in"]
    assert abs(_producers(env)[CAPTURE]["ends_in"] - q["ends_in"]) <= 2
    libs = {lib["library_id"]: lib for lib in q["libraries"]}
    assert libs[a]["ends_in"] == libs[b]["ends_in"] == q["ends_in"]
    assert _scan_columns(env, a) == (True, True, False)  # its own end is kept, for if Pause all is split

    later(11)  # a's and capture's own pauses have ended: Pause all still covers them
    q = _queue(env)
    libs = {lib["library_id"]: lib for lib in q["libraries"]}
    sw = {s["target"]: s for s in q["switches"]}
    assert libs[a]["paused"] is True and libs[a]["ends_in"] == q["ends_in"]
    assert sw[CAPTURE]["paused"] is True and sw[CAPTURE]["ends_in"] == q["ends_in"]

    later(50)  # Pause all has ended: what was paused on its own, until later, stays paused
    q = _queue(env)
    assert q["paused_all"] is False and q["ends_in"] == 0 and q["state"] == "partly"
    assert set(_paused(q)[0]) == {"upkeep", PROXY} and _paused(q)[1] == []
    assert set(_on_hold_in_database(env[4]).work) == {"upkeep", PROXY}
    later(30)
    assert _paused(_queue(env)) == (["upkeep"], [])


def test_resuming_part_of_pause_all_for_a_while_keeps_its_end_for_the_rest(env, later, resumed):
    """Pause all for an hour, then one switch resumed: the rest stay paused
    until the hour is up, not until someone resumes them. Pause all again
    takes them back, so its new end is theirs too."""
    client, headers, *_ = env
    b = _library(env, "PartOfPauseAll")[2]
    assert client.post("/v1/producers/upkeep/pause", json=UNTIL_RESUMED, headers=headers).status_code == 204
    assert client.post("/v1/producers/all/pause", json=_for(60), headers=headers).status_code == 204
    left = _queue(env)["ends_in"]
    assert client.post(f"/v1/producers/{DESCRIBE}/resume", json=WORK, headers=headers).status_code == 204
    q = _queue(env)
    sw = {s["target"]: s for s in q["switches"]}
    assert q["paused_all"] is False and q["ends_in"] == 0 and q["state"] == "partly"
    assert sw[DESCRIBE]["paused"] is False and sw[DESCRIBE]["ends_in"] == 0
    assert abs(sw[CAPTURE]["ends_in"] - left) <= 2 and sw["upkeep"]["ends_in"] == FOREVER
    assert abs(_row(env, b)["ends_in"] - left) <= 2
    assert _scan_columns(env, b) == (True, True, True)

    assert client.post("/v1/producers/all/pause", json=_for(30), headers=headers).status_code == 204
    q = _queue(env)
    sw = {s["target"]: s for s in q["switches"]}
    libs = {lib["library_id"]: lib for lib in q["libraries"]}
    assert q["paused_all"] is True and _about(q["ends_in"], 30)
    assert sw[CAPTURE]["ends_in"] == sw[DESCRIBE]["ends_in"] == libs[b]["ends_in"] == q["ends_in"]
    assert sw["upkeep"]["ends_in"] == FOREVER
    assert _rows(env) == [("all", True, False), ("upkeep", False, False)]  # one pause, one end
    assert _scan_columns(env, b) == (False, False, False)

    # Split again, and the end comes: every part resumes at once; upkeep's own stays.
    assert client.post(f"/v1/producers/{DESCRIBE}/resume", json=WORK, headers=headers).status_code == 204
    later(31)
    assert _paused(_queue(env)) == (["upkeep"], [])


def test_splitting_pause_all_keeps_the_end_every_read_said(env, later, resumed):
    """Its own 10 minutes under Pause all for an hour reads the hour (the
    later end). Resuming another part splits Pause all: it keeps the hour, as
    every read said just before, so a reader device told the hour isn't
    proved wrong, and it is Pause all's from then on; one whose own end is
    later keeps its own (Gemini asked; Claude: settle it with a test)."""
    client, headers, *_ = env
    c = _library(env, "OwnTenMinutes")[2]
    assert client.post(f"/v1/producers/{PROXY}/pause", json=_for(10), headers=headers).status_code == 204
    assert client.post(f"/v1/producers/{CAPTURE}/pause", json=_for(90), headers=headers).status_code == 204
    assert client.post(PAUSE, json={"library_ids": [c], "minutes": 10}, headers=headers).status_code == 204
    assert client.post("/v1/producers/all/pause", json=_for(60), headers=headers).status_code == 204
    q = _queue(env)
    left = q["ends_in"]
    sw = {s["target"]: s for s in q["switches"]}
    assert sw[PROXY]["ends_in"] == left and _about(sw[CAPTURE]["ends_in"], 90)

    assert client.post(f"/v1/producers/{DESCRIBE}/resume", json=WORK, headers=headers).status_code == 204
    q = _queue(env)
    sw = {s["target"]: s for s in q["switches"]}
    assert q["paused_all"] is False and sw[DESCRIBE]["paused"] is False
    assert abs(sw[PROXY]["ends_in"] - left) <= 2  # not back to its own 10 minutes
    assert _about(sw[CAPTURE]["ends_in"], 90)  # its own, later: kept
    assert abs(_row(env, c)["ends_in"] - left) <= 2
    rows = {target: (has_end, of_all) for target, has_end, of_all in _rows(env)}
    assert rows[PROXY] == (True, True) and rows[CAPTURE] == (True, False)
    assert _scan_columns(env, c) == (True, True, True)

    later(11)  # past their own 10 minutes: still paused, as they were told
    q = _queue(env)
    sw = {s["target"]: s for s in q["switches"]}
    assert sw[PROXY]["paused"] is True and _row(env, c)["paused"] is True
    later(50)  # the hour is up: what ends later, its own, stays
    assert _paused(_queue(env)) == ([CAPTURE], [])


def test_a_librarys_scans_paused_for_a_while_are_scanned_again_by_themselves(env, later, resumed):
    client, headers, *_ = env
    a = _library(env, "ScannedAgain")[2]
    other = _library(env, "SomeOther")[2]
    assert client.post(PAUSE, json={"library_ids": [a], "minutes": 5}, headers=headers).status_code == 204
    assert _listed(env, a)["scans_paused"] is True
    r = client.post(f"/v1/libraries/{a}/scans", json=START, headers=headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "scans_paused", r.text

    later(6)
    assert _listed(env, a)["scans_paused"] is False and _row(env, a)["paused"] is False
    r = client.post(f"/v1/libraries/{a}/scans", json=START, headers=headers)
    assert r.status_code == 200, r.text
    client.delete(f"/v1/scans/{r.json()['scan_id']}", headers=headers)
    assert _scan_columns(env, a) == (True, True, False)  # nothing ran at the end
    assert client.post(PAUSE, json={"library_ids": [other], "minutes": FOREVER}, headers=headers).status_code == 204
    assert _scan_columns(env, a) == (False, False, False)  # the next pause dropped it


def test_a_reader_is_told_how_long_each_pause_has_left(env, later, resumed):
    """reader-changes says each paused work's one number (ends_in): an end
    passing moves no mark, so the reader counts down by its own clock."""
    client, headers, library_id, *_ = env

    def changes() -> dict:
        r = client.get(f"/v1/libraries/{library_id}/reader-changes", params={"since": 0}, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    assert client.post(f"/v1/producers/{PROXY}/pause", json=_for(10), headers=headers).status_code == 204
    told = changes()
    assert told["paused"]["work"] == [PROXY] and _about(told["paused"]["ends_in"][PROXY], 10)
    assert client.post(f"/v1/producers/{PROXY}/pause", json=UNTIL_RESUMED, headers=headers).status_code == 204
    told = changes()
    assert told["paused"]["work"] == [PROXY] and told["paused"]["ends_in"] == {PROXY: FOREVER}
    assert client.post(f"/v1/producers/{PROXY}/pause", json=_for(10), headers=headers).status_code == 204
    mark = changes()["mark"]
    later(11)
    told = changes()
    assert told["paused"] == {"work": [], "remakes": [], "ends_in": {}} and told["mark"] == mark

    # Its own for 10 minutes, Pause all for an hour: the reader is told the hour, never the 10
    # minutes, or it would start the work while Pause all still holds it (Gemini).
    assert client.post(f"/v1/producers/{PROXY}/pause", json=_for(10), headers=headers).status_code == 204
    assert client.post("/v1/producers/all/pause", json=_for(60), headers=headers).status_code == 204
    told = changes()
    assert PROXY in told["paused"]["work"] and _about(told["paused"]["ends_in"][PROXY], 60)
    later(11)
    told = changes()
    assert PROXY in told["paused"]["work"] and _about(told["paused"]["ends_in"][PROXY], 49)


def test_upkeep_paused_for_a_while_runs_again_by_itself(env, later, resumed):
    """The trash purge, file cleanup and spreading face names ask
    lineage.upkeep_paused, not pauses(): it must see the end too, or they'd
    stay paused for good with every screen saying "Running" (Claude)."""
    from src.server.database import get_tenant_session
    from src.server.repository import lineage

    def paused() -> bool:
        with get_tenant_session(env[4]) as session:
            return lineage.upkeep_paused(session)

    client, headers, *_ = env
    assert client.post("/v1/producers/upkeep/pause", json=_for(1), headers=headers).status_code == 204
    assert paused() is True
    later(2)
    assert paused() is False and _switches(env)["upkeep"]["paused"] is False
    assert client.post("/v1/producers/all/pause", json=_for(1), headers=headers).status_code == 204
    assert paused() is True
    later(2)
    assert paused() is False
    assert client.post("/v1/producers/upkeep/pause", json=UNTIL_RESUMED, headers=headers).status_code == 204
    later(60 * 24 * 365)
    assert paused() is True
