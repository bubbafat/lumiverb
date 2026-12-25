"""Original photos are opened in processes of their own
(src/processing/proxy/photo_process.py): one that kills its reader fails
alone, and the scan, and the scheduler it runs in, go on.

A photo that crashed libvips took the scheduler with it. Its failures are
remembered when a scan ends, so each restart met the same photo again and
nothing was ever processed.
"""

from __future__ import annotations

import multiprocessing
import os
import signal
import sys
import threading
import time
from collections import Counter
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest

from src.processing import machine
from src.processing.machine import Machine
from src.processing.proxy import photo_process
from src.processing.proxy.photo_process import PhotoDiedError, PhotoError, PhotoProcesses
from src.processing.proxy.proxy_gen import generate_proxy_bytes
from tests.scan_fakes import FakeScans
from tests.test_scan_safety import (  # noqa: F401 — the scan's cache in the test's own folder
    _cache_here,
    _scan,
)

pytestmark = pytest.mark.fast


def reader(path: Path, jpeg_quality: int) -> tuple[bytes, int, int]:
    """In the process: what a photo's name says happens to its reader; else its real preview."""
    match path.stem:
        case "crash":
            os.kill(os.getpid(), signal.SIGSEGV)
        case "memory":  # as Linux ends the largest process when memory runs out
            os.kill(os.getpid(), signal.SIGKILL)
        case "endless":
            while True:
                pass
        case "slow":  # a machine too busy to get to it for a while
            time.sleep(3)
        case "stuck":  # waiting for something that never comes
            time.sleep(600)
        case "work":  # 0.7 s of computing
            until = time.process_time() + 0.7
            while time.process_time() < until:
                pass
            return str(os.getpid()).encode(), 1, 1
        case "refused":
            raise ValueError("not a photo: ünreadable")
        case "silent":
            raise ValueError
        case "pid":
            return str(os.getpid()).encode(), 1, 1
        case "secrets":
            from src.shared.secrets_env import is_secret

            return ",".join(sorted(n for n, v in os.environ.items() if is_secret(n, v))).encode(), 1, 1
        case "linux":
            import ctypes

            score = Path("/proc/self/oom_score_adj").read_text().strip()
            return f"{score} {ctypes.CDLL(None).prctl(3, 0, 0, 0, 0)}".encode(), 1, 1
    return generate_proxy_bytes(path, jpeg_quality=jpeg_quality)


class CannotStart:
    """A reader whose process ends as it starts."""

    def __reduce__(self):
        return os._exit, (3,)


def _photo(path: Path, size: tuple[int, int] = (60, 40)) -> Path:
    from PIL import Image

    Image.new("RGB", size, "teal").save(path, "JPEG")
    os.utime(path, (1e9, 1e9))
    return path


@pytest.mark.parametrize(("photo", "why"), [
    ("crash.jpg", "it crashed the process reading it (SIGSEGV)"),
    ("memory.jpg", "most likely as the machine ran out of memory"),
])
def test_a_photo_that_kills_its_reader_fails_alone(tmp_path: Path, photo: str, why: str) -> None:
    good = _photo(tmp_path / "good.jpg")
    with PhotoProcesses(1, make=reader) as photos:
        assert photos.preview(good)[1:] == (60, 40)
        with pytest.raises(PhotoDiedError) as died:
            photos.preview(tmp_path / photo)
        assert why in str(died.value)
        assert photos.preview(good) == generate_proxy_bytes(good)  # the next one, in a new process


def test_a_photo_nothing_can_be_made_of_says_why_and_its_process_goes_on(tmp_path: Path) -> None:
    with PhotoProcesses(1, make=reader) as photos:
        first = photos.preview(tmp_path / "pid.jpg")[0]
        with pytest.raises(PhotoError, match="not a photo: ünreadable") as refused:
            photos.preview(tmp_path / "refused.jpg")
        assert not isinstance(refused.value, PhotoDiedError)
        with pytest.raises(PhotoError, match="ValueError"):
            photos.preview(tmp_path / "silent.jpg")
        assert photos.preview(tmp_path / "pid.jpg")[0] == first != str(os.getpid()).encode()


def test_a_photo_is_given_up_on_for_computing_too_long_never_for_the_time_it_takes(tmp_path: Path) -> None:
    slow = _photo(tmp_path / "slow.jpg")
    with PhotoProcesses(1, make=reader, cpu_sec=1) as photos:
        assert photos.preview(slow)[1:] == (60, 40)  # 3 seconds, none of them computing
        with pytest.raises(PhotoDiedError, match="never finished"):
            photos.preview(tmp_path / "endless.jpg")


def test_each_photo_has_all_the_computing_time_one_may_take(tmp_path: Path) -> None:
    with PhotoProcesses(1, make=reader, cpu_sec=1) as photos:  # 3.5 seconds in all, in one process
        assert len({photos.preview(tmp_path / "work.jpg")[0] for _ in range(5)}) == 1


def test_a_photo_that_gets_stuck_is_given_up_on_and_one_still_computing_isnt(tmp_path: Path) -> None:
    good = _photo(tmp_path / "good.jpg")
    with PhotoProcesses(1, make=reader, stall_sec=0.5) as photos:
        assert photos.preview(tmp_path / "work.jpg")[1:] == (1, 1)
        before = {child.pid for child in multiprocessing.active_children()}
        with pytest.raises(PhotoDiedError, match="got stuck"):
            photos.preview(tmp_path / "stuck.jpg")
        assert len({child.pid for child in multiprocessing.active_children()} & before) == len(before) - 1  # ended
        assert photos.preview(good)[1:] == (60, 40)


