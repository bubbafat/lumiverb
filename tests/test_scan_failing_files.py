# ruff: noqa: F811 — pytest fixtures are named as parameters
"""A file that keeps failing waits for its retry (Robert, Oct 13).

With a full scan of each library every 15 minutes, a broken file (a video
that won't decode) was read again and failed again, with a traceback in the
log, by every one of them on top of its own back-off: 96 tries a day. Now a
scan leaves a failing file to its retry: found, so never taken for missing,
but neither read nor uploaded, unless it changed since it failed (replaced,
say), when it's tried at once. Each file waits by its own clock, and one that
failed three times through its own doing is skipped (Robert, Dec 25).

The scheduler's scan pass with the real run_scan, as the scheduler runs
them, over a real folder against the real API, on the scheduler's clock.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from src.processing import scan as scan_module
from src.processing.machine import FILE_RETRY_MIN
from src.server.scheduler.scans import Failed, ScanState, scan_pass
from tests.producer_fakes import scheduler_client
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_scan_outcomes import HOUR, Lib, _ago, _image, _in_sight, _missing, _set_mtime

pytestmark = pytest.mark.slow

MIN = 60.0
T = 1000 * HOUR  # the scheduler's clock
RETRY_FIRST_SEC = FILE_RETRY_MIN * MIN


@pytest.fixture(scope="module")
def api(env):
    return scheduler_client(env[4])


@pytest.fixture(autouse=True)
def _cache_here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))


@pytest.fixture
def lib(env, tmp_path: Path) -> Lib:
    client, headers, *_ = env
    root = tmp_path / "library"
    root.mkdir()
    r = client.post("/v1/libraries", json={"name": f"Failing {uuid.uuid4().hex[:10]}", "root_path": str(root)},
                    headers=headers)
    assert r.status_code == 200, r.text
    return Lib(root, r.json())


@pytest.fixture
def read(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each file a scan reads: hashed, or its preview made."""
    names: list[str] = []
    real_sha, real_proxy = scan_module.content_hash, scan_module.PhotoProcesses.preview

    def sha(path):
        names.append(Path(path).name)
        return real_sha(path)

    def proxy(self, path, **kw):
        names.append(Path(path).name)
        return real_proxy(self, path, **kw)

    monkeypatch.setattr(scan_module, "content_hash", sha)
    monkeypatch.setattr("src.processing.scan.PhotoProcesses.preview", proxy)
    return names


def _broken(lib: Lib, rel: str, n: int) -> None:
    """A file no preview can be made of; n bytes long, written an hour ago."""
    path = lib.root / rel
    path.write_bytes(b"x" * n)
    _set_mtime(path, _ago(HOUR))


def _pass(api, lib: Lib, state: ScanState, read: list[str], minute: float) -> set[str]:
    """One look of the scheduler's at the library, a full scan due every 2
    minutes; the files it read."""
    read.clear()
    scan_pass(api, [lib.library], state, now=T + minute * MIN, full_scan_every=2 * MIN)
    return set(read)


def _failed(state: ScanState, lib: Lib) -> dict[str, Failed]:
    return state.failed[lib.id].files


