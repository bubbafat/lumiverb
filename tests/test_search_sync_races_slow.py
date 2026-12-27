# ruff: noqa: F811 — pytest fixtures are named as parameters
"""What the search sync sweep marks synced and writes: never a clip something wrote since the sweep read it.

A description, OCR or note saved while the sweep has the clip in hand (after
it read the clip, before it marked or wrote it) isn't in the row the sweep
built, so the sweep leaves the clip alone: it marks and writes a clip only
if its row is as it read it (src/server/search/sync.py, xmin) and nothing
holds it, marking first, and holding the clip from then until it commits.
A save that wrote its own row keeps it; one that didn't stays stale, and
the next sweep writes it. The sweep never waits for a clip: one a save
holds is passed by. A scene described again is found by its new words at
once: its words are computed with its row.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import text

from tests.derived import describer
from tests.machine_lineage import made
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_lineage_api import _db, _ingest_with, _sha
from tests.test_reconciler import _library

WORD = "quillfeather"  # what the write meanwhile says, and nothing else does


def _sweep(session) -> dict:
    from src.server.search.sync import run_search_sync_sweep

    return run_search_sync_sweep(session)


def _sweep_while(session, clip: str, meanwhile) -> list[dict]:
    """Run the sweep; `meanwhile` happens once the sweep has read the clip
    and built its row, before it marks or writes any. Returns the rows the
    sweep itself wrote."""
    from src.server.search import sync

    real_row, real_put = sync.search_row, sync.put_search_rows
    fired: list[int] = []
    written: list[dict] = []

    def row(asset, *args, **kwargs):
        built = real_row(asset, *args, **kwargs)
        if asset.asset_id == clip and not fired:
            fired.append(1)
            meanwhile()
        return built

    def put(its_session, rows):
        if its_session is session:
            written.extend(rows)
        real_put(its_session, rows)

    with patch.object(sync, "search_row", row), patch.object(sync, "put_search_rows", put):
        _sweep(session)
    assert fired, "the sweep never read the clip"
    return written


def _committed(env, write):
    """`write(session)`, committed in a transaction of its own."""
    def do() -> None:
        with _db(env) as other:
            write(other)
            other.commit()
    return do


def _stale(session, asset_id: str) -> bool:
    from src.server.search.sync import STALE_SEARCH

    return bool(session.execute(
        text(f"SELECT count(*) FROM active_assets a WHERE a.asset_id = :a AND {STALE_SEARCH}"),
        {"a": asset_id}).scalar())


def _row(session, asset_id: str) -> str | None:
    """The clip's search row, its text columns together (None: it has none)."""
    return session.execute(
        text("SELECT concat_ws(' | ', described, note, ocr_text, transcript_text, path_words)"
             " FROM asset_search WHERE asset_id = :a"), {"a": asset_id}).scalar()