def test_a_process_that_died_waiting_fails_no_photo(tmp_path: Path) -> None:
    with PhotoProcesses(1, make=reader) as photos:
        waiting = int(photos.preview(tmp_path / "pid.jpg")[0])
        os.kill(waiting, signal.SIGKILL)
        for child in multiprocessing.active_children():
            child.join(5)
        assert int(photos.preview(tmp_path / "pid.jpg")[0]) != waiting


def test_the_processes_have_no_secrets_and_go_first_when_memory_runs_out(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CONTROL_PLANE_DATABASE_URL", "postgresql://app:word@127.0.0.1/control")
    monkeypatch.setenv("ADMIN_KEY", "k")
    with PhotoProcesses(1, make=reader) as photos:
        assert photos.preview(tmp_path / "secrets.jpg")[0] == b""
        if sys.platform.startswith("linux"):
            assert photos.preview(tmp_path / "linux.jpg")[0] == b"1000 0"  # its oom_score_adj; not dumpable


def test_they_start_when_needed_and_end_with_the_scan(tmp_path: Path) -> None:
    before = {child.pid for child in multiprocessing.active_children()}
    with PhotoProcesses(4, make=reader) as photos:
        assert {child.pid for child in multiprocessing.active_children()} == before
        for _ in range(3):  # one at a time: one process
            photos.preview(tmp_path / "pid.jpg")
        assert len({child.pid for child in multiprocessing.active_children()} - before) == 1
    assert {child.pid for child in multiprocessing.active_children()} == before


@pytest.mark.parametrize(("gigabytes", "processes"), [(1, 1), (2, 1), (4, 2), (8, 4), (64, 4)])
def test_a_small_machine_opens_fewer_photos_at_once(monkeypatch, gigabytes: float, processes: int) -> None:
    # Linux says a little less than there is.
    pages = int(gigabytes * 0.96 * 1024**3 / 4096)
    monkeypatch.setattr(photo_process.os, "sysconf", {"SC_PHYS_PAGES": pages, "SC_PAGE_SIZE": 4096}.__getitem__)
    assert photo_process.processes_here(4) == processes


def test_a_scan_takes_in_every_photo_but_the_one_that_crashes_its_reader(tmp_path: Path) -> None:
    root = tmp_path / "lib"
    root.mkdir()
    names = ["crash.jpg", *(f"p{i}.jpg" for i in range(5))]
    for name in names:
        _photo(root / name)
    server = FakeScans()
    with patch("src.processing.scan.PhotoProcesses", partial(PhotoProcesses, make=reader)):
        stats = _scan(server, root)
    assert stats.new == 5
    assert stats.failed_paths == ["crash.jpg"]  # remembered: its retry waits (scheduler/scans.py)
    assert len(server.ingested()) == 5


def test_a_scan_opens_photos_as_this_machine_is_set(tmp_path: Path) -> None:
    root = tmp_path / "lib"
    root.mkdir()
    _photo(root / "p.jpg")
    machine.use(Machine(photos_at_once=6, photo_computing_min=30, photo_stuck_min=0.5))
    try:
        with patch("src.processing.scan.PhotoProcesses", wraps=PhotoProcesses) as opened:
            _scan(FakeScans(), root)
    finally:
        machine.use(None)
    opened.assert_called_once_with(6, cpu_sec=1800, stall_sec=30)


def test_a_machine_set_to_open_more_photos_at_once_does_and_no_more_videos(tmp_path: Path) -> None:
    root = tmp_path / "lib"
    root.mkdir()
    for i in range(14):
        _photo(root / f"p{i:02}.jpg")
        _photo(root / f"v{i:02}.mp4")
    lock, now, most = threading.Lock(), Counter(), Counter()

    def one(kind: str, **kw) -> None:
        with lock:
            now[kind] += 1
            most[kind] = max(most[kind], now[kind])
        time.sleep(0.2)
        with lock:
            now[kind] -= 1

    machine.use(Machine(photos_at_once=12))
    try:
        with (patch("src.processing.scan._scan_one", partial(one, "photo")),
              patch("src.processing.scan._scan_one_video", partial(one, "video"))):
            _scan(FakeScans(), root)
    finally:
        machine.use(None)
    assert most["photo"] == 12 and most["video"] == 4


def test_originals_are_opened_nowhere_else() -> None:
    """Called in the scheduler or the API, a photo's reader would crash them again."""
    src = Path(photo_process.__file__).parents[2]
    users = {str(path.relative_to(src)) for path in src.rglob("*.py")
             if any(word in path.read_text() for word in ("generate_proxy_bytes", "import rawpy", "rawpy.imread"))}
    assert users == {"processing/proxy/proxy_gen.py", "processing/proxy/photo_process.py"}


def test_photos_arent_charged_when_no_process_can_start(tmp_path: Path) -> None:
    root = tmp_path / "lib"
    root.mkdir()
    _photo(root / "p.jpg")
    with (patch("src.processing.scan.PhotoProcesses", partial(PhotoProcesses, make=CannotStart())),
          pytest.raises(PhotoError, match=r"didn't start \(exit 3\)")):
        _scan(FakeScans(), root)