def test_a_failing_file_waits_for_its_retry_unless_it_changed_and_is_never_taken_for_missing(env, api, lib, read):
    _image(lib, "a.png", 1)
    _image(lib, "b.png", 2)
    state = ScanState()
    assert _pass(api, lib, state, read, 0) == {"a.png", "b.png"}  # the first full scan
    a = _in_sight(env, lib)["a.png"]["asset_id"]

    # a.png's content is replaced by something no preview can be made of, and a broken new file arrives.
    _broken(lib, "a.png", 500)
    os.utime(lib.root / "a.png", (_ago(2 * HOUR), _ago(2 * HOUR)))
    _broken(lib, "broken.jpg", 700)
    assert _pass(api, lib, state, read, 2) == {"a.png", "broken.jpg"}  # a full scan: both fail
    due = T + 2 * MIN + RETRY_FIRST_SEC
    assert {p: f.due for p, f in _failed(state, lib).items()} == {"a.png": due, "broken.jpg": due}

    # Full scans before the retry is due leave them alone: neither read nor
    # uploaded, and a.png's clip stays in sight (its file is there).
    before = dict(_failed(state, lib))
    assert _pass(api, lib, state, read, 4) == set()
    assert _failed(state, lib) == before
    assert _in_sight(env, lib)["a.png"]["asset_id"] == a and _missing(env, lib) == {}

    # broken.jpg replaced (its size changes): the next full scan tries it at once, a.png still waits.
    _broken(lib, "broken.jpg", 900)
    assert _pass(api, lib, state, read, 6) == {"broken.jpg"}
    replaced = _failed(state, lib)["broken.jpg"]  # it failed again, another file: it starts over
    assert (replaced.due, replaced.tries) == (T + 6 * MIN + RETRY_FIRST_SEC, 1)
    assert _failed(state, lib)["a.png"] == before["a.png"]

    # Each is tried when its own retry is due.
    assert _pass(api, lib, state, read, 7) == {"a.png"}
    assert _pass(api, lib, state, read, 11) == {"broken.jpg"}
    assert {p: f.tries for p, f in _failed(state, lib).items()} == {"a.png": 2, "broken.jpg": 2}
    assert _in_sight(env, lib)["a.png"]["asset_id"] == a and _missing(env, lib) == {}
    assert "broken.jpg" not in _in_sight(env, lib)

    # Mended (a.png's old content back, broken.jpg a picture): the next scan
    # takes them in and the retry ends. a.png's clip is still its own (new
    # content would have been a new clip: test_scan_outcomes.py).
    _image(lib, "a.png", 1)
    _image(lib, "broken.jpg", 4)
    assert _pass(api, lib, state, read, 13) == {"a.png", "broken.jpg"}
    assert lib.id not in state.failed
    clips = _in_sight(env, lib)
    assert clips["a.png"]["asset_id"] == a and "broken.jpg" in clips and _missing(env, lib) == {}


def test_a_file_that_keeps_failing_is_skipped_until_its_content_changes(env, api, lib, read):
    _image(lib, "a.png", 1)
    _broken(lib, "broken.jpg", 700)
    state = ScanState()
    tried = [minute for minute in range(0, 120, 2) if "broken.jpg" in _pass(api, lib, state, read, minute)]
    assert len(tried) == 3
    broken = _failed(state, lib)["broken.jpg"]
    assert broken.skipped and broken.why.own and "broken.jpg" not in _in_sight(env, lib)
    assert "not in a known format" in broken.why.error
    assert str(lib.root) not in broken.why.error  # where it is on this machine is nobody's business

    # Touched (copied back, say): read once to see it's the same, and not again.
    _set_mtime(lib.root / "broken.jpg", _ago(3 * HOUR))
    read.clear()
    scan_pass(api, [lib.library], state, now=T + 200 * MIN, full_scan_every=2 * MIN)
    assert read == ["broken.jpg"] and _failed(state, lib)["broken.jpg"].tries == 3
    assert _pass(api, lib, state, read, 202) == set()

    # Asked for (Retry): once.
    read.clear()
    scan_pass(api, [lib.library], state, now=T + 203 * MIN, full_scan_every=2 * MIN, scan_now={lib.id})
    assert "broken.jpg" in read and _failed(state, lib)["broken.jpg"].skipped
    assert _pass(api, lib, state, read, 206) == set()

    # Mended: the same size as before or not, its content isn't, so the next scan takes it in.
    _image(lib, "broken.jpg", 4)
    assert "broken.jpg" in _pass(api, lib, state, read, 208)
    assert lib.id not in state.failed and "broken.jpg" in _in_sight(env, lib)


def test_a_good_copy_put_back_with_the_bad_ones_size_and_time_is_taken_in(env, api, lib, read):
    # A backup's restore keeps the time, and a damaged file is often the size of the good one.
    _image(lib, "a.png", 1)
    path, when = lib.root / "a.png", _ago(HOUR)
    good = path.read_bytes()
    path.write_bytes(b"x" * len(good))
    os.utime(path, (when, when))
    state = ScanState()
    for minute in range(0, 60, 2):
        _pass(api, lib, state, read, minute)
    assert _failed(state, lib)["a.png"].skipped
    path.write_bytes(good)
    os.utime(path, (when, when))
    assert _pass(api, lib, state, read, 62) == {"a.png"}
    assert lib.id not in state.failed and "a.png" in _in_sight(env, lib)


