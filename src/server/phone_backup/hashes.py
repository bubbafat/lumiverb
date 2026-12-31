"""How the phone and the server say a file is the same: the SHA-256 of the SHA-256s (32 bytes each, in order) of its
16 MiB blocks, the last one shorter, as 64 lowercase hex digits. A file of one block is hashed twice, then.

Not the file's plain SHA-256, because that can't be put down and picked up: a file sent over days, in many requests,
to whichever of the API's processes answers, would have to be read again from its start to finish it (nine minutes
for a 60 GB video on a network share, past any request's patience). A block's hash is kept as the block arrives. S3
does the same for a file uploaded in parts.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable

BLOCK = 16 * 1024 * 1024
DIGEST = 32


class Blocks:
    """A file's block hashes, from its byte `at` on."""

    def __init__(self, at: int = 0) -> None:
        self.at = at
        self._block = hashlib.sha256()
        self._new: list[bytes] = []
        self._in_block = 0

    @staticmethod
    def begins(at: int) -> int:
        """Where the block holding byte `at` begins: what's before `at` in it is fed again (`again`)."""
        return at - at % BLOCK

    def again(self, data: bytes) -> None:
        """Bytes of the block `at` is in, from its beginning: counted already, hashed again."""
        self._block.update(data)
        self._in_block += len(data)

    def feed(self, data: bytes | memoryview) -> None:
        view = memoryview(data)
        while len(view):
            part = view[:BLOCK - self._in_block]
            self._block.update(part)
            self._in_block += len(part)
            self.at += len(part)
            view = view[len(part):]
            if self._in_block == BLOCK:
                self._whole()

    def _whole(self) -> None:
        self._new.append(self._block.digest())
        self._block, self._in_block = hashlib.sha256(), 0

    def end(self) -> None:
        """The file ends here: its last block, however short."""
        if self._in_block:
            self._whole()

    def take(self) -> bytes:
        """The hashes of the blocks made whole since the last take."""
        new, self._new = b"".join(self._new), []
        return new


def of_blocks(blocks: bytes) -> str:
    return hashlib.sha256(blocks).hexdigest()


def of(chunks: Iterable[bytes]) -> tuple[str, int]:
    """A whole file's hash and size, from its bytes in order."""
    made = Blocks()
    for chunk in chunks:
        made.feed(chunk)
    made.end()
    return of_blocks(made.take()), made.at
