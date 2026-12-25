"""Whose doing a file's failure is, and how it's said (src/processing/failures.py)."""

from __future__ import annotations

import errno
import subprocess
from collections import namedtuple
from pathlib import Path

import httpx
import pytest

from src.processing import failures
from src.processing.api import LumiverbAPIError
from src.processing.failures import CAUSE_UP_TO, CAUSES, WORDS_UP_TO, cause_of, in_words, own_doing
from src.processing.proxy.photo_process import (
    NoPhotoProcessError,
    PhotoDiedError,
    PhotoError,
    PhotoStoppedError,
)
from src.processing.video.ffmpeg_run import StalledError

pytestmark = pytest.mark.fast

FFPROBE = subprocess.CalledProcessError(1, ["/usr/bin/ffprobe", "-v", "error", "/mnt/a/clip.mov"],
                                        stderr="[mov,mp4,m4a @ 0x78c2c2c000] moov atom not found\n"
                                               "/mnt/a/clip.mov: Invalid data found when processing input\n")


@pytest.mark.parametrize("error", [
    PhotoError("VipsJpeg: premature end of JPEG image"),
    PhotoDiedError("No preview made: it crashed the process reading it (SIGSEGV)"),
    FFPROBE,
    RuntimeError("ffmpeg made no preview of /mnt/a/clip.mov"),
    LumiverbAPIError("validation_error", "width: too large", 422),
    LumiverbAPIError("bad_request", "no", 400),
])
def test_what_a_file_does_to_its_reader_is_its_own_doing(error: Exception) -> None:
    assert own_doing(error)


@pytest.mark.parametrize("error", [
    FileNotFoundError(errno.ENOENT, "No file there in the library"),
    OSError(errno.EIO, "Input/output error"),
    FileNotFoundError(errno.ENOENT, "No such file or directory", "ffmpeg"),  # not on this machine
    MemoryError(),
    PhotoStoppedError("No preview made: reading it got stuck (nothing computed for 5 minutes)"),
    NoPhotoProcessError("The process that reads photos didn't start (exit 1)"),
    StalledError("ffmpeg made no progress for 300 s"),
    httpx.ConnectError("refused"),
    httpx.ReadTimeout("slow"),
    LumiverbAPIError("unknown", "HTTP 502 Bad Gateway", 502),
    LumiverbAPIError("unknown", "HTTP 413 Request Entity Too Large", 413),  # a proxy's limit: a person's to raise
    LumiverbAPIError("unauthorized", "no", 401),
    LumiverbAPIError("internal", "no", 500),
    # The storage's trouble, or a full disk's, as the readers pass it on.
    PhotoError("unable to call VipsForeignLoadJpegSource\nsource: read error\nunix error: Input/output error"),
    subprocess.CalledProcessError(1, FFPROBE.cmd, stderr=b"/mnt/a/clip.mov: Input/output error\n"),
    RuntimeError("ffmpeg made no preview of /mnt/a/clip.mov: av_interleaved_write_frame(): No space left on device"),
])
def test_storage_the_machine_and_the_api_arent(error: Exception) -> None:
    assert not own_doing(error)


def test_nothing_is_a_files_doing_while_the_disk_for_work_files_is_full(monkeypatch: pytest.MonkeyPatch) -> None:
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(failures.shutil, "disk_usage", lambda _: usage(10**12, 10**12, 5 * 1024**2))
    assert not own_doing(RuntimeError("Failed to extract poster frame"))


def test_an_error_is_said_short_with_the_file_by_its_path_in_the_library() -> None:
    path = Path("/mnt/a/clip.mov")
    assert in_words(FFPROBE, "Day 1/clip.mov", path) == (
        "moov atom not found; Day 1/clip.mov: Invalid data found when processing input")
    twice = PhotoError("unable to call VipsForeignLoadJpegSource\n  VipsJpeg: premature end of JPEG image\n"
                       "VipsJpeg: premature end of JPEG image\n")
    assert in_words(twice, "a.jpg") == (
        "unable to call VipsForeignLoadJpegSource; VipsJpeg: premature end of JPEG image")
    assert in_words(subprocess.CalledProcessError(3, ["/usr/bin/ffprobe", "x"]), "c.mov") == "ffprobe stopped with exit 3"
    assert in_words(RuntimeError(), "c.mov") == "RuntimeError"
    assert in_words(RuntimeError("a\x00b"), "c.mov") == "ab"
    long = in_words(RuntimeError("x" * 5000), "c.mov")
    assert len(long) == WORDS_UP_TO and long.endswith("…")


@pytest.mark.parametrize("name", ["it's.jpg", "both ' and \".jpg", "new\nline.jpg", "back\\slash.jpg", "odd \udcff.jpg"])
def test_where_a_library_is_on_the_server_is_never_said(name: str) -> None:
    """Python's own errors spell an odd name another way than it is."""
    path = Path("/srv/somewhere/photos") / "Day 1" / name
    for exc in (OSError(5, "Input/output error", str(path)), RuntimeError(f"unable to open {path}"),
                RuntimeError(f"unable to open {path}.part")):
        said = in_words(exc, f"Day 1/{name}", path)
        assert "somewhere" not in said and "Day 1/" in said


@pytest.mark.parametrize(("error", "cause"), [
    # As the readers said them on real damaged files.
    ("No preview made: it crashed the process reading it (SIGSEGV)", "Crashes the program that reads it"),
    ("No preview made: reading it never finished", "Takes too long to read"),
    ("No preview made: the system stopped the process reading it, most likely as the machine ran out of memory",
     "Not enough memory"),
    ("unable to call VipsForeignLoadJpegSource; VipsJpeg: premature end of JPEG image", "Part of the file is missing"),
    # A cut-off video is "invalid" too: missing says more.
    ("moov atom not found; cut short.mp4: Invalid data found when processing input", "Part of the file is missing"),
    ("notes.mov: Invalid data found when processing input", "Not a photo or video"),
    ("unable to call VipsForeignLoad; source is not in a known format", "Not a photo or video"),
    ("[Errno 5] Input/output error", "Drive trouble"),
    ("av_interleaved_write_frame(): No space left on device", "Disk full"),
    ("This folder couldn't be listed", "Folder can't be listed"),
    # Anything else in its reader's words, without the file's name; numbers stay (an exit code tells one from another).
    ("ffprobe stopped with exit 3", "ffprobe stopped with exit 3"),
    ("Day 1/clip.mov: no video stream (HTTP 403)", "no video stream (HTTP 403)"),
    ("clip.mov has no video stream", "the file has no video stream"),
    ("", "No reason given"),
])
def test_a_cause_is_the_same_words_for_every_file_it_happened_to(error: str, cause: str) -> None:
    assert cause_of(error, "Day 1/clip.mov") == cause


@pytest.mark.parametrize("name", ["a", "1", "Day 1/HTTP"])
def test_a_short_name_is_taken_out_only_where_it_stands_alone(name: str) -> None:
    assert cause_of(f"bad header 12 (HTTPS 401) in {name}", name) == "bad header 12 (HTTPS 401) in the file"


def test_a_cause_is_short_and_the_guide_explains_each() -> None:
    assert len(cause_of("x" * 300)) == CAUSE_UP_TO
    guide = (Path(__file__).parents[1] / "docs/guide/troubleshooting.md").read_text()
    assert [cause for cause, _ in CAUSES if f"| {cause} |" not in guide] == []
