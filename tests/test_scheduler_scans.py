"""Scanning what changed, and each library in full every 15 minutes (ADR-016 phase 4).

The scheduler looks at each library every 30 seconds: it scans the folders
the storage machine reported changed (and each library in full every 15
minutes, unless set), then acknowledges what the scan saw. Libraries whose storage is asleep
aren't scanned; probing and rendering wait for them. (Moved from the
worker's tests: the scheduler took over its scanning.)
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from src.processing import roots
from src.processing import machine
from src.processing.machine import Machine
from src.processing.originals import Folder
from src.processing.scan import ScanStats
from src.server.scheduler import runners
from src.server.scheduler.dispatch import Job
from src.server.scheduler.scans import (
    Retry,
    ScanState,
    ServiceLock,
    load_state,
    save_state,
    saved_form,
    scan_pass,
    scan_scope,
)

MAC = "/Volumes/media-01"
HOUR = 3600.0
MIN = 60.0


# ---------------------------------------------------------------------------
# scan_scope
# ---------------------------------------------------------------------------


def _dirs(*names: str):
    return lambda rel: rel in names


@pytest.mark.fast
def test_a_changed_file_scans_its_folder() -> None:
    assert scan_scope(["Day 1/A001.mov"], _dirs("Day 1")) == "Day 1"


@pytest.mark.fast
def test_a_changed_folder_scans_itself() -> None:
    assert scan_scope(["Day 1/Cam A"], _dirs("Day 1", "Day 1/Cam A")) == "Day 1/Cam A"


@pytest.mark.fast
def test_changes_in_two_folders_scan_their_common_folder() -> None:
    # One scan, so a file moved between them is seen as a move.
    paths = ["Shoots/Day 1/A.mov", "Shoots/Day 2/B.mov"]
    assert scan_scope(paths, _dirs("Shoots", "Shoots/Day 1", "Shoots/Day 2")) == "Shoots"


@pytest.mark.fast
def test_a_removed_folder_scans_its_parent() -> None:
    assert scan_scope(["Shoots/Gone"], _dirs("Shoots")) == "Shoots"


@pytest.mark.fast
def test_a_change_at_the_top_scans_everything() -> None:
    assert scan_scope(["A.mov"], _dirs()) is None
    assert scan_scope(["", "Day 1/A.mov"], _dirs("Day 1")) is None


@pytest.mark.fast
def test_folders_only_share_whole_names() -> None:
    assert scan_scope(["Day 1/a.mov", "Day 10/b.mov"], _dirs("Day 1", "Day 10")) is None


# ---------------------------------------------------------------------------
# scan_pass
# ---------------------------------------------------------------------------


@dataclass
class FakeServer:
    libraries: list[dict]
    pending: dict[str, list[dict]] = field(default_factory=dict)
    truncated: set[str] = field(default_factory=set)
    acks: list[tuple[str, list[dict]]] = field(default_factory=list)

    def client(self) -> MagicMock:
        client = MagicMock()

        def get(url: str, **kw):
            resp = MagicMock()
            if url == "/v1/libraries":
                resp.json.return_value = self.libraries
            elif url.endswith("/changes"):
                lib = url.split("/")[3]
                resp.json.return_value = {"changes": self.pending.get(lib, []), "truncated": lib in self.truncated}
            else:
                raise AssertionError(url)
            return resp

        def post(url: str, **kw):
            if url.endswith("/changes/ack"):
                self.acks.append((url.split("/")[3], kw["json"]["changes"]))
            return MagicMock()

        client.get.side_effect = get
        client.post.side_effect = post
        return client


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setattr(Path, "home", lambda: h)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    return h


@pytest.fixture
def das(home: Path, tmp_path: Path) -> Path:
    mount = tmp_path / "mnt"
    (mount / "Footage" / "Day 1").mkdir(parents=True)
    (mount / "Footage" / "Day 1" / "A001.mov").write_bytes(b"x")
    machine.use(Machine(root_map={MAC: str(mount)}))
    return mount


LIB = {"library_id": "lib_1", "name": "Footage", "root_path": f"{MAC}/Footage"}
CHANGE = {"change_id": "chg_1", "rel_path": "Day 1/A001.mov", "reported_at": "2026-10-07T00:00:00Z", "version": 7}


def _pass(server: FakeServer, state: ScanState | None = None, *, now: float = 100 * HOUR, **kw):
    scan = kw.pop("scan", MagicMock(return_value=ScanStats()))
    state = state or ScanState(last_full_scan={"lib_1": now - 1})
    roots = scan_pass(server.client(), server.libraries, state, now=now, scan_fn=scan,
                      console=Console(quiet=True), **kw)
    return scan, state, {k: v is not None for k, v in roots.items()}


@pytest.mark.fast
def test_reported_changes_are_scanned_then_acknowledged(das: Path) -> None:
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    scan, _, reachable = _pass(server)
    [call] = scan.call_args_list
    assert call.kwargs["path_prefix"] == "Day 1"
    assert call.kwargs["allow_moves"] is True
    # When most of a library looks gone the server asks a person (ADR-016):
    # the scheduler never answers for them.
    assert call.kwargs["allow_mass_delete"] is False
    assert server.acks == [("lib_1", [{"change_id": "chg_1", "version": 7}])]
    assert reachable == {"lib_1": True}


@pytest.mark.fast
def test_the_server_asking_about_mass_missing_is_left_for_a_person(das: Path, caplog) -> None:
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    with caplog.at_level("WARNING", logger="src.server.scheduler.scans"):
        _pass(server, scan=MagicMock(return_value=ScanStats(mass_missing=90)))
    [warning] = [r for r in caplog.records if r.levelname == "WARNING"]
    assert "Footage" in warning.getMessage() and "90 clip(s)" in warning.getMessage()
    assert "lumiverb scan --library Footage --allow-mass-delete" in warning.getMessage()
    assert server.acks  # the rest of the scan is done; the next full scan asks again


@pytest.mark.fast
def test_where_each_librarys_storage_is_is_said_before_any_scan(das: Path) -> None:
    # Review round 2: probes and renders waited for the whole first pass (a
    # full scan of a big library) to learn where the storage is.
    seen: list[dict] = []
    scan = MagicMock(side_effect=lambda *a, **kw: (seen.append(dict(said)), ScanStats())[1])
    said: dict = {}
    server = FakeServer([LIB, {"library_id": "lib_2", "name": "Gone", "root_path": "/nowhere"}],
                        pending={"lib_1": [CHANGE]})
    _pass(server, scan=scan, on_roots=said.update)
    assert seen and seen[0] == {"lib_1": Folder(das / "Footage", "lib_1"), "lib_2": None}


@pytest.mark.fast
def test_storage_that_goes_away_during_an_earlier_librarys_scan_isnt_scanned(das: Path) -> None:
    # Review round 3: looked at once before the pass, a share that slept
    # during a long scan of another library was trusted (a stat with no
    # timeout on it could block the only scan slot).
    import shutil

    (das / "Stills" / "Day 2").mkdir(parents=True)
    (das / "Stills" / "Day 2" / "B.jpg").write_bytes(b"x")
    lib2 = {"library_id": "lib_2", "name": "Stills", "root_path": f"{MAC}/Stills"}

    def scan(client, library, **kw):
        if library["library_id"] == "lib_1":  # meanwhile lib_2's storage goes away
            shutil.rmtree(das / "Stills")
            (das / "Stills").mkdir()  # an unmounted mount point: an empty folder
        return ScanStats()

    said: list[dict] = []
    server = FakeServer([LIB, lib2], pending={"lib_1": [CHANGE], "lib_2": [
        {"change_id": "chg_2", "rel_path": "Day 2/B.jpg", "reported_at": "x", "version": 1}]})
    scan_mock = MagicMock(side_effect=scan)
    _, _, reachable = _pass(server, ScanState(last_full_scan={"lib_1": 100 * HOUR - 1, "lib_2": 100 * HOUR - 1}),
                            scan=scan_mock, on_roots=lambda roots: said.append(dict(roots)))
    assert [c.args[1]["library_id"] for c in scan_mock.call_args_list] == ["lib_1"]
    assert reachable == {"lib_1": True, "lib_2": False}
    assert said[0]["lib_2"] is not None and said[-1]["lib_2"] is None  # jobs hear it went
    # That one alone: the scheduler may have looked at the others since this pass did.
    assert said[-1] == {"lib_2": None}


@pytest.mark.fast
def test_a_folder_named_in_nfd_on_disk_is_scanned_itself(das: Path) -> None:
    import unicodedata

    zurich = unicodedata.normalize("NFC", "Zürich")
    (das / "Footage" / unicodedata.normalize("NFD", zurich) / "Cam A").mkdir(parents=True)
    server = FakeServer([LIB], pending={"lib_1": [{**CHANGE, "rel_path": f"{zurich}/Cam A"}]})
    scan, _, _ = _pass(server)
    assert scan.call_args.kwargs["path_prefix"] == f"{zurich}/Cam A"


@pytest.mark.fast
def test_a_changed_folder_that_cannot_be_checked_is_scanned_from_its_parent(das: Path,
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    # Its parent's scan covers it whether it's a folder or a file.
    import errno
    import os

    (das / "Footage" / "Day 1" / "Cam A").mkdir()
    real_stat = os.stat

    def stat(path, *args, **kwargs):
        if os.fspath(path).endswith("Cam A"):
            raise OSError(errno.EIO, "Input/output error", os.fspath(path))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    server = FakeServer([LIB], pending={"lib_1": [{**CHANGE, "rel_path": "Day 1/Cam A"}]})
    scan, _, _ = _pass(server)
    assert scan.call_args.kwargs["path_prefix"] == "Day 1"


@pytest.mark.fast
def test_nothing_reported_and_no_full_scan_due_means_no_scan(das: Path) -> None:
    scan, _, _ = _pass(FakeServer([LIB]))
    scan.assert_not_called()


@pytest.mark.fast
def test_a_full_scan_runs_when_due_and_is_remembered(das: Path) -> None:
    state = ScanState(last_full_scan={"lib_1": 0.0})
    scan, state, _ = _pass(FakeServer([LIB]), state, now=30 * HOUR, full_scan_every=24 * HOUR)
    assert scan.call_args.kwargs["path_prefix"] is None
    assert state.last_full_scan["lib_1"] == 30 * HOUR


class ScanningAccount:
    """What the scan job reads of an account (Account)."""

    def __init__(self, server: FakeServer) -> None:
        self.server = server
        self.client = server.client()
        self.scan_state = ScanState()
        self.machine = machine.current()
        self.scan_now: set[str] = set()
        self.scanning: str | None = None
        self.asked: set[str] = set()  # what the next check-in says was asked for (Scan now)
        self.to_send: dict[str, tuple[int, int]] = {}

    def check_in(self) -> None:
        self.scan_now, self.asked = self.asked, set()

    def to_upload(self, library_id: str, files: int, size: int) -> None:
        self.to_send[library_id] = (files, size)

    def reading(self) -> list[dict]:
        return list(self.server.libraries)

    def set_reachable(self, roots: dict) -> None:
        pass


@pytest.mark.fast
@pytest.mark.parametrize("setting,full_at", [
    (None, [0, 15, 30, 45]),  # unset: every 15 minutes
    ("40", [0, 40]),
])
def test_a_library_is_scanned_in_full_again_once_its_interval_has_passed_and_not_before(
        das: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str | None, full_at: list) -> None:
    # Robert, Oct 13: nothing reports changes on a Mac running the server, so
    # its full scans are how new files are found (once a day before). The
    # scan job as the scheduler runs it, with the scheduler's own settings.
    from src.server.scheduler.settings import read_settings

    monkeypatch.chdir(tmp_path)  # no .env or .env.local of this checkout's
    monkeypatch.setenv("LUMIVERB_ROOT_MAP", json.dumps({MAC: str(das)}))
    if setting is None:
        monkeypatch.delenv("LUMIVERB_FULL_SCAN_EVERY_MIN", raising=False)
    else:
        monkeypatch.setenv("LUMIVERB_FULL_SCAN_EVERY_MIN", setting)
    machine.use(read_settings().machine())
    prefixes: list = []
    monkeypatch.setattr("src.processing.scan.run_scan",
                        lambda client, library, **kw: (prefixes.append(kw["path_prefix"]), ScanStats())[1])
    acct = ScanningAccount(FakeServer([LIB]))
    scanned = []
    for minute in (0, 1, 14, 14.99, 15, 16, 29.99, 30, 39.99, 40, 44.99, 45):
        before = len(prefixes)
        runners.scan(acct, Job("t1", "scan", 1, ()), now=100 * HOUR + minute * MIN)
        if len(prefixes) > before:
            scanned.append(minute)
    assert scanned == full_at
    assert prefixes == [None] * len(full_at)  # each one the whole library


@pytest.mark.fast
def test_a_scan_asked_for_scans_the_whole_library_at_the_next_pass(
        das: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # ADR-018 phase 4: Scan now reaches the reader in its check-in; its next pass scans all of the library,
    # whenever its last full scan was, and the one after goes back to its interval.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LUMIVERB_ROOT_MAP", json.dumps({MAC: str(das)}))
    monkeypatch.delenv("LUMIVERB_FULL_SCAN_EVERY_MIN", raising=False)
    from src.server.scheduler.settings import read_settings

    machine.use(read_settings().machine())
    prefixes: list = []
    monkeypatch.setattr("src.processing.scan.run_scan",
                        lambda client, library, **kw: (prefixes.append(kw["path_prefix"]), ScanStats())[1])
    acct = ScanningAccount(FakeServer([LIB]))
    runners.scan(acct, Job("t1", "scan", 1, ()), now=100 * HOUR)
    assert prefixes == [None]  # its first full scan
    runners.scan(acct, Job("t1", "scan", 1, ()), now=100 * HOUR + 2 * MIN)
    assert prefixes == [None]  # not due again for 15 minutes
    acct.asked = {LIB["library_id"]}
    runners.scan(acct, Job("t1", "scan", 1, ()), now=100 * HOUR + 3 * MIN)
    assert prefixes == [None, None]
    runners.scan(acct, Job("t1", "scan", 1, ()), now=100 * HOUR + 4 * MIN)
    assert prefixes == [None, None]


@pytest.mark.fast
def test_the_first_pass_scans_every_library_in_full(das: Path) -> None:
    scan, _, _ = _pass(FakeServer([LIB]), ScanState())
    assert scan.call_args.kwargs["path_prefix"] is None


@pytest.mark.fast
def test_a_truncated_backlog_scans_everything(das: Path) -> None:
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]}, truncated={"lib_1"})
    scan, _, _ = _pass(server)
    assert scan.call_args.kwargs["path_prefix"] is None
    assert server.acks == [("lib_1", [{"change_id": "chg_1", "version": 7}])]


@pytest.mark.fast
def test_sleeping_storage_is_not_scanned_and_says_so(home: Path) -> None:
    machine.use(Machine(root_map={MAC: str(home / "not-mounted")}))
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    scan, _, reachable = _pass(server, ScanState())
    scan.assert_not_called()
    assert server.acks == []
    assert reachable == {"lib_1": False}


@pytest.mark.fast
def test_no_root_map_is_said_once_per_start(home: Path, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    """Review: a library out of reach with LUMIVERB_ROOT_MAP empty said only
    "isn't reachable" at INFO. The likely cause is said once."""
    import logging

    from src.server.scheduler import scans

    monkeypatch.setattr(scans, "_said_no_root_map", False)
    machine.use(Machine(root_map={}))
    with caplog.at_level(logging.INFO, logger="src.server.scheduler.scans"):
        _pass(FakeServer([LIB]), ScanState())
        _pass(FakeServer([LIB]), ScanState())
    said = [(r.levelno, r.getMessage()) for r in caplog.records]
    assert said.count((logging.WARNING, "scheduler: LUMIVERB_ROOT_MAP is empty; no library can be scanned")) == 1
    assert said.count((logging.INFO, "scheduler: Footage isn't reachable from here; not scanning it until it is")) == 2


@pytest.mark.fast
def test_a_library_whose_drive_is_away_is_logged_when_it_goes_and_when_its_back(das: Path, caplog) -> None:
    """It's looked for every 30 seconds: a drive unplugged for a day would be 2,880 lines."""
    state = ScanState(last_full_scan={"lib_1": 100 * HOUR - 1})
    away = das.with_name("unplugged")
    das.rename(away)
    with caplog.at_level("INFO", logger="src.server.scheduler.scans"):
        for _ in range(3):
            _pass(FakeServer([LIB]), state)
        assert [r.getMessage() for r in caplog.records] == [
            "scheduler: Footage isn't reachable from here; not scanning it until it is"]
        caplog.clear()
        away.rename(das)
        for _ in range(3):
            _pass(FakeServer([LIB]), state)
        assert [r.getMessage() for r in caplog.records] == ["scheduler: Footage is reachable again"]


