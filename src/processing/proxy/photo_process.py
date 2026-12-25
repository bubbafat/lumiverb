"""Original photos are opened in processes of their own.

A photo's preview is made by C libraries (libvips, libraw, libheif, Pillow's)
reading a file anyone may have made. One that crashes them, or takes all the
machine's memory, takes the process they run in with it. In the scheduler's
own, that stopped all processing; and as a scan's failures are remembered
when it ends, each restart met the same photo again, for ever.

So a scan (src/processing/scan.py) has the previews made here: a few
processes, one photo at a time in each, kept from photo to photo and let go
of when the scan has made its previews. A process that dies takes one photo
with it, and which one is known: that photo fails like any other (its retry,
the scheduler's back-off), another process takes its place, and the scan goes
on.

- Out of memory: on Linux each process asks to be the first the system kills
  (its oom_score_adj), before the scheduler, the API or PostgreSQL. The
  scheduler's unit says OOMPolicy=continue (deploy-api.sh, update-api.sh):
  systemd otherwise stops the whole service for one process killed so.
- A photo that never finishes: stopped after 15 minutes of computing, or once
  its process has computed nothing at all for 5 (stuck, or its storage is);
  both are this machine's settings (src/processing/machine.py). Never for the
  time that passes: a busy machine's photos, however slow, aren't given up on
  (the rule ffmpeg has: src/processing/video/ffmpeg_run.py).
- Each has none of the environment's secrets, and closes its memory to its
  user's other processes, as the scheduler does (src/shared/secrets_env.py).

Lumiverb's own previews are read where they're used: they were made here.
"""

from __future__ import annotations

import contextlib
import multiprocessing as mp
import os
import queue
import signal
import struct
import subprocess
import sys
from collections.abc import Callable
from functools import partial
from multiprocessing.connection import Connection
from pathlib import Path

from src.processing.libvips import pyvips
from src.processing.machine import PHOTO_COMPUTING_MIN, PHOTO_STUCK_MIN
from src.processing.proxy.proxy_gen import PROXY_JPEG_QUALITY, generate_proxy_bytes

# How many looks at a process that computes nothing before it's stuck. Looks, not a clock: a computer that slept
# meanwhile was only looked at once.
STALL_LOOKS = 20
# A process per this much of the machine's memory, at most: four big photos at once can take several GB each.
MEMORY_EACH = 2 * 1024**3
# How long a process that's let go of has to end by itself.
CLOSE_SEC = 5.0

# What makes a preview: (the photo, jpeg_quality=) -> the JPEG, and the photo's width and height.
Make = Callable[..., tuple[bytes, int, int]]

# What a process answers, as bytes (never a pickle: what read a stranger's file isn't trusted with one): MADE, the
# photo's width and height, and the JPEG; or FAILED and why.
MADE, FAILED = b"+", b"-"
SIZE = struct.Struct(">II")


class PhotoError(RuntimeError):
    """No preview could be made of a photo: why, as its reader said it."""


class PhotoDiedError(PhotoError):
    """The process reading a photo died with it."""


class PhotoStoppedError(PhotoDiedError):
    """The process reading a photo was stopped through no fault of the photo's, most likely: it computed nothing for
    so long (its storage hangs), or it was told to end (Lumiverb restarting)."""


class NoPhotoProcessError(PhotoError):
    """No process to read photos in could be started: this machine's trouble, no photo's."""


def processes_here(most: int) -> int:
    """How many photos are opened at once on this machine: `most`, or fewer on a small one."""
    try:
        memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError):  # a system that doesn't say
        return most
    return max(1, min(most, round(memory / MEMORY_EACH)))


def _start_child() -> None:
    """The process as it starts: first in line when memory runs out, no secrets, and Ctrl-C left to the scan."""
    from src.shared import secrets_env

    signal.signal(signal.SIGINT, signal.SIG_IGN)
    with contextlib.suppress(OSError):  # Linux. Before not_dumpable, which makes the file root's.
        Path("/proc/self/oom_score_adj").write_text("1000")
    secrets_env.forget()
    secrets_env.not_dumpable()
    pyvips.cache_set_max(0)  # each photo is opened once: what libvips keeps for a second time only holds memory


def _limit_computing(seconds: float) -> None:
    """The system stops this process (SIGXCPU) once it has computed for `seconds` more than it has so far."""
    import resource

    used = resource.getrusage(resource.RUSAGE_SELF)
    _, hard = resource.getrlimit(resource.RLIMIT_CPU)
    limit = int(used.ru_utime + used.ru_stime + seconds) + 1
    resource.setrlimit(resource.RLIMIT_CPU, (limit if hard == resource.RLIM_INFINITY else min(limit, hard), hard))


