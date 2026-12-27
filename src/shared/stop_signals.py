"""Setting a threading.Event when a stop signal comes, without a deadlock.

A signal's Python handler runs in the main thread between any two of its
steps, including while that thread holds the lock Event.set() takes (inside
Event.wait(), which the main thread spends its time in). A handler that sets
the Event then waits on a lock its own thread holds, every later signal
piles another wait on top, and the process never stops. So the handler here
only writes a byte to a pipe; a thread of its own reads it and sets the
Event, taking the lock as any other thread would.

A process with no Event to set, one of a pool's, is ended out of its loop
instead (end_out_of): that waits on no lock, and lets go of those it held.
"""

from __future__ import annotations

import contextlib
import os
import signal
import threading
from collections.abc import Callable, Iterable
from types import FrameType


def set_on_signals(event: threading.Event, signals: Iterable[signal.Signals] = (signal.SIGTERM, signal.SIGINT)) -> None:
    """From now on each of `signals` sets `event` (soon after, from another
    thread). Call it from the main thread, as signal.signal must be."""
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, False)

    def handler(signum: int, frame: object) -> None:
        with contextlib.suppress(BlockingIOError):  # the pipe is full of stops already
            os.write(write_fd, b"\0")

    def setter() -> None:
        while os.read(read_fd, 1):
            event.set()

    threading.Thread(target=setter, name="stop-on-signal", daemon=True).start()
    for signum in signals:
        signal.signal(signum, handler)


def end_out_of(loop: Callable[..., object]) -> None:
    """From now on SIGTERM ends this process as any program ends, not on the spot, wherever it is in `loop` (a Python
    function it's running). Out of it the process is ending already (a pool tells an idle one to before it sends
    SIGTERM, and a stopping server sends one of its own): it goes on, never cut short halfway."""
    code = loop.__code__

    def handler(signum: int, frame: FrameType | None) -> None:
        while frame is not None:
            if frame.f_code is code:
                raise SystemExit(0)
            frame = frame.f_back

    signal.signal(signal.SIGTERM, handler)