@pytest.mark.fast
def test_a_root_map_that_doesnt_reach_says_nothing_of_it(home: Path, monkeypatch: pytest.MonkeyPatch,
                                                         caplog) -> None:
    from src.server.scheduler import scans

    monkeypatch.setattr(scans, "_said_no_root_map", False)
    machine.use(Machine(root_map={MAC: str(home / "not-mounted")}))
    _pass(FakeServer([LIB]), ScanState())
    assert "LUMIVERB_ROOT_MAP" not in caplog.text


@pytest.mark.fast
def test_an_empty_mount_point_is_never_scanned(home: Path, tmp_path: Path) -> None:
    # An unmounted share is an empty folder; scanning it would mark every
    # file missing.
    mount = tmp_path / "empty-mount"
    (mount / "Footage").mkdir(parents=True)
    machine.use(Machine(root_map={MAC: str(mount)}))
    scan, _, reachable = _pass(FakeServer([LIB]), ScanState())
    scan.assert_not_called()
    assert reachable == {"lib_1": False}


@pytest.mark.fast
def test_a_failed_scan_keeps_the_changes(das: Path) -> None:
    server = FakeServer([LIB, {**LIB, "library_id": "lib_2", "name": "Two"}],
                        pending={"lib_1": [CHANGE], "lib_2": [{**CHANGE, "change_id": "chg_2"}]})
    scan = MagicMock(side_effect=[RuntimeError("server hiccup"), ScanStats()])
    _pass(server, ScanState(last_full_scan={"lib_1": 99 * HOUR, "lib_2": 99 * HOUR}), scan=scan)
    assert [lib for lib, _ in server.acks] == ["lib_2"]


