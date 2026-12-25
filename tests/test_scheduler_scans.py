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
from dataclasses import dataclass, field, replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from src.processing import roots
from src.processing import machine
from src.processing.failures import FileFailure
from src.processing.machine import Machine
from src.processing.originals import Folder
from src.processing.scan import ScanStats
from src.server.scheduler import runners
from src.server.scheduler.dispatch import Job
from src.server.scheduler.scans import (
    Failed,
    Failures,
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
        self.stopping = threading.Event()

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


SEEN = (1, "2026-10-13T08:00:00+00:00")
BROKEN = FileFailure("not a picture", own=True, seen=SEEN, content_hash="fp1:a")
AWAY = FileFailure("Input/output error", seen=SEEN)


def _failing(*paths: str, why: FileFailure | None = None, waiting: tuple[str, ...] = (), **kw) -> MagicMock:
    return MagicMock(return_value=ScanStats(failed=len(paths), failed_paths=list(paths), waiting_paths=list(waiting),
                                            failures={p: why for p in paths} if why else {}, **kw))


def _files(state: ScanState) -> dict[str, Failed]:
    return state.failed["lib_1"].files


@pytest.mark.fast
def test_a_file_that_fails_does_not_hold_up_the_changes(das: Path) -> None:
    # Kept, every new report would widen the scan toward the whole library,
    # retrying the bad file every minute. It gets its own retry instead.
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, scan=_failing("Day 1/A001.mov"))
    assert server.acks == [("lib_1", [{"change_id": "chg_1", "version": 7}])]
    assert set(_files(state)) == {"Day 1/A001.mov"}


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
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    failing = _failing("Day 1/A001.mov", why=AWAY)
    _, state, _ = _pass(server, now=t, scan=failing, full_scan_every=2 * MIN)
    assert failing.call_args.kwargs["waiting"] == {}
    before = _files(state)["Day 1/A001.mov"]
    assert before.why == AWAY and before.due == t + 5 * MIN
    server.pending = {}
    # A full scan before the retry is due: told the file waits; it left it alone, and the retry stands.
    left_alone = _failing(waiting=("Day 1/A001.mov",))
    _, state, _ = _pass(server, state, now=t + 2 * MIN, scan=left_alone, full_scan_every=2 * MIN)
    assert left_alone.call_args.kwargs["path_prefix"] is None
    assert left_alone.call_args.kwargs["waiting"] == {"Day 1/A001.mov": AWAY}
    assert _files(state) == {"Day 1/A001.mov": before}
    # The retry, when due: nothing waits, the file is tried.
    scan, state, _ = _pass(server, state, now=t + 5 * MIN, scan=_failing("Day 1/A001.mov"), full_scan_every=2 * MIN)
    assert scan.call_args.kwargs["waiting"] == {}


@pytest.mark.fast
def test_a_failed_file_whose_size_and_time_arent_on_record_is_tried_by_the_next_full_scan(das: Path) -> None:
    # A file this machine isn't allowed to read, say: whether it changed can't be told, so it's tried.
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, now=t, scan=_failing("Day 1/A001.mov"), full_scan_every=2 * MIN)
    server.pending = {}
    scan, state, _ = _pass(server, state, now=t + 2 * MIN, scan=_failing("Day 1/A001.mov"), full_scan_every=2 * MIN)
    assert scan.call_args.kwargs["path_prefix"] is None and scan.call_args.kwargs["waiting"] == {}
    assert _files(state)["Day 1/A001.mov"].delay == 10 * MIN  # failed again
    scan, state, _ = _pass(server, state, now=t + 4 * MIN, full_scan_every=2 * MIN)
    assert scan.call_args.kwargs["path_prefix"] is None and state.failed == {}  # taken in: its retry ends


@pytest.mark.fast
def test_back_off_stops_growing_at_a_day(das: Path) -> None:
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    state = ScanState(last_full_scan={"lib_1": t})
    _pass(server, state, now=t, scan=_failing("Day 1/A001.mov"), full_scan_every=1e9)
    server.pending = {}
    for _ in range(12):
        _pass(server, state, now=_files(state)["Day 1/A001.mov"].due, scan=_failing("Day 1/A001.mov"),
              full_scan_every=1e9)
    assert _files(state)["Day 1/A001.mov"].delay == 24 * HOUR