def _computed(pid: int | None) -> str | None:
    """How much a process has computed, as the system says it: another answer once it has computed more. None when it
    doesn't say."""
    try:
        if sys.platform.startswith("linux"):  # utime and stime: the 12th and 13th after its name, "(...)"
            return " ".join(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[11:13])
        return subprocess.run(["/bin/ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=30, check=False).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _child(asked: Connection, make: Make, cpu_sec: float) -> None:
    """In the process: a preview of each photo asked for, until the scan lets go of it or is gone."""
    _start_child()
    try:
        asked.send_bytes(MADE)  # started
        while True:
            path, jpeg_quality = asked.recv()
            _limit_computing(cpu_sec)
            try:
                jpeg, width, height = make(Path(path), jpeg_quality=jpeg_quality)
                answer = MADE + SIZE.pack(width, height) + jpeg
            except Exception as exc:  # noqa: BLE001 — the photo's: said to the scan
                answer = FAILED + (str(exc) or type(exc).__name__).encode(errors="replace")
            asked.send_bytes(answer)
    except (EOFError, OSError):
        pass


def _how(code: int | None) -> str:
    """How a process that died with a photo ended, in words for the log."""
    if code == -signal.SIGKILL:
        return "the system stopped the process reading it, most likely as the machine ran out of memory"
    if code == -signal.SIGXCPU:
        return "reading it never finished"
    if code == -signal.SIGTERM:
        return "the process reading it was told to stop"
    if code is not None and code < 0:
        try:
            name = signal.Signals(-code).name
        except ValueError:
            name = f"signal {-code}"
        return f"it crashed the process reading it ({name})"
    return f"the process reading it ended (exit {code})"


class _Process:
    """One process, one photo at a time."""

    def __init__(self, make: Make, cpu_sec: float, stall_sec: float) -> None:
        self._stall_sec = stall_sec
        # A fresh process, never a fork: this one runs threads.
        context = mp.get_context("spawn")
        self._photos, theirs = context.Pipe()
        self._process = context.Process(target=_child, args=(theirs, make, cpu_sec), name="photo", daemon=True)
        try:
            self._process.start()
        except BaseException:
            self._photos.close()
            raise
        finally:
            theirs.close()  # only the process holds its end: it gone, reading ours says so
        try:
            self._answer()
        except (EOFError, OSError):  # gone, or stuck (a TimeoutError is an OSError)
            raise NoPhotoProcessError(
                f"The process that reads photos didn't start (exit {self.close()})") from None

    @property
    def alive(self) -> bool:
        return self._process.is_alive()

    def _answer(self) -> bytes:
        """What it says, however long it takes. EOFError when it's gone; TimeoutError when it's stuck."""
        before, still = None, 0
        while not self._photos.poll(self._stall_sec / STALL_LOOKS):
            now = _computed(self._process.pid)
            still = still + 1 if now is not None and now == before else 0
            before = now
            if still >= STALL_LOOKS:
                raise TimeoutError
        return self._photos.recv_bytes()

    def preview(self, path: Path, jpeg_quality: int) -> tuple[bytes, int, int]:
        try:
            self._photos.send((str(path), jpeg_quality))
            answer = self._answer()
        except TimeoutError:
            self._process.kill()
            self.close()
            raise PhotoStoppedError("No preview made: reading it got stuck (nothing computed for "
                                    f"{self._stall_sec / 60:g} minutes)") from None
        except (EOFError, OSError):
            code = self.close()
            died = PhotoStoppedError if code == -signal.SIGTERM else PhotoDiedError
            raise died(f"No preview made: {_how(code)}") from None
        if answer[:1] != MADE:
            raise PhotoError(answer[1:].decode(errors="replace"))
        return answer[1 + SIZE.size:], *SIZE.unpack_from(answer, 1)

    def close(self) -> int | None:
        """End it, by force when it doesn't by itself. How it ended."""
        self._photos.close()  # it reads the end, and ends
        self._process.join(CLOSE_SEC)
        if self._process.is_alive():
            self._process.kill()
            self._process.join(CLOSE_SEC)  # one waiting for storage that's gone ends once that's back
        return self._process.exitcode


class PhotoProcesses:
    """The processes a scan's photos are opened in, `most` of them
    (processes_here); each starts when it's first needed. Any number of
    threads may ask: when every process has a photo, the next to ask waits.
    A context manager: the processes end with it, so the threads must have
    ended before (close waits for every process to be given back)."""

    def __init__(self, most: int, *, make: Make = generate_proxy_bytes,
                 cpu_sec: float = PHOTO_COMPUTING_MIN * 60, stall_sec: float = PHOTO_STUCK_MIN * 60) -> None:
        self._start = partial(_Process, make, cpu_sec, stall_sec)
        # A process each, or None: one to start.
        # The last one used is taken first, so none is started while one waits.
        self._free: queue.LifoQueue[_Process | None] = queue.LifoQueue()
        self._most = most
        for _ in range(most):
            self._free.put(None)

    def __enter__(self) -> PhotoProcesses:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def start(self) -> None:
        """Start the first now: PhotoError when it can't, before any photo is tried. (One that can't start later,
        in preview, fails the photo it was for, which its retry takes in.)"""
        process = self._free.get()
        try:
            process = process or self._start()
        finally:
            self._free.put(process)

    def preview(self, path: Path, jpeg_quality: int = PROXY_JPEG_QUALITY) -> tuple[bytes, int, int]:
        """A photo's preview (proxy_gen.generate_proxy_bytes, in a process of
        its own): the JPEG, and the photo's width and height. PhotoError when
        none can be made; PhotoDiedError, one too, when the process died with it."""
        process = self._free.get()
        try:
            if process is not None and not process.alive:  # it died waiting (out of memory, say): no photo's fault
                process.close()
                process = None
            process = process or self._start()
            return process.preview(path, jpeg_quality)
        except PhotoDiedError:
            process = None
            raise
        except PhotoError:
            raise
        except BaseException:  # its answer may still come: never taken for the next photo's
            if process is not None:
                process.close()
                process = None
            raise
        finally:
            self._free.put(process)

    def close(self) -> None:
        """End them. Only once no thread is asking for a preview."""
        for process in [self._free.get() for _ in range(self._most)]:
            if process is not None:
                process.close()
            self._free.put(None)