def _tried(server: FakeServer, state: ScanState, scan: MagicMock, *, start: float, seconds: int) -> list[int]:
    """The scheduler's 30-second looks over `seconds`: when (seconds from start) each one scanned."""
    tried = []
    for second in range(0, seconds, 30):
        before = scan.call_count
        _pass(server, state, now=start + second, scan=scan)
        if scan.call_count > before:
            tried.append(second)
    return tried


@pytest.mark.fast
def test_a_library_whose_scan_keeps_failing_waits_longer_each_time(das: Path) -> None:
    """Review, Oct 13: a scan that raised was tried again at every 30-second
    look, for as long as it failed. Now after a minute, then 2, 4 and so on
    up to half an hour; the reported changes wait meanwhile."""
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    scan = MagicMock(side_effect=RuntimeError("[unknown]: the API said 500\nTraceback ..."))
    state = ScanState(last_full_scan={"lib_1": 99 * HOUR})
    tried = _tried(server, state, scan, start=100 * HOUR, seconds=2 * 3600)
    assert [b - a for a, b in zip(tried, tried[1:], strict=False)] == [60, 120, 240, 480, 960, 1800, 1800]
    assert server.acks == []
    failing = state.failing["lib_1"]
    assert (failing.error, failing.since) == ("[unknown]: the API said 500", 100 * HOUR)
    assert failing.due == 100 * HOUR + tried[-1] + 1800