@pytest.mark.fast
def test_a_clean_scan_of_the_folder_ends_the_retries(das: Path) -> None:
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, now=t, scan=_failing("Day 1/A001.mov"))
    # The storage machine reports the file again (fixed, say) before the retry is due.
    _, state, _ = _pass(server, state, now=t + MIN)
    assert state.failed == {}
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
    assert set(_files(state)) == {"Day 1/A001.mov"}


# Each file by its own clock, and skipped once it has failed too often through its own doing (Robert, Dec 25).


def _keeps_failing(server: FakeServer, state: ScanState, t: float, why: FileFailure, minutes: int = 200) -> list[int]:
    """The minutes at which the file is tried, by looks a minute apart and no full scan."""
    tries = []
    for minute in range(minutes):
        scan, *_ = _pass(server, state, now=t + minute * MIN, scan=_failing("Day 1/A001.mov", why=why),
                         full_scan_every=1e9)
        if scan.called:
            tries.append(minute)
        server.pending = {}
    return tries


@pytest.mark.fast
def test_each_failed_file_waits_by_its_own_clock(das: Path) -> None:
    # One wait for the whole library doubled with every new failure in it: 320 minutes for a file that failed once.
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, now=t, scan=_failing("Day 1/A001.mov", why=AWAY))
    server.pending = {"lib_1": [{**CHANGE, "change_id": "chg_2", "rel_path": "Day 2/B001.mov"}]}
    _pass(server, state, now=t + 3 * MIN, scan=_failing("Day 2/B001.mov", why=AWAY))
    assert {p: f.due for p, f in _files(state).items()} == {
        "Day 1/A001.mov": t + 5 * MIN, "Day 2/B001.mov": t + 8 * MIN}
    server.pending = {}
    scan, *_ = _pass(server, state, now=t + 5 * MIN, scan=_failing("Day 1/A001.mov", why=AWAY), full_scan_every=1e9)
    assert scan.call_args.kwargs["path_prefix"] == "Day 1", "the other isn't due"
    assert scan.call_args.kwargs["waiting"] == {"Day 2/B001.mov": AWAY}
    assert {p: f.due for p, f in _files(state).items()} == {
        "Day 1/A001.mov": t + 15 * MIN, "Day 2/B001.mov": t + 8 * MIN}


@pytest.mark.fast
def test_a_file_that_fails_three_times_through_its_own_doing_is_skipped(das: Path, caplog) -> None:
    t = 100 * HOUR
    server, state = FakeServer([LIB], pending={"lib_1": [CHANGE]}), ScanState(last_full_scan={"lib_1": t})
    with caplog.at_level("WARNING", logger="src.server.scheduler.scans"):
        assert _keeps_failing(server, state, t, BROKEN) == [0, 5, 15]
    assert "Day 1/A001.mov is skipped from now on: it failed 3 times (not a picture)" in caplog.records[-1].getMessage()
    # Full scans leave it alone too, and it stays so: found, neither read nor forgotten.
    scan, *_ = _pass(server, state, now=t + 48 * HOUR, scan=_failing(waiting=("Day 1/A001.mov",)))
    assert scan.call_args.kwargs["waiting"] == {"Day 1/A001.mov": BROKEN}
    assert _files(state)["Day 1/A001.mov"].skipped


@pytest.mark.fast
def test_storage_or_the_api_in_trouble_never_has_a_file_skipped(das: Path) -> None:
    t = 100 * HOUR
    server, state = FakeServer([LIB], pending={"lib_1": [CHANGE]}), ScanState(last_full_scan={"lib_1": t})
    assert _keeps_failing(server, state, t, AWAY) == [0, 5, 15, 35, 75, 155]
    assert _files(state)["Day 1/A001.mov"].tries == 0


@pytest.mark.fast
def test_trouble_that_isnt_the_files_neither_counts_nor_clears_its_own_failures(das: Path) -> None:
    t = 100 * HOUR
    server, state = FakeServer([LIB], pending={"lib_1": [CHANGE]}), ScanState(last_full_scan={"lib_1": t})
    for minute, why, tries in ((0, BROKEN, 1), (5, AWAY, 1), (15, BROKEN, 2), (35, BROKEN, 3)):
        _pass(server, state, now=t + minute * MIN, scan=_failing("Day 1/A001.mov", why=why), full_scan_every=1e9)
        server.pending = {}
        assert _files(state)["Day 1/A001.mov"].tries == tries
    assert _files(state)["Day 1/A001.mov"].skipped


