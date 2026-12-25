"""Whether a photo's or video's file is cut off: its end is missing, as a copy that stopped leaves it.

Such a file is taken in like any other, since libvips and ffmpeg make a preview of what is there: a photo grey
from some row down, a video that says its whole length and stops early. Its own structure tells: it says where
its parts are, and one is past the end of the file. That is read here, never the picture, so a file costs a few
KB, whatever its size (a JPEG that doesn't end as one should is read whole).

- MP4, MOV, HEIC, AVIF, CR3 (ISO boxes): one of the boxes such a file is made of goes past the end. What follows
  the last box and isn't one is a camera's own data (Insta360, DJI): fine.
- JPEG: no end mark after its first scan. Only its first picture: a phone's second, small one after it isn't.
- PNG: its chunks don't reach IEND. WebP: shorter than it says.
- TIFF, and the RAW files that are one (DNG, ARW, NEF, CR2, ...): a strip, tile or JPEG of a picture past the end.
- RAF: its JPEG, or its data, past the end.

What a file is goes by its first bytes, not its name. Damage in the middle isn't seen: nothing says it's there.
Measured on 17,018 camera files, December 2026: one said to be cut off, and it was. A good file said to be cut off
is the worst mistake here: where a structure is only odd, it isn't a cut."""

from __future__ import annotations

import os
import struct
from collections.abc import Iterable
from pathlib import Path
from typing import BinaryIO

# Enough for any real file; past it, the file isn't one to judge (a made-up one could go on for ever).
MOST_PARTS = 200_000
MOST_DIRECTORIES = 200
MOST_VALUES = 1_000_000
_CHUNK = 1 << 20
_TAIL = 4096