@pytest.mark.fast
def test_a_scan_that_works_again_clears_its_back_off(das: Path) -> None:
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    state = ScanState(last_full_scan={"lib_1": 99 * HOUR})
    scan = MagicMock(side_effect=[RuntimeError("down"), RuntimeError("down"), ScanStats(), RuntimeError("down")])
    tried = _tried(server, state, scan, start=100 * HOUR, seconds=240)
    assert tried[:3] == [0, 60, 180]  # failed, failed, then scanned
    assert server.acks == [("lib_1", [{"change_id": "chg_1", "version": 7}])]
    # Failing again starts over at a minute, not where the last run of failures left off.
    assert tried[3] == 210 and state.failing["lib_1"].delay == 60 and state.failing["lib_1"].since == 100 * HOUR + 210


@pytest.mark.fast
def test_one_librarys_back_off_doesnt_hold_up_another(das: Path) -> None:
    (das / "Stills").mkdir()
    (das / "Stills" / "B.jpg").write_bytes(b"x")
    lib2 = {"library_id": "lib_2", "name": "Stills", "root_path": f"{MAC}/Stills"}
    server = FakeServer([LIB, lib2], pending={"lib_1": [CHANGE], "lib_2": [{**CHANGE, "change_id": "chg_2"}]})

    def scan(client, library, **kw):
        if library["library_id"] == "lib_1":
            raise RuntimeError("down")
        return ScanStats()

    state = ScanState(last_full_scan={"lib_1": 99 * HOUR, "lib_2": 99 * HOUR})
    scan_mock = MagicMock(side_effect=scan)
    _pass(server, state, now=100 * HOUR, scan=scan_mock)
    _pass(server, state, now=100 * HOUR + 30, scan=scan_mock)
    assert [c.args[1]["library_id"] for c in scan_mock.call_args_list] == ["lib_1", "lib_2", "lib_2"]