@pytest.mark.fast
def test_what_a_restart_stops_doesnt_count(das: Path) -> None:
    # A restart stops ffmpeg with the scheduler: the clip it was reading did nothing.
    t = 100 * HOUR
    server, stopping = FakeServer([LIB], pending={"lib_1": [CHANGE]}), threading.Event()
    state = ScanState(last_full_scan={"lib_1": t})

    def stopped(*_, **__) -> ScanStats:
        stopping.set()
        return _failing("Day 1/A001.mov", why=BROKEN).return_value

    _pass(server, state, now=t, scan=stopped, stopping=stopping)
    failed = _files(state)["Day 1/A001.mov"]
    assert (failed.tries, failed.why.own, failed.why.error) == (0, False, "not a picture")


def _a_skipped_file(server: FakeServer, t: float, version: str = "v1") -> ScanState:
    state = ScanState(last_full_scan={"lib_1": t}, version=version)
    _keeps_failing(server, state, t, BROKEN, 16)
    assert _files(state)["Day 1/A001.mov"].skipped
    return state


@pytest.mark.fast
def test_a_scan_asked_for_tries_whats_skipped_once(das: Path) -> None:
    # Retry on Settings → Processing, or Scan now: once, not three times over.
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    state = _a_skipped_file(server, t)
    scan, *_ = _pass(server, state, now=t + HOUR, scan=_failing("Day 1/A001.mov", why=BROKEN),
                     full_scan_every=1e9, scan_now={"lib_1"})
    assert scan.call_args.kwargs["waiting"] == {}
    assert (_files(state)["Day 1/A001.mov"].tries, _files(state)["Day 1/A001.mov"].skipped) == (4, True)
    assert _keeps_failing(server, state, t + 2 * HOUR, BROKEN) == []
    scan, *_ = _pass(server, state, now=t + 9 * HOUR, full_scan_every=1e9, scan_now={"lib_1"})
    assert state.failed == {}, "it worked this time: taken in"


@pytest.mark.fast
def test_passing_trouble_doesnt_use_up_the_try_asked_for(das: Path) -> None:
    # The share drops during it: tried again by itself until the file has had its try, then skipped again.
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    state = _a_skipped_file(server, t)
    _pass(server, state, now=t + HOUR, scan=_failing("Day 1/A001.mov", why=AWAY), full_scan_every=1e9,
          scan_now={"lib_1"})
    assert not _files(state)["Day 1/A001.mov"].skipped
    assert _keeps_failing(server, state, t + HOUR, BROKEN) == [40]
    assert _files(state)["Day 1/A001.mov"].skipped


@pytest.mark.fast
def test_another_version_of_lumiverb_tries_whats_skipped_once(das: Path) -> None:
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    state = _a_skipped_file(server, t, "v1")
    state.version = "v2"
    assert _keeps_failing(server, state, t + HOUR, BROKEN) == [0]
    assert _files(state)["Day 1/A001.mov"].skipped


@pytest.mark.fast
def test_a_file_replaced_by_another_broken_one_starts_over(das: Path) -> None:
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    state = _a_skipped_file(server, t)
    other = FileFailure("not a picture", own=True, seen=(2, SEEN[1]), content_hash="fp1:b")
    _pass(server, state, now=t + HOUR, scan=_failing("Day 1/A001.mov", why=other))
    replaced = _files(state)["Day 1/A001.mov"]
    assert (replaced.tries, replaced.delay, replaced.skipped) == (1, 5 * MIN, False)
    # The same content with another modified time is the same file still.
    touched = FileFailure("not a picture", own=True, seen=(2, "2026-10-14T08:00:00+00:00"), content_hash="fp1:b")
    _pass(server, state, now=t + 2 * HOUR, scan=_failing("Day 1/A001.mov", why=touched))
    assert _files(state)["Day 1/A001.mov"].tries == 2


@pytest.mark.fast
def test_a_touched_file_is_left_alone_and_its_new_time_kept(das: Path) -> None:
    # Kept, or every full scan would read it again to find it's the same.
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    state = _a_skipped_file(server, t)
    now = replace(BROKEN, seen=(SEEN[0], "2026-10-14T08:00:00+00:00"), changed=5.0)
    _pass(server, state, now=t + HOUR, scan=_failing(waiting=("Day 1/A001.mov",), touched={"Day 1/A001.mov": now}))
    assert _files(state)["Day 1/A001.mov"].why == now and _files(state)["Day 1/A001.mov"].skipped


