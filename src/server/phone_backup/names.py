"""What a phone's file is called here: its own name, in a folder for the month it was taken (2026/2026-12/IMG_1234.HEIC).
A photo's files share their name (IMG_1234.HEIC, .DNG, .MOV), which is how other programs see they belong together; a
name that's taken gives the whole photo another (IMG_1234-2).

The name comes from the phone, so it's cleaned of anything a disk, a share or a shell would take for something else.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

from src.shared.file_extensions import SUPPORTED_EXTENSIONS

# Which of a photo's files it is, as the phone says it.
FILES = ("photo", "raw", "video", "audio", "live_video", "adjustments")
# What's kept: everything Lumiverb shows, and what a phone holds that it doesn't show yet, since a backup is of what's
# there. Nothing a computer would run.
EXTENSIONS = SUPPORTED_EXTENSIONS | {".aae", ".gif", ".avif", ".jp2", ".jxl", ".m4v", ".3gp", ".avi", ".mpg", ".m4a",
                                     ".caf"}
LONGEST = 100
# Windows, and a share it serves, refuse these as names, whatever follows the dot.
_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?")
_KEPT = set(" ._-+,()[]&=@~")


class NotKeptError(ValueError):
    """A kind of file phone backup doesn't take."""


def cleaned(name: str) -> tuple[str, str]:
    """A file's name as (stem, extension): "IMG_1234.HEIC" is ("IMG_1234", ".HEIC"). NotKeptError for an extension
    that isn't kept."""
    name = unicodedata.normalize("NFC", name).replace("\\", "/").rsplit("/", 1)[-1]
    stem, dot, ext = name.rpartition(".")
    if not dot or f".{ext.lower()}" not in EXTENSIONS:
        raise NotKeptError(ext[:20] if dot else "")
    stem = "".join(c if c.isalnum() or c in _KEPT else "_" for c in stem)
    stem = stem.strip(" .")[:LONGEST].strip(" .") or "photo"
    return (f"_{stem}" if _RESERVED.fullmatch(stem) else stem), f".{ext}"


def folder(taken: datetime | None, now: datetime) -> str:
    """The month's folder. `taken` is in the time zone the phone was in, so an evening's photo stays in its evening's
    month; one with no date, or one no camera could have, goes by the day it arrived."""
    when = taken if taken is not None and 1826 <= taken.year <= now.year + 1 else now
    return f"{when.year:04d}/{when.year:04d}-{when.month:02d}"


def numbered(stem: str, n: int) -> str:
    return stem if n == 1 else f"{stem}-{n}"