@pytest.mark.fast
def test_a_libvips_too_old_to_use_is_each_librarys_scan_failing_and_the_status_still_reads(
        das: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """src/processing/libvips.py refuses a libvips older than 8.13, which comes in with the scan: the scheduler
    says it as each library's scan failing (Processing's Scans row, with why), backs off as for any other, and
    what its status says of the libraries (who reads them) never needs it."""
    from src.server.scheduler.scans import failing_now, unreadable_now
    from tests import old_libvips

    old_libvips.pretend(monkeypatch)
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    state = ScanState(last_full_scan={"lib_1": 99 * HOUR}, unreadable={"lib_1": ["locked.png"]})
    _pass(server, state, scan=None)  # the scheduler's own scan
    [failing] = failing_now(state, ["lib_1"])
    assert failing["error"].startswith("libvips 8.12 is too old: Lumiverb reads photos with libvips 8.13 or later")
    assert failing["error"].endswith("then restart Lumiverb."), "said whole"
    assert server.acks == [], "its changes wait"
    assert unreadable_now(state, ["lib_1"])[0]["reader"].endswith("user")


@pytest.mark.fast
def test_the_scheduler_says_which_libraries_scans_keep_failing() -> None:
    from src.server.scheduler.scans import Failing, failing_now

    state = ScanState(failing={"lib_1": Failing("the API said 500", 1_791_878_400.0, 120.0, 1_791_878_700.0),
                               "lib_other": Failing("x", 0.0, 60.0, 60.0)})
    assert failing_now(state, ["lib_1", "lib_2"]) == [{
        "library_id": "lib_1", "error": "the API said 500", "since": "2026-10-13T08:00:00+00:00",
        "next_try": "2026-10-13T08:05:00+00:00"}]
    assert failing_now(None, ["lib_1"]) == []


@pytest.mark.fast
def test_a_scan_that_lost_its_root_keeps_the_changes(das: Path) -> None:
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _pass(server, scan=MagicMock(return_value=ScanStats(root_unreachable=True)))
    assert server.acks == []


def _failing(*paths: str) -> MagicMock:
    return MagicMock(return_value=ScanStats(failed=len(paths), failed_paths=list(paths)))


@pytest.mark.fast
def test_a_file_that_fails_does_not_hold_up_the_changes(das: Path) -> None:
    # Kept, every new report would widen the scan toward the whole library,
    # retrying the bad file every minute. It gets its own retry instead.
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, scan=_failing("Day 1/A001.mov"))
    assert server.acks == [("lib_1", [{"change_id": "chg_1", "version": 7}])]
    assert state.retries["lib_1"].paths == {"Day 1/A001.mov"}