@pytest.mark.fast
def test_whats_skipped_is_forgotten_once_gone_not_while_its_folder_cant_be_listed(das: Path) -> None:
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    state = _a_skipped_file(server, t)
    _pass(server, state, now=t + HOUR, scan=MagicMock(return_value=ScanStats(settling_paths=["Day 1/A001.mov"])))
    assert _files(state)["Day 1/A001.mov"].skipped, "being written again: not judged yet"
    _pass(server, state, now=t + 2 * HOUR, scan=MagicMock(return_value=ScanStats(unlisted=["Day 1"])))
    assert _files(state)["Day 1/A001.mov"].skipped
    _pass(server, state, now=t + 3 * HOUR)
    assert state.failed == {}


@pytest.mark.fast
def test_a_failed_file_waits_with_a_folder_that_cant_be_listed(das: Path) -> None:
    # Its own retry due, it would otherwise have the folder scanned at every look.
    t = 100 * HOUR
    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    _, state, _ = _pass(server, now=t, scan=_failing("Day 1/A001.mov", why=AWAY))
    server.pending = {}
    tries = []
    for minute in range(1, 40):
        scan, *_ = _pass(server, state, now=t + minute * MIN, full_scan_every=1e9,
                         scan=MagicMock(return_value=ScanStats(unlisted=["Day 1"])))
        if scan.called:
            tries.append(minute)
    assert tries == [5, 10, 20]


@pytest.mark.fast
@pytest.mark.parametrize(("tries", "expected"), [(1, [0]), (2, [0, 2]), (0, [0, 2, 6, 14, 24, 34, 44])])
def test_the_machine_says_how_many_tries_and_how_long_between(das: Path, tries: int, expected: list[int]) -> None:
    # LUMIVERB_FILE_TRIES (0: never skipped), LUMIVERB_FILE_RETRY_MIN and LUMIVERB_FILE_RETRY_MAX_MIN.
    machine.use(replace(machine.current(), file_tries=tries, file_retry_min=2, file_retry_max_min=10))
    t = 100 * HOUR
    server, state = FakeServer([LIB], pending={"lib_1": [CHANGE]}), ScanState(last_full_scan={"lib_1": t})
    assert _keeps_failing(server, state, t, BROKEN, 50) == expected


@pytest.mark.fast
def test_the_scheduler_says_how_many_files_failed_by_cause_and_the_first_of_them() -> None:
    from src.server.scheduler.scans import FAILED_NAMED, failed_now

    at = 1_791_878_400.0  # 2026-10-13 08:00 UTC
    files = {"a.mov": Failed(AWAY, 0, at, 300.0, at + 300), "z.jpg": Failed(BROKEN, 3, at, 1200.0, at + 1200)}
    state = ScanState(failed={"lib_1": Failures(files), "lib_other": Failures(files)})
    assert failed_now(state, ["lib_1", "lib_2"]) == [
        {"library_id": "lib_1", "kind": "skipped", "files": 1, "causes": [{"cause": "not a picture", "files": 1}],
         "named": [{"path": "z.jpg", "kind": "skipped", "cause": "not a picture", "error": "not a picture", "tries": 3,
                    "folder": False, "failed_at": "2026-10-13T08:00:00+00:00", "next_try": None}]},
        {"library_id": "lib_1", "kind": "retried", "files": 1, "causes": [{"cause": "Drive trouble", "files": 1}],
         "named": [{"path": "a.mov", "kind": "retried", "cause": "Drive trouble", "error": "Input/output error",
                    "tries": 0, "folder": False, "failed_at": "2026-10-13T08:00:00+00:00",
                    "next_try": "2026-10-13T08:05:00+00:00"}]}]
    assert failed_now(None, ["lib_1"]) == []
    # Many: the first few of each, the most common causes first, and the rest of the causes counted together.
    odd = {f"{i:02}.jpg": replace(files["z.jpg"], why=replace(BROKEN, error=f"error {i}")) for i in range(FAILED_NAMED + 3)}
    many = {**odd, **{f"b{i}.jpg": files["z.jpg"] for i in range(40)}, "a.mov": files["a.mov"]}
    skipped, retried = failed_now(ScanState(failed={"lib_1": Failures(many)}), ["lib_1"])
    causes = skipped["causes"]
    assert causes[0] == {"cause": "not a picture", "files": 40}
    assert causes[-1] == {"cause": "", "files": 4} and len(causes) == FAILED_NAMED + 1
    assert (skipped["files"], len(skipped["named"])) == (53, FAILED_NAMED)
    assert sum(c["files"] for c in causes) == 53 and [f["path"] for f in retried["named"]] == ["a.mov"]


