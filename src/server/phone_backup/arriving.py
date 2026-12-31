"""A request's bytes, written as they come in and counted once they're on the disk.

Two senders can be at the same file: a request whose connection dropped can still be coming in when the phone goes on
with the file. So bytes are written where they belong in the file, never at its end: both send the same file, and
the same bytes twice in the same place are the same bytes. The later sender takes the file over, and the earlier one
hears so at its next word. Whatever went wrong between them, the file is read back from the disk before it's kept
(finishing.py).

Each few seconds what's written is flushed and then counted, with the hashes of its whole blocks, so a cut costs a
few seconds of sending, and what's counted is on the disk.
"""

from __future__ import annotations

import errno
import os
import secrets
import time

from sqlmodel import Session

from src.server.phone_backup import hashes, record
from src.server.phone_backup.landing import Landing, ShortError, flush
from src.shared.utils import utcnow

FLUSH_BYTES = 64 * 1024 * 1024
FLUSH_SEC = 2.0


class TakenOverError(Exception):
    """Another request sends this file now, or it isn't arriving any more."""


class GapError(Exception):
    """The bytes begin somewhere other than where the server is."""

    def __init__(self, received: int) -> None:
        super().__init__(f"The server has {received} bytes: send from there.")
        self.received = received


class TooBigError(Exception):
    """More bytes than the file was said to have."""


class Arriving:
    """One request's part of a file, from `offset`. Everything here blocks: call it off the event loop."""

    def __init__(self, session: Session, landing: Landing, file_id: str, offset: int) -> None:
        self._session, self._landing = session, landing
        self.file_id, self.writer = file_id, secrets.token_hex(8)
        landing.there()
        row = record.take(session, file_id, self.writer, offset)
        if row is None:
            raise TakenOverError
        if isinstance(row, int):
            raise GapError(row)
        landing.room(row["size"] - offset)
        self.size, self.at = row["size"], offset
        self._counted, self._flushed_at, self._blocks = offset, time.monotonic(), row["blocks"]
        try:
            self._fd = landing.open_part(file_id, offset)
        except ShortError:
            record.from_nothing(session, file_id, self.writer)
            raise GapError(0) from None
        self._hashes = hashes.Blocks(offset)
        begins = hashes.Blocks.begins(offset)
        try:
            while begins < offset:
                data = os.pread(self._fd, offset - begins, begins)
                if not data:
                    raise OSError(errno.EIO, "the disk has less of the file than it said")
                self._hashes.again(data)
                begins += len(data)
        except BaseException:
            self.drop()
            raise

    def write(self, data: bytes) -> None:
        if self.at + len(data) > self.size:
            raise TooBigError
        view = memoryview(data)
        at = self.at
        while view:
            n = os.pwrite(self._fd, view, at)
            view, at = view[n:], at + n
        self._hashes.feed(data)
        self.at = at
        if self.at - self._counted >= FLUSH_BYTES or time.monotonic() - self._flushed_at >= FLUSH_SEC:
            self.count()

    def count(self) -> None:
        """What's written is flushed, then counted. FullError when the disk is filling up."""
        if self.at == self._counted:
            return
        whole = self.at == self.size
        if whole:
            self._hashes.end()
        else:
            self._landing.room(self.size - self.at)
        flush(self._fd, drive=whole)
        new = self._hashes.take()
        if not record.progress(self._session, self.file_id, self.writer, self.at, new, utcnow()):
            raise TakenOverError
        self._blocks += new
        self._counted, self._flushed_at = self.at, time.monotonic()

    def close(self) -> bool:
        """The request is over: what it brought is counted. True when that was the last of the file."""
        try:
            self.count()
            return self.at == self.size and record.arrived(self._session, self.file_id, self.writer,
                                                           hashes.of_blocks(self._blocks))
        finally:
            self.drop()

    def drop(self) -> None:
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1
