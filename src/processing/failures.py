"""Why a scan couldn't take a file in, and whose doing that was.

A file that fails is tried again later, longer apart each time, and set aside
after a few failures of its own (the scheduler's: src/server/scheduler/scans.py).
Only its own count: a file that crashes its reader, or that no reader
understands, does so again tomorrow. Storage that's away, a full disk or the
API restarting says nothing about the file, and good photos mustn't be set
aside for it.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

# Less room than this for work files, and what failed for want of it isn't the file's doing.
ROOM_TO_WORK = 100 * 1024**2
# The API's answers that are about what was made of the file. (Not 413: a proxy's size limit, set by a person.)
REFUSED = frozenset({400, 422})
WORDS_UP_TO = 300
# ffmpeg's name for the part of it that speaks, with where that is in memory: "[mov,mp4 @ 0x78c2c2c000] ".
_FFMPEG_PART = re.compile(r"\[[^\]]* @ 0x[0-9a-f]+\]\s*")


@dataclass(frozen=True)
class FileFailure:
    """Why a file couldn't be taken in, and what it was then."""

    error: str = ""  # in its reader's words, the file named by its path in the library
    own: bool = False  # its own doing (own_doing)
    # Its size and modified time then: still so, it hasn't changed. None: not known, or this machine isn't allowed
    # to read it (that changing changes neither).
    seen: tuple[int, str | None] | None = None
    # Its content's hash, when the failure was its own: only its modified time changed, it's still the same.
    content_hash: str | None = None


def own_doing(exc: BaseException) -> bool:
    """Whether what went wrong is the file's own doing, as far as the error says: a crash, running the machine out
    of memory, computing without end, nothing a reader understands, or the server refusing what was made of it."""
    from src.processing.proxy.photo_process import NoPhotoProcessError, PhotoStoppedError
    from src.processing.video.ffmpeg_run import StalledError
    from src.producers.runner import api_error

    if api_error(exc):
        return getattr(exc, "status_code", None) in REFUSED
    # Stuck is storage that doesn't answer, nearly always. OSError: the file can't be read, or no ffmpeg.
    if isinstance(exc, (OSError, MemoryError, PhotoStoppedError, NoPhotoProcessError, StalledError)):
        return False
    return _room_to_work()


def _room_to_work() -> bool:
    try:
        return shutil.disk_usage(tempfile.gettempdir()).free >= ROOM_TO_WORK
    except OSError:
        return False


def in_words(exc: BaseException, rel_path: str, path: Path | None = None) -> str:
    """The error as a person reads it: short, each line once (libvips repeats itself), and the file by its path in
    the library, not where it is on this machine."""
    if isinstance(exc, subprocess.CalledProcessError):
        said = (exc.stderr or b"").decode(errors="replace") if isinstance(exc.stderr, bytes) else exc.stderr or ""
        text = said.strip() or f"{Path(str(exc.cmd[0])).name} stopped with exit {exc.returncode}"
    else:
        text = str(exc).strip() or type(exc).__name__
    if path is not None:
        text = text.replace(str(path), rel_path)
    lines = (" ".join(line.split()) for line in _FFMPEG_PART.sub("", text.replace("\x00", "")).splitlines())
    text = "; ".join(dict.fromkeys(line for line in lines if line))
    return text if len(text) <= WORDS_UP_TO else text[:WORDS_UP_TO - 1] + "…"
