"""The JPEGs a camera wrote into its raw file, found without a raw library.

Most cameras' raw files are TIFFs: a short header, then directories of tags
(IFDs) that say where each picture in the file is. Besides the sensor's data
a camera writes a JPEG or two there: a full-size one, a preview, a thumbnail.
rawpy hands the largest over (proxy_gen), but only from a file LibRaw can
open, and a new camera's raw, or a new compression's, is one it can't until
LibRaw learns it. Then the directories are read here, so that photo has its
preview meanwhile, made of the camera's own JPEG.

A JPEG is named by JPEGInterchangeFormat and its length (Sony, Nikon, the
thumbnail of most), or is the one strip of a JPEG-compressed directory
(Canon's CR2, a DNG's previews). The chain of directories is followed, and
each one's SubIFDs; nothing a maker keeps in notes of its own.

Such a JPEG is stored as the sensor was held and often says nothing of which
way is up: the raw's first directory does (orientation), for all its pictures.

The file may be anyone's. Directories alone are read, a bounded number of
them (IFDS) and of tags in each (ENTRIES); a place a tag names is taken only
if it lies within the file and a JPEG starts there; and what's returned is
where the JPEGs are, not their bytes (proxy_gen has libvips read them in
pieces).
"""

from __future__ import annotations

import os
import struct
from typing import BinaryIO

IFDS = 32  # directories read in one file, at most: a camera's raw has under ten
ENTRIES = 512  # tags read in one directory, at most: the fullest have about a hundred
JPEGS = 3  # how many are returned, the largest: a camera writes three (full size, preview, thumbnail)

_COMPRESSION, _STRIP_START, _STRIP_BYTES = 0x0103, 0x0111, 0x0117
_ORIENTATION = 0x0112
_SUB_IFDS, _JPEG_START, _JPEG_BYTES = 0x014A, 0x0201, 0x0202
_JPEG_COMPRESSED = (6, 7)  # JPEG as TIFF 6 had it, and as it has been since
_SHORT, _LONG, _IFD = 3, 4, 13
_STARTS_A_JPEG = b"\xff\xd8\xff"


def find(file: BinaryIO) -> list[tuple[int, int]]:
    """Where the JPEGs in the raw open as `file` are: (start, length) in bytes, the largest first, JPEGS of them at
    most. [] for a file that isn't a TIFF or names none. Each lies wholly within the file and starts as a JPEG does:
    whether it decodes is for its reader to say."""
    start = _start(file)
    if start is None:
        return []
    size, order, first = start
    todo, seen, named = [first], set(), set()
    while todo and len(seen) < IFDS:
        at = todo.pop(0)
        if at in seen:  # a chain that comes back to where it has been
            continue
        seen.add(at)
        tags, more = _directory(file, at, size, order)
        todo += more
        if _JPEG_START in tags and _JPEG_BYTES in tags:
            named.add((tags[_JPEG_START], tags[_JPEG_BYTES]))
        if tags.get(_COMPRESSION) in _JPEG_COMPRESSED and _STRIP_START in tags and _STRIP_BYTES in tags:
            named.add((tags[_STRIP_START], tags[_STRIP_BYTES]))
    jpegs = [(start, length) for start, length in named
             if 0 < length <= size - start and _read(file, start, len(_STARTS_A_JPEG), size) == _STARTS_A_JPEG]
    return sorted(jpegs, key=lambda jpeg: jpeg[1], reverse=True)[:JPEGS]


def orientation(file: BinaryIO) -> int:
    """Which way up the raw open as `file` says its pictures are: its first directory's EXIF orientation, 1 to 8.
    1, as stored, when it says none or the file isn't a TIFF."""
    start = _start(file)
    if start is None:
        return 1
    size, order, first = start
    said = _directory(file, first, size, order)[0].get(_ORIENTATION, 1)
    return said if 1 <= said <= 8 else 1


def _start(file: BinaryIO) -> tuple[int, str, int] | None:
    """A TIFF's size, byte order and where its first directory is; None for a file that isn't one."""
    size = os.fstat(file.fileno()).st_size
    head = _read(file, 0, 8, size)
    if head is None or head[:4] not in (b"II*\0", b"MM\0*"):
        return None
    order = "<" if head[:2] == b"II" else ">"
    return size, order, struct.unpack(order + "I", head[4:])[0]


def _directory(file: BinaryIO, at: int, size: int, order: str) -> tuple[dict[int, int], list[int]]:
    """The directory at `at`: its tags that hold one number each (the ones read here do), and where the directories
    it names are (the next in the chain, its SubIFDs). Nothing of one that doesn't lie within the file."""
    counted = _read(file, at, 2, size)
    count = struct.unpack(order + "H", counted)[0] if counted else 0
    entries = _read(file, at + 2, 12 * min(count, ENTRIES), size)
    if entries is None:
        return {}, []
    tags: dict[int, int] = {}
    more: list[int] = []
    for i in range(0, len(entries), 12):
        tag, kind, n = struct.unpack(order + "HHI", entries[i:i + 8])
        field = entries[i + 8:i + 12]
        if kind == _SHORT and n == 1:
            tags.setdefault(tag, struct.unpack(order + "H", field[:2])[0])
        elif kind in (_LONG, _IFD) and n == 1:
            tags.setdefault(tag, struct.unpack(order + "I", field)[0])
        elif kind in (_LONG, _IFD) and tag == _SUB_IFDS and 1 < n <= IFDS:  # several: listed where the field says
            listed = _read(file, struct.unpack(order + "I", field)[0], 4 * n, size)
            more += struct.unpack(order + "I" * n, listed) if listed else ()
    if _SUB_IFDS in tags:
        more.append(tags[_SUB_IFDS])
    following = _read(file, at + 2 + 12 * count, 4, size)
    if following and (next_at := struct.unpack(order + "I", following)[0]):
        more.append(next_at)
    return tags, more


def _read(file: BinaryIO, at: int, count: int, size: int) -> bytes | None:
    """`count` bytes of the file from `at`; None unless they all lie within it."""
    if count <= 0 or at + count > size:
        return None
    file.seek(at)
    data = file.read(count)
    return data if len(data) == count else None