def _found(lib, words: str) -> dict[str, dict]:
    """What a search of the library finds: {asset_id: its search context}."""
    client, headers, library_id, *_ = lib
    r = client.get("/v1/query", params=[("f", f"library:{library_id}"), ("f", f"query:{words}")], headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["search_source"] == "postgres"
    return {i["asset_id"]: i["search_context"] for i in r.json()["items"]}


def _save(other, write: str, clip: str) -> None:
    """A write as the API saves it: a vision or OCR save whose inline sync
    failed (the real repositories, so their own clock and locking), or a
    note (PUT /note clears the sync time)."""
    from src.server.repository.assets import AssetMetadataRepository, AssetOcrRepository

    if write == "description":
        AssetMetadataRepository(other).upsert(clip, "m", "1", {"description": f"a {WORD}", "tags": []})
    elif write == "ocr":
        AssetOcrRepository(other).upsert(clip, WORD.upper(), "m")
    else:
        other.execute(text("UPDATE assets SET note = :n, search_synced_at = NULL WHERE asset_id = :a"),
                      {"n": f"ask about the {WORD}", "a": clip})


def _saved(lib, save: str, clip: str) -> None:
    """A save through the API, all of it: saved, written to search and marked."""
    client, headers, *_ = lib
    if save == "note":
        r = client.put(f"/v1/assets/{clip}/note", json={"text": f"ask about the {WORD}"}, headers=headers)
    elif save == "description":
        r = client.post("/v1/assets/batch-vision", headers=headers, json={
            "items": [{"asset_id": clip, "model_id": "m", "description": f"a {WORD}", "tags": []}],
            "lineage": made(describer(client, clip, headers))})
    elif save == "read text":
        r = client.post("/v1/assets/batch-ocr", headers=headers, json={
            "items": [{"asset_id": clip, "ocr_text": WORD.upper()}], "model_id": "m",
            "lineage": made("lumiverb.image.text")})
    else:
        r = client.patch(f"/v1/assets/{clip}/corrections", json={"description": f"a {WORD}"}, headers=headers)
    assert r.status_code == 200, r.text


def _until_one_waits(env, seconds: float = 30.0) -> bool:
    """Whether a connection to the account's database (this module's own:
    nothing else uses it) came to wait for a lock within `seconds`."""
    deadline = time.monotonic() + seconds
    with _db(env) as watch:
        while time.monotonic() < deadline:
            waiting = watch.execute(text("SELECT count(*) FROM pg_stat_activity"
                                         " WHERE datname = current_database() AND wait_event_type = 'Lock'")).scalar()
            watch.rollback()  # the next look is a new one
            if waiting:
                return True
            time.sleep(0.02)
    return False


@contextmanager
def _a_wait_fails_the_sweep(session):
    """The sweep on `session` gives up any wait for a lock after 3 seconds
    (its batch fails, and says so), so a test of what it must never wait
    for fails rather than hangs. The session's one connection keeps the
    setting from one transaction to the next."""
    session.execute(text("SET lock_timeout = '3s'"))
    session.commit()
    try:
        yield
    finally:
        session.rollback()
        session.execute(text("RESET lock_timeout"))
        session.commit()


def _only_this_clip_stale(session, clip: str) -> None:
    session.execute(text("UPDATE assets SET search_synced_at = now()"))
    session.execute(text("UPDATE assets SET search_synced_at = NULL WHERE asset_id = :a"), {"a": clip})
    session.commit()


def _next_sweep_writes_it(lib, session, clip: str) -> None:
    """What the sweep left stale, the next one writes, and search finds."""
    session.rollback()  # a new snapshot: what's committed now
    _sweep(session)
    assert not _stale(session, clip)
    assert WORD in _row(session, clip).lower()
    assert clip in _found(lib, WORD)


@pytest.mark.slow
@pytest.mark.parametrize("write", ["description", "ocr", "note"])
def test_a_write_during_the_sweep_stays_stale(env, write):
    lib = _library(env, f"SweepRace-{write}")
    clip = _ingest_with(lib, f"{write}.jpg", _sha(), None)
    with _db(env) as s:
        _only_this_clip_stale(s, clip)

        written = _sweep_while(s, clip, _committed(env, lambda other: _save(other, write, clip)))
        assert clip not in [r["asset_id"] for r in written], "the sweep wrote a row it built before the write"
        assert WORD not in (_row(s, clip) or "").lower(), "the sweep read the clip before the write"
        assert clip not in _found(lib, WORD)
        assert _stale(s, clip), "the sweep marked synced a write it never wrote to search"

        _next_sweep_writes_it(lib, s, clip)


@pytest.mark.slow
@pytest.mark.parametrize("save", ["note", "description", "read text", "correction"])
def test_words_saved_while_the_sweep_has_the_clip_are_what_search_keeps(env, save):
    """A whole save lands while the sweep has the clip's older row in hand:
    the save wrote its own row and marked the clip, so nothing would ever
    write it again. The sweep leaves the clip to it, now and on later sweeps."""
    lib = _library(env, f"SweepSave-{save}")
    clip = _ingest_with(lib, f"{save.replace(' ', '-')}.jpg", _sha(), None)
    with _db(env) as s:
        _only_this_clip_stale(s, clip)

        written = _sweep_while(s, clip, lambda: _saved(lib, save, clip))
        for sweeps_since in ("none", "one more"):
            s.rollback()  # a new snapshot: what's committed now
            assert WORD in _row(s, clip).lower(), f"search lost the {save} ({sweeps_since} since)"
            assert clip in _found(lib, WORD)
            assert not _stale(s, clip)
            assert _sweep(s)["failed"] == 0
        assert clip not in [r["asset_id"] for r in written], "the sweep wrote a row it built before the save"


@pytest.mark.slow
def test_the_sweep_passes_by_a_clip_a_save_holds_and_writes_the_rest(env):
    """A save of two clips has written the second and not yet the first
    when the sweep comes to both. The sweep never waits for a clip: it
    writes the one that's free and passes the other by, so the save, which
    needs that one next, isn't waiting for the sweep while the sweep waits
    for it. What the save wrote, the next sweep writes."""
    lib = _library(env, "SweepPasses")
    first, second = (_ingest_with(lib, f"passes-{n}.jpg", _sha(), None) for n in (1, 2))
    with _db(env) as s, _db(env) as other:
        _only_this_clip_stale(s, first)
        s.execute(text("UPDATE assets SET search_synced_at = NULL WHERE asset_id = :a"), {"a": second})
        s.commit()

        _save(other, "note", second)  # it has the second clip from here
        with _a_wait_fails_the_sweep(s):
            result = _sweep(s)
        assert result["failed"] == 0, result
        assert not _stale(s, first) and _row(s, first) is not None, "the free clip wasn't written"
        _save(other, "note", first)  # the sweep is done with it: no wait
        other.commit()

        s.rollback()  # a new snapshot: what's committed now
        assert _stale(s, first) and _stale(s, second)
        assert WORD not in (_row(s, second) or "").lower(), "the sweep wrote a clip it should have passed by"
        for clip in (first, second):
            _next_sweep_writes_it(lib, s, clip)


@pytest.mark.slow
def test_a_save_that_comes_while_the_sweep_holds_the_clip_waits_then_writes_over_it(env):
    """The sweep has marked the clip and is writing its row when a note is
    saved: the save waits for the sweep to commit, then writes the row as
    it is now. The sweep's older row never lands on it."""
    from src.server.search import sync

    lib = _library(env, "SweepHolds")
    clip = _ingest_with(lib, "holds.jpg", _sha(), None)
    real_put = sync.put_search_rows
    outcome: dict = {}

    def save() -> None:
        try:
            _saved(lib, "note", clip)
            outcome["saved"] = True
        except Exception as exc:  # noqa: BLE001 — said below
            outcome["error"] = repr(exc)

    saver = threading.Thread(target=save)
    with _db(env) as s:
        def put(session, rows):
            if session is s and not saver.ident and clip in [r["asset_id"] for r in rows]:
                saver.start()  # the sweep holds the clip: marked, its row not yet written
                outcome["the save waited"] = _until_one_waits(env)
            real_put(session, rows)

        _only_this_clip_stale(s, clip)
        with patch.object(sync, "put_search_rows", put):
            result = _sweep(s)
        saver.join(timeout=30)
        assert not saver.is_alive()
        assert outcome == {"the save waited": True, "saved": True}, outcome
        assert result["failed"] == 0, result
        for sweeps_since in ("none", "one more"):
            s.rollback()
            assert WORD in _row(s, clip).lower(), f"search lost the note ({sweeps_since} since)"
            assert clip in _found(lib, WORD)
            assert not _stale(s, clip)
            assert _sweep(s)["failed"] == 0


@pytest.mark.slow
def test_a_save_writing_its_row_holds_the_clip_so_the_sweep_passes_it_by(env):
    """A note is saved and its search row written, the clip not yet marked,
    when the sweep (which read the clip with the note) comes to mark it.
    The save holds the clip from before it wrote the row, so the sweep
    passes the clip by. Were the row all the save held, the sweep would
    take the clip and wait for the row, and the save, to mark the clip,
    for the sweep: each for the other."""
    from src.server.search import sync

    lib = _library(env, "SweepOrder")
    clip = _ingest_with(lib, "order.jpg", _sha(), None)
    real_put = sync.put_search_rows
    row_written = threading.Event()  # the save's, the clip not yet marked
    swept = threading.Event()
    outcome: dict = {}

    def save() -> None:
        try:
            _saved(lib, "note", clip)
            outcome["saved"] = True
        except Exception as exc:  # noqa: BLE001 — said below
            outcome["error"] = repr(exc)
        finally:
            row_written.set()

    saver = threading.Thread(target=save)
    with _db(env) as s:
        def put(session, rows):
            real_put(session, rows)
            if session is not s and not row_written.is_set():  # the save's
                row_written.set()
                outcome["the sweep was done first"] = swept.wait(timeout=30)

        _only_this_clip_stale(s, clip)
        with patch.object(sync, "put_search_rows", put), _a_wait_fails_the_sweep(s):
            saver.start()
            assert row_written.wait(timeout=30)
            result = _sweep(s)
            swept.set()
            saver.join(timeout=30)
        assert not saver.is_alive()
        assert outcome == {"the sweep was done first": True, "saved": True}, outcome
        assert result["failed"] == 0, result
        for sweeps_since in ("none", "one more"):
            s.rollback()
            assert WORD in _row(s, clip).lower(), f"search lost the note ({sweeps_since} since)"
            assert clip in _found(lib, WORD)
            assert not _stale(s, clip)
            assert _sweep(s)["failed"] == 0


@pytest.mark.slow
def test_a_save_s_search_row_has_the_description_saved_by_the_time_it_holds_the_clip(env):
    """A description is saved between a note's save and the note's write of
    the clip's search row. The write reads the clip's words once it holds
    the clip, so the row has the description; with the description as it
    was when the save began, the row would lack it and the clip be marked
    synced all the same, for good."""
    from src.server.search import sync

    client, headers, *_ = env
    lib = _library(env, "SaveReads")
    clip = _ingest_with(lib, "reads.jpg", _sha(), None)
    real = sync.try_sync_asset

    def described_then_synced(session, asset, *args):
        _committed(env, lambda other: _save(other, "description", clip))()
        return real(session, asset, *args)

    with patch.object(sync, "try_sync_asset", described_then_synced):
        r = client.put(f"/v1/assets/{clip}/note", json={"text": "remember this one"}, headers=headers)
    assert r.status_code == 200, r.text
    with _db(env) as s:
        row = _row(s, clip).lower()
        assert WORD in row and "remember" in row, row
        assert clip in _found(lib, WORD)
        assert not _stale(s, clip)


@pytest.mark.slow
@pytest.mark.parametrize("write", ["description", "ocr"])
def test_a_save_timed_before_the_sweep_began_and_committed_after_it_read_stays_stale(env, write):
    """A save takes its time, then commits: a sweep that begins in between
    and reads before the commit is later than the save's time, yet never saw
    it. Its time can't say it's newer; its row can (it's no longer as the
    sweep read it). The save's clock is put a minute back to open the gap,
    whatever the machine's speed or clocks."""
    from src.server.repository import assets

    lib = _library(env, f"SweepGap-{write}")
    clip = _ingest_with(lib, f"gap-{write}.jpg", _sha(), None)
    real_utcnow = assets.utcnow
    with _db(env) as s:
        _only_this_clip_stale(s, clip)

        def save_timed_earlier(other):
            with patch.object(assets, "utcnow", lambda: real_utcnow() - timedelta(minutes=1)):
                _save(other, write, clip)

        written = _sweep_while(s, clip, _committed(env, save_timed_earlier))
        assert clip not in [r["asset_id"] for r in written], "the sweep wrote a row it built before the save"
        assert WORD not in (_row(s, clip) or "").lower(), "the sweep read before the save"
        assert _stale(s, clip), "the sweep marked synced a save it never wrote to search"

        _next_sweep_writes_it(lib, s, clip)


@pytest.mark.slow
def test_a_scene_described_again_is_found_by_its_new_words_at_once(env):
    """No sync to wait for, and none to miss: a scene's words are its row's."""
    from src.server.repository.video import VideoSceneRepository

    lib = _library(env, "SceneRedo")
    vid = _ingest_with(lib, "w.mov", _sha(), None, media_type="video")
    scene_id = f"scn_{vid}_0"
    with _db(env) as s:
        s.execute(text("INSERT INTO video_scenes (scene_id, asset_id, scene_index, start_ms, end_ms, rep_frame_ms,"
                       " description, tags, created_at)"
                       " VALUES (:id, :a, 0, 4000, 9000, 6000, 'a marmot by the river', '[]',"
                       " now() - interval '1 hour')"),
                  {"id": scene_id, "a": vid})
        s.commit()
        assert _found(lib, "marmot")[vid]["hit_type"] == "scene"

        VideoSceneRepository(s).update_vision(scene_id, "m2", "1", "a pelican on a piling", ["bird"])
    hit = _found(lib, "pelican")[vid]
    assert (hit["hit_type"], hit["start_ms"], hit["end_ms"], hit["snippet"]) == ("scene", 4000, 9000,
                                                                                 "a pelican on a piling")
    assert vid in _found(lib, "bird"), "its tags are found too"
    assert vid not in _found(lib, "marmot"), "the old description is still found"


@pytest.mark.slow
def test_everything_again_writes_every_clips_row_synced_or_not(env):
    """POST /v1/upkeep/search-sync?force=true: every clip's row is written
    again, whatever its sync time says (a row lost, say, while marked synced)."""
    client, headers, *_ = env
    lib = _library(env, "EverythingAgain")
    clip = _ingest_with(lib, "zanzibar.jpg", _sha(), None)
    with _db(env) as s:
        _sweep(s)
        assert clip in _found(lib, "zanzibar")
        s.execute(text("DELETE FROM asset_search WHERE asset_id = :a"), {"a": clip})
        s.commit()
        assert not _stale(s, clip) and clip not in _found(lib, "zanzibar")

    r = client.post("/v1/upkeep/search-sync", params={"force": "true"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["synced"] >= 1 and r.json()["failed"] == 0
    assert clip in _found(lib, "zanzibar")


@pytest.mark.slow
def test_a_batch_that_fails_leaves_its_clips_for_the_next_sweep(env):
    from src.server.search import sync

    lib = _library(env, "SweepFails")
    clip = _ingest_with(lib, "kestrel.jpg", _sha(), None)
    with _db(env) as s:
        _only_this_clip_stale(s, clip)

        def broken(session, rows):
            raise RuntimeError("the write failed")

        with patch.object(sync, "put_search_rows", broken):
            result = _sweep(s)
        assert result["failed"] == 1 and result["synced"] == 0
        assert _stale(s, clip) and _row(s, clip) is None, "nothing marked that wasn't written"

        assert _sweep(s)["synced"] >= 1
        assert not _stale(s, clip) and "kestrel" in _row(s, clip)
    assert clip in _found(lib, "kestrel")