_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8"
_END = b"\xff\xd9"
_RAF = b"FUJIFILMCCD-RAW "
# The first box of an ISO file; QuickTime's older ones start with one of the others.
_FIRST_BOXES = frozenset({b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot"})
# All a file is made of: only one of these past the end is a cut. Anything else there may be a camera's own data
# that happens to read as a box.
_ITS_BOXES = _FIRST_BOXES | {b"moof", b"mfra", b"meta", b"uuid", b"udta", b"styp", b"sidx", b"idat", b"PICT"}

# TIFF: the bytes a value takes, by its type; the tags that say where a picture's bytes are, and how many.
_WIDTH = {1: 1, 2: 1, 3: 2, 4: 4, 6: 1, 7: 1, 13: 4}
_WHERE = ((273, 279), (324, 325), (513, 514))  # strips, tiles, a JPEG
_SUB_DIRECTORIES = 330
_READ = frozenset(tag for pair in _WHERE for tag in pair) | {_SUB_DIRECTORIES}


class _ShortError(Exception):
    """The file ends inside something it says is there."""


class _UnclearError(Exception):
    """Not a structure this reads: nothing is said about the file."""


def is_cut_off(path: Path) -> bool | None:
    """True when the file's end is missing, False when it's all there, None when its structure doesn't say.
    An OSError reading it is the caller's."""
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        first = f.read(16)
        try:
            check = _check_for(first)
            if check is None:
                return None
            check(f, size)
        except _ShortError:
            return True
        except (_UnclearError, struct.error, OverflowError):
            return None
    return False


def _check_for(first: bytes):
    if first.startswith(_PNG):
        return _png
    if first.startswith(_JPEG):
        return _jpeg
    if first.startswith(_RAF):
        return _raf
    if first[:4] == b"RIFF" and first[8:12] == b"WEBP":
        return _webp
    if first[:4] in (b"II*\0", b"MM\0*"):
        return _tiff
    if first[4:8] in _FIRST_BOXES:
        return _boxes
    return None


def _at(f: BinaryIO, where: int, count: int) -> bytes:
    """count bytes from where; _ShortError when the file ends before them."""
    f.seek(where)
    data = f.read(count)
    if len(data) < count:
        raise _ShortError
    return data


def _inside(size: int, parts: Iterable[tuple[int, int]]) -> None:
    if any(length and start + length > size for start, length in parts):
        raise _ShortError


def _boxes(f: BinaryIO, size: int) -> None:
    at = 0
    for _ in range(MOST_PARTS):
        if at >= size:
            return
        f.seek(at)
        head = f.read(16)
        if len(head) < 8:
            return
        length, kind = struct.unpack(">I4s", head[:8])
        if length == 1:  # its length is the next 8 bytes
            length = struct.unpack(">Q", head[8:])[0] if len(head) == 16 else 16
        if length < 8:  # 0: to the end of the file, wherever that is; the rest: not a box
            return
        if at + length > size:
            if kind in _ITS_BOXES:
                raise _ShortError
            return
        at += length
    raise _UnclearError


def _jpeg(f: BinaryIO, size: int) -> None:
    f.seek(max(0, size - _TAIL))
    if f.read(_TAIL).rstrip(b"\0\r\n ").endswith(_END):
        return
    at = 2
    for _ in range(MOST_PARTS):  # its segments, up to its first scan: a thumbnail in one has an end mark too
        head = _at(f, at, 2)
        if head[0] != 0xFF:
            raise _UnclearError
        if head[1] == 0xFF:  # filler
            at += 1
            continue
        if head[1] == 0x01 or 0xD0 <= head[1] <= 0xD8:  # these have no length
            at += 2
            continue
        if head[1] == _END[1]:  # an end before any picture
            raise _UnclearError
        at += 2 + struct.unpack(">H", _at(f, at + 2, 2))[0]
        if head[1] == 0xDA:
            break
    else:
        raise _UnclearError
    f.seek(at)
    last = b""
    while chunk := f.read(_CHUNK):
        if _END in last + chunk:  # in a scan's own data FF is always followed by 00 or a restart mark
            return
        last = chunk[-1:]
    raise _ShortError


def _png(f: BinaryIO, size: int) -> None:
    at = len(_PNG)
    for _ in range(MOST_PARTS):
        length, kind = struct.unpack(">I4s", _at(f, at, 8))
        at += 12 + length  # its length, kind and checksum too
        if at > size:
            raise _ShortError
        if kind == b"IEND":
            return
    raise _UnclearError


def _webp(f: BinaryIO, size: int) -> None:
    # One byte less is fine: some writers count the last byte of padding and leave it out.
    _inside(size + 1, [(8, struct.unpack("<I", _at(f, 4, 4))[0])])


def _raf(f: BinaryIO, size: int) -> None:
    where = struct.unpack(">6I", _at(f, 84, 24))  # its JPEG, its tags, its sensor's data
    _inside(size, zip(where[::2], where[1::2], strict=True))


def _tiff(f: BinaryIO, size: int) -> None:
    order = "<" if _at(f, 0, 2) == b"II" else ">"
    # Where a directory is, and whether one is surely there: after a directory comes where the next one is, and some
    # writers leave that out or write anything there.
    todo = [(struct.unpack(order + "I", _at(f, 4, 4))[0], True)]
    seen: set[int] = set()
    pictures = False
    while todo:
        at, sure = todo.pop()
        if not at or at in seen:
            continue
        seen.add(at)
        if len(seen) > MOST_DIRECTORIES:
            raise _UnclearError
        try:
            after, values = _directory(f, order, at)
        except _ShortError:
            if sure:
                raise
            continue
        for starts, lengths in _WHERE:
            parts = list(zip(values.get(starts, ()), values.get(lengths, ()), strict=False))
            pictures = pictures or bool(parts)
            _inside(size, parts)
        todo += [(where, True) for where in values.get(_SUB_DIRECTORIES, ())[:MOST_DIRECTORIES]]
        todo.append((after, False))
    if not pictures:
        raise _UnclearError


def _directory(f: BinaryIO, order: str, at: int) -> tuple[int, dict[int, tuple[int, ...]]]:
    """Where the one after it is (0: none), and its values that say where things are."""
    count = struct.unpack(order + "H", _at(f, at, 2))[0]
    entries = _at(f, at + 2, 12 * count)
    after = f.read(4)
    where = {tag: (kind, n, raw) for tag, kind, n, raw in struct.iter_unpack(order + "HHI4s", entries) if tag in _READ}
    return (struct.unpack(order + "I", after)[0] if len(after) == 4 else 0,
            {tag: _values(f, order, *entry) for tag, entry in where.items()})


def _values(f: BinaryIO, order: str, kind: int, count: int, raw: bytes) -> tuple[int, ...]:
    if kind not in (3, 4, 13) or count > MOST_VALUES:
        return ()
    total = _WIDTH[kind] * count
    data = raw[:total] if total <= 4 else _at(f, struct.unpack(order + "I", raw)[0], total)
    return struct.unpack(f"{order}{count}{'H' if kind == 3 else 'I'}", data)