@pytest.mark.fast
def test_files_still_being_written_keep_the_changes(das: Path) -> None:
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _pass(server, scan=MagicMock(return_value=ScanStats(settling=1, settling_paths=["Day 1/A001.mov"])))
    assert server.acks == []


@pytest.mark.fast
def test_only_changes_covering_a_file_still_being_written_wait(das: Path) -> None:
    changes = [CHANGE, {**CHANGE, "change_id": "chg_2", "rel_path": "Day 1/A002.mov"},
               {**CHANGE, "change_id": "chg_3", "rel_path": "Day 1"}]
    server = FakeServer([LIB], pending={"lib_1": changes})
    _pass(server, scan=MagicMock(return_value=ScanStats(settling=1, settling_paths=["Day 1/A001.mov"])))
    assert server.acks == [("lib_1", [{"change_id": "chg_2", "version": 7}])]


# A file that always fails is retried with back-off, not every look.


@pytest.mark.fast
def test_a_failed_file_is_tried_again_with_back_off(das: Path) -> None:
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, now=t, scan=_failing("Day 1/A001.mov"))
    server.pending = {}
    tries = []
    for minute in range(1, 40):  # no full scan meanwhile (the next test has one)
        scan, state, _ = _pass(server, state, now=t + minute * MIN, scan=_failing("Day 1/A001.mov"),
                               full_scan_every=1e9)
        if scan.called:
            assert scan.call_args.kwargs["path_prefix"] == "Day 1"
            tries.append(minute)
    assert tries == [5, 15, 35]


@pytest.mark.fast
def test_scans_before_a_retry_is_due_leave_its_files_to_it(das: Path) -> None:
    # Robert, Oct 13: a full scan every 15 minutes tried a broken file 96
    # times a day on top of its back-off. The scan is told which files wait,
    # with their size and time when they failed (test_scan_failing_files.py
    # has the real scan leave them alone).
    t = 100 * HOUR
    when = (1, "2026-10-13T08:00:00+00:00")
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    failing = MagicMock(return_value=ScanStats(failed=1, failed_paths=["Day 1/A001.mov"],
                                               failed_seen={"Day 1/A001.mov": when}))
    _, state, _ = _pass(server, now=t, scan=failing, full_scan_every=2 * MIN)
    assert failing.call_args.kwargs["waiting"] == {}
    retry = state.retries["lib_1"]
    assert retry.seen == {"Day 1/A001.mov": when} and retry.due == t + 5 * MIN
    server.pending = {}
    # A full scan before the retry is due: told the file waits; it left it alone, and the retry stands.
    left_alone = MagicMock(return_value=ScanStats(waiting_paths=["Day 1/A001.mov"]))
    _, state, _ = _pass(server, state, now=t + 2 * MIN, scan=left_alone, full_scan_every=2 * MIN)
    assert left_alone.call_args.kwargs["path_prefix"] is None
    assert left_alone.call_args.kwargs["waiting"] == {"Day 1/A001.mov": when}
    assert state.retries["lib_1"] == retry
    # The retry, when due: nothing waits, the file is tried.
    scan, state, _ = _pass(server, state, now=t + 5 * MIN, scan=_failing("Day 1/A001.mov"), full_scan_every=2 * MIN)
    assert scan.call_args.kwargs["waiting"] == {}


@pytest.mark.fast
def test_a_failed_file_whose_size_and_time_arent_on_record_is_tried_by_the_next_full_scan(das: Path) -> None:
    # A retry saved before failures were remembered with them (or a file the
    # scan couldn't name): whether it changed can't be told, so it's tried.
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, now=t, scan=_failing("Day 1/A001.mov"), full_scan_every=2 * MIN)
    server.pending = {}
    scan, state, _ = _pass(server, state, now=t + 2 * MIN, scan=_failing("Day 1/A001.mov"), full_scan_every=2 * MIN)
    assert scan.call_args.kwargs["path_prefix"] is None and scan.call_args.kwargs["waiting"] == {}
    assert state.retries["lib_1"].delay == 10 * MIN  # failed again
    scan, state, _ = _pass(server, state, now=t + 4 * MIN, full_scan_every=2 * MIN)
    assert scan.call_args.kwargs["path_prefix"] is None and state.retries == {}  # taken in: its retry ends