def test_a_file_whose_storage_fails_is_never_skipped(env, api, lib, read, monkeypatch):
    # The reader fails, and so does reading the file again to see whether it was the file: a share that dropped.
    _image(lib, "a.png", 1)
    away = OSError(5, "Input/output error")

    def gone(*_, **__):
        raise away

    monkeypatch.setattr("src.processing.proxy.photo_process._Process.preview", _raise_photo_error)
    monkeypatch.setattr(scan_module, "content_hash", gone)
    state = ScanState()
    for minute in range(0, 120, 2):
        scan_pass(api, [lib.library], state, now=T + minute * MIN, full_scan_every=2 * MIN)
    assert (_failed(state, lib)["a.png"].tries, _failed(state, lib)["a.png"].skipped) == (0, False)
    monkeypatch.undo()


def _raise_photo_error(self, path, **kw):
    from src.processing.proxy.photo_process import PhotoError

    raise PhotoError(f"unable to read {path}")


def test_a_failing_file_with_markup_in_its_path_fails_alone(env, api, lib, read):
    # Its failure is printed: "[/b]" read as a closing tag stopped the whole scan, every scan of the library.
    _image(lib, "a.png", 1)
    (lib.root / "x[").mkdir()
    _broken(lib, "x[/b].jpg", 500)
    state = ScanState()

    assert _pass(api, lib, state, read, 0) == {"a.png", "b].jpg"}

    assert set(_failed(state, lib)) == {"x[/b].jpg"}
    assert "a.png" in _in_sight(env, lib) and _missing(env, lib) == {}


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read any file")
def test_a_file_it_isnt_allowed_to_read_is_said_tried_at_each_scan_and_taken_in_once_readable(
        env, api, lib, read, caplog):
    # The demo server, 10-21: 27 of 62 copied files were readable by their owner alone, and nothing said so but
    # a traceback each in the log.
    from src.processing.scan import reader_named
    from src.server.scheduler.scans import unreadable_now

    _image(lib, "a.png", 1)
    _image(lib, "locked.png", 2)
    locked = lib.root / "locked.png"
    locked.chmod(0)
    state = ScanState()
    try:
        with caplog.at_level("WARNING"):
            _pass(api, lib, state, read, 0)
        assert state.unreadable[lib.id] == ["locked.png"]
        assert unreadable_now(state, [lib.id]) == [
            {"library_id": lib.id, "files": 1, "paths": ["locked.png"], "reader": reader_named()}]
        said = [r.getMessage() for r in caplog.records if "can't be read" in r.getMessage()]
        assert said == [f"scheduler: in {lib.library['name']}, 1 file(s) can't be read: {reader_named()} isn't "
                        "allowed to read locked.png. Make them readable and the next scan takes them in."], said
        assert "Traceback" not in caplog.text and "Failed to scan" not in caplog.text
        assert "a.png" in _in_sight(env, lib) and "locked.png" not in _in_sight(env, lib)

        # Not left for its retry, as a broken file is: the next full scan tries it again (it costs a refusal), and
        # it fails again, before its retry was due.
        failed = _failed(state, lib)["locked.png"]
        assert failed.why.seen is None and failed.due == T + RETRY_FIRST_SEC
        _pass(api, lib, state, read, 2)
        assert _failed(state, lib)["locked.png"].delay == 2 * RETRY_FIRST_SEC
        assert _failed(state, lib)["locked.png"].tries == 0
        assert state.unreadable[lib.id] == ["locked.png"]

        locked.chmod(0o644)  # made readable: its size and time are as they were
        assert "locked.png" in _pass(api, lib, state, read, 4)
        assert lib.id not in state.unreadable and unreadable_now(state, [lib.id]) == []
        assert "locked.png" in _in_sight(env, lib) and lib.id not in state.failed
    finally:
        locked.chmod(0o644)
