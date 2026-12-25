"""Why a scan couldn't take a file in, and whose doing that was.

A file that fails is tried again later, longer apart each time, and skipped
after a few failures of its own (the scheduler's: src/server/scheduler/scans.py).
Only its own count: a file that crashes its reader, or that no reader
understands, does so again tomorrow. Storage that's away, a full disk or the
API restarting says nothing about the file, and good photos mustn't be
skipped for it.
"""

from __future__ import annotations

import errno
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from src.shared.path_filter import has_control_character

# Less room than this for work files, and what failed for want of it isn't the file's doing.
ROOM_TO_WORK = 100 * 1024**2
# The API's answers that are about what was made of the file. (Not 413: a proxy's size limit, set by a person.)
REFUSED = frozenset({400, 422})
WORDS_UP_TO = 300
# ffmpeg's name for the part of it that speaks, with where that is in memory: "[mov,mp4 @ 0x78c2c2c000] ".
_FFMPEG_PART = re.compile(r"\[[^\]]* @ 0x[0-9a-f]+\]\s*")
# Half a character: what Python makes of a byte in a name that isn't UTF-8.
_NOT_UTF8 = re.compile(r"[\ud800-\udfff]")
# A path the server's rule refuses is never sent (as long as Linux's PATH_MAX).
MAX_PATH = 4096


@dataclass(frozen=True)
class FileFailure:
    """Why a file couldn't be taken in, and what it was then."""

    error: str = ""  # in its reader's words, the file named by its path in the library
    own: bool = False  # its own doing (own_doing)
    # Its size and modified time then. None: a folder, or this machine isn't allowed to read it.
    seen: tuple[int, str | None] | None = None
    # When its drive last saw anything about it change (ctime): a good copy put back with the old one's size and
    # modified time (a backup's restore) shows only here.
    changed: float | None = None
    # Its content's hash, when the failure was its own: only its modified time changed, it's still the same.
    content_hash: str | None = None


def own_doing(exc: BaseException) -> bool:
    """Whether what went wrong is the file's own doing, as far as the error says: a crash, running the machine out
    of memory, computing without end, nothing a reader understands, or the server refusing what was made of it."""
    from src.processing.proxy.photo_process import NoPhotoProcessError, PhotoStoppedError
    from src.producers.runner import api_error

    if api_error(exc):
        return getattr(exc, "status_code", None) in REFUSED
    # OSError: the file can't be read, no ffmpeg, or one that got stuck (StalledError: storage that doesn't answer,
    # nearly always).
    if isinstance(exc, (OSError, MemoryError, PhotoStoppedError, NoPhotoProcessError)):
        return False
    said = _said(exc).lower()
    return not any(trouble in said for trouble in _STORAGE_SAYS) and _room_to_work()


# What ffmpeg and libvips pass on when it's a drive's trouble, or a full one's.
_STORAGE_SAYS = tuple(os.strerror(e).lower() for e in (errno.EIO, errno.ENOSPC, errno.ESTALE, errno.ETIMEDOUT))


def _said(exc: BaseException) -> str:
    """What a reader said went wrong."""
    if isinstance(exc, subprocess.CalledProcessError):
        said = exc.stderr or ""
        return said.decode(errors="replace") if isinstance(said, bytes) else said
    return str(exc)


def _room_to_work() -> bool:
    try:
        return shutil.disk_usage(tempfile.gettempdir()).free >= ROOM_TO_WORK
    except OSError:
        return False


def in_words(exc: BaseException, rel_path: str, path: Path | None = None) -> str:
    """The error as a person reads it: short, each line once (libvips repeats itself), and the file by its path in
    the library, not where it is on this machine."""
    text = _said(exc).strip()
    if not text:
        text = (f"{Path(str(exc.cmd[0])).name} stopped with exit {exc.returncode}"
                if isinstance(exc, subprocess.CalledProcessError) else type(exc).__name__)
    if path is not None:
        text = text.replace(str(path), rel_path)
        # An odd name (a line break, both kinds of quotes) isn't said as it is: the library's folder still goes.
        folder = str(path).removesuffix(rel_path)
        if folder != str(path) and folder.strip("/"):
            text = text.replace(folder, "")
    lines = (" ".join(line.split()) for line in _FFMPEG_PART.sub("", text.replace("\x00", "")).splitlines())
    text = "; ".join(dict.fromkeys(line for line in lines if line))
    return text if len(text) <= WORDS_UP_TO else text[:WORDS_UP_TO - 1] + "…"


# What went wrong, in plain words, by what the readers say: the error log counts files by these, and the guide
# explains each (docs/guide/troubleshooting.md, Skipped files). The first that fits: a cut-off video is also "invalid".
CAUSES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Crashes the program that reads it", ("it crashed the process reading it",)),
    ("Takes too long to read", ("reading it never finished",)),
    ("Not enough memory", ("ran out of memory", "cannot allocate memory", "out of memory")),
    ("Folder can't be listed", ("this folder couldn't be listed",)),
    ("Drive trouble", tuple(os.strerror(e).lower() for e in (errno.EIO, errno.ESTALE, errno.ETIMEDOUT))),
    ("Disk full", (os.strerror(errno.ENOSPC).lower(),)),
    ("Part of the file is missing", ("premature end", "moov atom not found", "truncated", "unexpected end")),
    ("Not a photo or video", ("not in a known format", "not a known file format", "cannot identify image",
                              "unknown format", "invalid data found when processing input")),
)
CAUSE_UP_TO = 100


def name_cause(rel_path: str) -> str:
    """Why a file or folder is left out for its name, or the server would refuse it (io_utils.check_rel_path)."""
    if _NOT_UTF8.search(rel_path):
        return "Name isn't UTF-8 text"
    if has_control_character(rel_path):
        return "Line break or hidden character in the name"
    if "\\" in rel_path:
        return "Backslash in the name"
    if len(rel_path) > MAX_PATH:
        return "Path is too long"
    return "Name looks like a drive letter"


def readable_name(rel_path: str) -> str:
    """A path as it can be shown, sent and stored: a line break as \\n, another control character or a byte that
    isn't UTF-8 as \\x and its number."""
    return "".join(c if not has_control_character(c)
                   else f"\\x{ord(c) - 0xDC00:02x}" if "\udc80" <= c <= "\udcff"
                   else c.encode("unicode_escape").decode() for c in rel_path)


def cause_of(error: str, rel_path: str = "") -> str:
    """What went wrong, the same words for every file it happened to: one of CAUSES, else what its reader said
    without the file's name."""
    said = error.lower()
    for cause, signs in CAUSES:
        if any(sign in said for sign in signs):
            return cause
    text = error
    for name in filter(None, (rel_path, rel_path.rpartition("/")[2])):
        # On its own only: a file named "a" isn't every a in the sentence.
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "the file", text)
    text = text.removeprefix("the file: ")
    if not text:
        return "No reason given"
    return text if len(text) <= CAUSE_UP_TO else text[:CAUSE_UP_TO - 1] + "…"