@pytest.mark.fast
def test_back_off_stops_growing_at_a_day(das: Path) -> None:
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    state = ScanState(last_full_scan={"lib_1": t})
    _pass(server, state, now=t, scan=_failing("Day 1/A001.mov"), full_scan_every=1e9)
    server.pending = {}
    for _ in range(12):
        _pass(server, state, now=state.retries["lib_1"].due, scan=_failing("Day 1/A001.mov"), full_scan_every=1e9)
    assert state.retries["lib_1"].delay == 24 * HOUR


@pytest.mark.fast
def test_a_clean_scan_of_the_folder_ends_the_retries(das: Path) -> None:
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, now=t, scan=_failing("Day 1/A001.mov"))
    # The storage machine reports the file again (fixed, say) before the retry is due.
    _, state, _ = _pass(server, state, now=t + MIN)
    assert state.retries == {}
    server.pending = {}
    scan, _, _ = _pass(server, state, now=t + HOUR, full_scan_every=1e9)  # no full scan due either
    scan.assert_not_called()


@pytest.mark.fast
def test_a_retry_not_yet_due_does_not_widen_other_scans(das: Path) -> None:
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, now=t, scan=_failing("Day 1/A001.mov"))
    server.pending = {"lib_1": [{**CHANGE, "change_id": "chg_2", "rel_path": "Day 2/B001.mov"}]}
    scan, state, _ = _pass(server, state, now=t + MIN)
    assert scan.call_args.kwargs["path_prefix"] == "Day 2"
    assert state.retries["lib_1"].paths == {"Day 1/A001.mov"}


# A folder that couldn't be listed: its changes wait, with back-off.


@pytest.mark.fast
def test_a_scan_that_could_not_list_a_folder_keeps_the_changes(das: Path) -> None:
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _pass(server, scan=MagicMock(return_value=ScanStats(unlisted=["Day 1"])))
    assert server.acks == []


@pytest.mark.fast
def test_changes_under_a_folder_that_could_not_be_listed_wait_for_the_retry(das: Path) -> None:
    # A folder that stays unreadable (chmod 000) mustn't be rescanned every look.
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, now=t, scan=MagicMock(return_value=ScanStats(unlisted=["Day 1"])))
    scan, state, _ = _pass(server, state, now=t + MIN)
    scan.assert_not_called()
    scan, state, _ = _pass(server, state, now=t + 5 * MIN)
    assert scan.call_args.kwargs["path_prefix"] == "Day 1"
    assert server.acks == [("lib_1", [{"change_id": "chg_1", "version": 7}])]
    assert state.retries == {}


@pytest.mark.fast
def test_a_change_reported_again_does_not_wait_for_the_retry(das: Path) -> None:
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, now=t, scan=MagicMock(return_value=ScanStats(unlisted=["Day 1"])))
    server.pending = {"lib_1": [{**CHANGE, "version": 8}]}
    scan, _, _ = _pass(server, state, now=t + MIN)
    assert scan.call_args.kwargs["path_prefix"] == "Day 1"
    assert server.acks == [("lib_1", [{"change_id": "chg_1", "version": 8}])]


# ---------------------------------------------------------------------------
# What survives a restart
# ---------------------------------------------------------------------------


@pytest.mark.fast
def test_full_scan_times_and_retries_survive_a_restart(tmp_path: Path) -> None:
    # Otherwise every deploy scans every library in full, and files waiting
    # for a retry wait for the next full scan instead.
    state = ScanState(last_full_scan={"lib_1": 123.0},
                      retries={"lib_1": Retry({"Day 1/A001.mov", "Locked"}, 600.0, 1234.5, {"chg_1": 7},
                                              {"Day 1/A001.mov": (5, "2026-10-13T08:00:00+00:00")})})
    path = tmp_path / "worker-state.json"
    save_state(path, saved_form(state))
    again = load_state(path)
    assert again.last_full_scan == {"lib_1": 123.0}
    assert again.retries == state.retries


@pytest.mark.fast
def test_retries_saved_before_failures_kept_their_size_and_time_still_load(tmp_path: Path) -> None:
    path = tmp_path / "worker-state.json"
    path.write_text('{"last_full_scan": {}, "retries": {"lib_1": {"paths": ["a.mov"], "delay": 300.0,'
                    ' "due": 9.0, "held": {}}}}')
    assert load_state(path).retries == {"lib_1": Retry({"a.mov"}, 300.0, 9.0, {}, {})}


@pytest.mark.fast
@pytest.mark.parametrize("content", ["not json", '["a list"]', '{"last_full_scan": {"lib_1": "soon"}}',
                                     '{"last_full_scan": {}, "retries": {"lib_1": {"paths": 3}}}'])
def test_an_unreadable_state_file_means_full_scans(tmp_path: Path, content: str) -> None:
    path = tmp_path / "worker-state.json"
    path.write_text(content)
    assert load_state(path).last_full_scan == {}