@pytest.mark.fast
def test_what_a_scan_leaves_out_for_its_name_is_said_until_its_renamed(das: Path, tmp_path: Path, caplog) -> None:
    from src.server.scheduler.scans import failed_now

    server = FakeServer([LIB], pending={"lib_1": [CHANGE]})
    odd = ["Day 1/a\nb.jpg", "Caf\udce9/", "back\\slash.jpg"]
    _, state, _ = _pass(server, scan=MagicMock(return_value=ScanStats(refused_names=odd)))
    [said] = failed_now(state, ["lib_1"])
    assert (said["kind"], said["files"]) == ("name", 3)
    assert [(f["path"], f["cause"], f["folder"], f["failed_at"], f["next_try"]) for f in said["named"]] == [
        ("Caf\\xe9/", "Name isn't UTF-8 text", True, None, None),
        ("Day 1/a\\nb.jpg", "Line break or hidden character in the name", False, None, None),
        ("back\\slash.jpg", "Backslash in the name", False, None, None)]
    # Kept over a restart: the next full scan may be a while.
    save_state(tmp_path / "state.json", saved_form(state))
    assert load_state(tmp_path / "state.json").failed == state.failed

    # A scan of one folder says nothing of the others' names; one of a folder it couldn't list, nothing of its own.
    server.pending = {"lib_1": [{**CHANGE, "version": 8}]}
    _, state, _ = _pass(server, state, scan=MagicMock(return_value=ScanStats(unlisted=["Day 1"])))
    assert len(state.failed["lib_1"].names) == 3
    server.pending = {"lib_1": [{**CHANGE, "version": 9}]}
    scan, state, _ = _pass(server, state, scan=MagicMock(return_value=ScanStats()))
    assert scan.call_args.kwargs["path_prefix"] == "Day 1"
    assert state.failed["lib_1"].names == ("Caf\udce9/", "back\\slash.jpg")
    assert sum("because of their names" in r.getMessage() for r in caplog.records) == 1, "once, not at every scan"


@pytest.mark.fast
def test_a_file_it_isnt_allowed_to_read_is_said_apart_not_as_one_that_failed(das: Path) -> None:
    from src.server.scheduler.scans import failed_now

    _, state, _ = _pass(FakeServer([LIB], pending={"lib_1": [CHANGE]}), scan=MagicMock(return_value=ScanStats(
        failed=1, failed_paths=["Day 1/A001.mov"], unreadable=["Day 1/A001.mov"])))
    assert state.unreadable == {"lib_1": ["Day 1/A001.mov"]} and failed_now(state, ["lib_1"]) == []
    assert set(_files(state)) == {"Day 1/A001.mov"}, "it has its retry all the same"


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
    assert state.failed == {}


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
    failed = Failures({"Day 1/A001.mov": Failed(BROKEN, 3, 1000.0, 1200.0, 2200.0, "v0.1.190"),
                       "Locked": Failed(FileFailure("This folder couldn't be listed"), 0, 634.5, 600.0, 1234.5,
                                        "v0.1.190", folder=True)}, {"chg_1": 7})
    state = ScanState(last_full_scan={"lib_1": 123.0}, failed={"lib_1": failed})
    path = tmp_path / "worker-state.json"
    save_state(path, saved_form(state))
    again = load_state(path, "v0.1.191")
    assert again.last_full_scan == {"lib_1": 123.0}
    assert again.failed == state.failed and again.version == "v0.1.191"


@pytest.mark.fast
@pytest.mark.parametrize("content", ["not json", '["a list"]', '{"last_full_scan": {"lib_1": "soon"}}',
                                     '{"last_full_scan": {}, "failed": {"lib_1": {"files": 3}}}'])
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
