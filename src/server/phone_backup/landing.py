"""The library's folder on the disk, as phone backup writes to it: the only code in Lumiverb that writes where originals
are (ADR-027, the exception to ADR-016 principle 1).

It adds files, and that's all it can do: nothing here opens a file that's there for writing, and the only name it
ever puts a file over is an empty one it made itself a moment before.

A file arrives in a hidden folder of the library's own, INCOMING, so it's on the disk it will stay on and moving it to
its name copies nothing. The scan never sees it there (a .part isn't a photo). INCOMING is made once, when a server
admin turns phone backup on, and never again by itself: when it isn't there, the drive isn't, and a phone is told so
instead of filling the empty folder a missing drive leaves behind.

A name is taken in two steps, because a network share has neither hard links nor a rename that refuses to replace
(macOS's SMB: ENOTSUP for both): an empty file is made at the name, which fails when anything is there, whatever its
case; then the finished file is renamed over that empty one.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
from collections.abc import Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from src.processing import originals
from src.server.phone_backup import hashes
from src.shared.readers import read_by_server

INCOMING = ".lumiverb-incoming"
_FILE_ID = re.compile(r"pfl_[0-9A-Z]{26}")
READ = 4 * 1024 * 1024


class AwayError(Exception):
    """The library's folder can't be written to now: its drive or share isn't connected, or refuses."""


class FullError(Exception):
    """The file would leave less free space than Lumiverb keeps."""


class ShortError(Exception):
    """The disk has less of a file than was counted: a folder put back from a backup, say."""


def reserve() -> int:
    """The free space, in bytes, a phone's file never takes."""
    from src.server.config import get_settings

    return int(get_settings().lumiverb_phone_reserve_gb * 1000**3)


class Landing:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.incoming = root / INCOMING

    @classmethod
    def of(cls, library: Mapping[str, Any]) -> Landing:
        """The library's folder here. Nothing is looked at yet: there() does."""
        from src.server.scheduler.settings import SchedulerSettings

        if not read_by_server(library) or library["status"] != "active":
            raise AwayError(f"This server doesn't read {library['name']}.")
        root = originals.where(library, SchedulerSettings().root_map)
        if root is None:
            raise AwayError(f"This server doesn't read {library['name']}.")
        return cls(root)

    def prepare(self) -> None:
        """Turning it on: INCOMING made, and a file written there and removed. AwayError says why not."""
        if not self.root.is_dir():
            raise AwayError(f"{self.root} isn't there.")
        try:
            self.incoming.mkdir(exist_ok=True)
            probe = self.incoming / f"check-{os.getpid()}"
            probe.write_bytes(b"")
            probe.unlink()
        except OSError as exc:
            raise AwayError(f"Lumiverb can't write to {self.root}: {(exc.strerror or str(exc)).lower()}.") from exc

    def there(self) -> None:
        """AwayError when the drive isn't. (Not Path.is_dir, to which a share that doesn't answer is just no folder.)"""
        try:
            os.listdir(self.incoming)
        except FileNotFoundError as exc:
            raise AwayError(f"{self.root} isn't connected.") from exc
        except OSError as exc:
            raise AwayError(f"{self.root} doesn't answer: {(exc.strerror or str(exc)).lower()}.") from exc

    def room(self, more: int) -> None:
        """FullError when `more` bytes don't fit beside the reserve."""
        try:
            free = shutil.disk_usage(self.incoming).free
        except OSError as exc:
            raise AwayError(f"{self.root} doesn't answer: {(exc.strerror or str(exc)).lower()}.") from exc
        if free - more < reserve():
            raise FullError(f"{self.root} is nearly full.")

    # -- A file on its way ----------------------------------------------------------------------

    def part(self, file_id: str) -> Path:
        if not _FILE_ID.fullmatch(file_id):
            raise ValueError(f"not a phone's file: {file_id!r}")
        return self.incoming / f"{file_id}.part"

    def open_part(self, file_id: str, keep: int) -> int:
        """The file's bytes so far, open to read and write, with nothing past `keep` in it. ShortError when there
        are fewer than that."""
        fd = os.open(self.part(file_id), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            if os.fstat(fd).st_size < keep:
                raise ShortError
            os.ftruncate(fd, keep)
        except BaseException:
            os.close(fd)
            raise
        return fd

    def drop_part(self, file_id: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            self.part(file_id).unlink()

    def parts(self) -> list[tuple[str, float]]:
        """Each file on its way here, by its id, and when it was last written."""
        found = []
        for entry in os.scandir(self.incoming):
            file_id, _, ext = entry.name.partition(".")
            if ext == "part" and _FILE_ID.fullmatch(file_id):
                with contextlib.suppress(FileNotFoundError):  # finished meanwhile
                    found.append((file_id, entry.stat().st_mtime))
        return found

    # -- What's on the disk ---------------------------------------------------------------------

    def _read(self, path: Path) -> Iterator[bytes]:
        """The file as the disk has it: not the copy in memory of what was just written, where that can be said."""
        with open(path, "rb", buffering=0) as f:
            if sys.platform == "darwin":
                import fcntl

                fcntl.fcntl(f.fileno(), fcntl.F_NOCACHE, 1)
            elif hasattr(os, "posix_fadvise"):
                os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            while data := f.read(READ):
                yield data

    def hash_of(self, path: Path, beat=lambda: None) -> tuple[str, int] | None:
        """The file's hash and size as the disk has them, or None when it isn't there, though the drive is
        (AwayError otherwise). `beat` is called as it reads."""
        def chunks() -> Iterator[bytes]:
            for data in self._read(path):
                beat()
                yield data

        try:
            return hashes.of(chunks())
        except (FileNotFoundError, NotADirectoryError):
            self.there()
            return None

    def at(self, rel_path: str) -> Path:
        return self.root / rel_path

    def size_at(self, rel_path: str) -> int | None:
        try:
            return os.lstat(self.at(rel_path)).st_size
        except (FileNotFoundError, NotADirectoryError):
            return None

    def stems(self, folder: str) -> set[str]:
        """The names in the folder, without their extensions, in one case."""
        try:
            return {Path(name).stem.casefold() for name in os.listdir(self.at(folder))}
        except FileNotFoundError:
            return set()

    # -- Its name -------------------------------------------------------------------------------

    def claim(self, rel_path: str) -> bool:
        """An empty file of ours at that name; False when something is there already."""
        path = self.at(rel_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644))
        except FileExistsError:
            return False
        return True

    def give_name(self, file_id: str, rel_path: str, taken: datetime | None) -> None:
        """The finished file, over the empty one claimed for it, and on the disk to stay."""
        part, path = self.part(file_id), self.at(rel_path)
        if taken is not None:
            with contextlib.suppress(OSError, OverflowError, ValueError):
                os.utime(part, (taken.timestamp(), taken.timestamp()))
        os.replace(part, path)
        flush_folder(path.parent)


def flush(fd: int, *, drive: bool = False) -> None:
    """What's written is the disk's. `drive`: the drive's own memory too (macOS's fsync leaves it there)."""
    if drive and sys.platform == "darwin":
        import fcntl

        try:
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            return
        except OSError:
            pass  # a share that doesn't take it
    os.fsync(fd)


def flush_folder(folder: Path) -> None:
    """The folder's names are the disk's, where a folder can be flushed (some shares say no)."""
    with contextlib.suppress(OSError):
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