@pytest.mark.fast
def test_a_missing_state_file_means_full_scans(tmp_path: Path) -> None:
    assert load_state(tmp_path / "never-saved.json").last_full_scan == {}


# ---------------------------------------------------------------------------
# Process safety
# ---------------------------------------------------------------------------


@pytest.mark.fast
def test_only_one_scheduler_runs_per_machine(tmp_path: Path) -> None:
    first = ServiceLock(tmp_path / "worker.lock")
    second = ServiceLock(tmp_path / "worker.lock")
    assert first.acquire() is True
    assert second.acquire() is False
    first.release()
    assert second.acquire() is True
    second.release()


@pytest.mark.fast
def test_the_lock_is_the_old_workers(home: Path) -> None:
    # A worker left running and the scheduler never both run.
    lock = ServiceLock()
    assert lock.acquire()
    try:
        assert lock._path.name == "worker.lock"
    finally:
        lock.release()


@pytest.mark.fast
def test_a_hung_probe_is_not_piled_up(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Each look probes each root; a mount that hangs must not leave a new
    # stuck thread behind every 30 seconds.
    release = threading.Event()
    calls: list[Path] = []

    def hang(path: Path, require_entries: bool) -> Path:
        calls.append(path)
        release.wait(60)
        return path

    monkeypatch.setattr(roots, "_probe", hang)
    lib = {"library_id": "lib_h", "root_path": str(tmp_path)}
    try:
        assert roots.reachable_root(lib, root_map={}, timeout=0.05) is None
        assert roots.reachable_root(lib, root_map={}, timeout=0.05) is None
        assert len(calls) == 1
    finally:
        release.set()


# ---------------------------------------------------------------------------
# Reporting changes (the storage machine's side)
# ---------------------------------------------------------------------------


@pytest.mark.fast
def test_report_changes_sends_paths_as_libraries_store_them(home: Path, tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    from typer.testing import CliRunner

    from src.client.cli.config import CLIConfig, save_config

    main = importlib.import_module("src.client.cli.main")
    save_config(CLIConfig(root_map={MAC: "/mnt/media-01"}))  # the CLI's own map
    client = MagicMock()
    client.post.return_value.json.return_value = {
        "accepted": 1, "libraries": {"lib_1": 1}, "unmatched": 1, "unmatched_sample": ["/elsewhere/x.mov"],
    }
    monkeypatch.setattr(main, "LumiverbClient", lambda: client)
    result = CliRunner().invoke(main.app, ["library", "report-changes",
                                           "/mnt/media-01/Footage/Day 1/A001.mov", "/elsewhere/x.mov"])
    assert result.exit_code == 0, result.output
    client.post.assert_called_once_with("/v1/changes", json={
        "paths": [f"{MAC}/Footage/Day 1/A001.mov", "/elsewhere/x.mov"],
    })
    assert "1 change" in result.output and "1 path" in result.output


@pytest.mark.fast
def test_report_changes_reads_paths_from_stdin(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    from typer.testing import CliRunner

    main = importlib.import_module("src.client.cli.main")
    client = MagicMock()
    client.post.return_value.json.return_value = {"accepted": 2, "libraries": {"lib_1": 2}, "unmatched": 0,
                                                   "unmatched_sample": []}
    monkeypatch.setattr(main, "LumiverbClient", lambda: client)
    result = CliRunner().invoke(main.app, ["library", "report-changes", "--stdin"],
                                input="/Volumes/a/x.mov\n\n/Volumes/a/y.mov\n")
    assert result.exit_code == 0, result.output
    assert client.post.call_args.kwargs["json"]["paths"] == ["/Volumes/a/x.mov", "/Volumes/a/y.mov"]


@pytest.mark.fast
def test_report_changes_makes_relative_paths_absolute(home: Path, tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    from typer.testing import CliRunner

    main = importlib.import_module("src.client.cli.main")
    client = MagicMock()
    client.post.return_value.json.return_value = {"accepted": 1, "libraries": {}, "unmatched": 0,
                                                   "unmatched_sample": []}
    monkeypatch.setattr(main, "LumiverbClient", lambda: client)
    monkeypatch.chdir(tmp_path)
    CliRunner().invoke(main.app, ["library", "report-changes", "clip.mov"])
    assert client.post.call_args.kwargs["json"]["paths"] == [str(tmp_path / "clip.mov")]


@pytest.mark.parametrize("here", [True, False])
def test_a_scan_keeps_preview_copies_only_where_the_api_keeps_none(das, monkeypatch, here) -> None:
    # Beside the API the scheduler reads stored previews in place (proxy_cache.py `stored`).
    monkeypatch.setattr("src.server.scheduler.service.stores_here", lambda: here)
    scan, _, _ = _pass(FakeServer([LIB]), ScanState(last_full_scan={}))
    assert scan.call_args.kwargs["cache_previews"] is (not here)
