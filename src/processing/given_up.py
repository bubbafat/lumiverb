"""When a program reading a file is given up on: ExifTool, ffprobe, ffmpeg taking one frame, and the processes photos
are opened in (src/processing/proxy/photo_process.py).

A file anyone may have made can send one round in circles, and a drive that's gone can leave it waiting for good. So
it's stopped after LUMIVERB_FILE_COMPUTING_MIN minutes of computing (the file's doing), or once it has computed nothing
at all for LUMIVERB_FILE_STUCK_MIN (its storage's, nearly always); both are this machine's settings
(src/processing/machine.py). Never for the time that passes: on a busy machine or a slow drive it takes as long as it
takes. ffmpeg making a preview or a render is watched by how far it has got instead (src/processing/video/ffmpeg_run.py).

Finding a video's speech and the built-in Whisper (src/processing/workers/transcripts) read what Lumiverb made itself,
however long: they're only ever stuck (until_done).
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from src.processing import machine, sandbox
from src.processing.video.ffmpeg_run import StalledError
from src.shared.secrets_env import without_secrets

# How many looks at a process that computes nothing before it's stuck. Looks, not a clock: a computer that slept
# meanwhile was only looked at once.
STALL_LOOKS = 20
# How long one that's killed has to go: one waiting for storage that's gone ends once that's back.
KILLED_SEC = 5.0


def computed(pid: int | None) -> str | None:
    """How much a process has computed, as the system says it: another answer once it has computed more. None when it
    doesn't say."""
    try:
        if sys.platform.startswith("linux"):  # utime and stime: the 12th and 13th after its name, "(...)"
            return " ".join(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[11:13])
        return subprocess.run(["/bin/ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=30, check=False).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


class Watch:
    """Looks at a process, STALL_LOOKS of them in `stall_sec`: whether it has computed nothing at all meanwhile."""

    def __init__(self, pid: int | None, stall_sec: float) -> None:
        self._pid = pid
        self.every = stall_sec / STALL_LOOKS
        self._before: str | None = None
        self._still = 0

    def stuck(self) -> bool:
        now = computed(self._pid)
        self._still = self._still + 1 if now is not None and now == self._before else 0
        self._before = now
        return self._still >= STALL_LOOKS


def how_it_ended(code: int | None) -> str:
    """How a process that died with a file ended, in words for the log (failures.py CAUSES knows them)."""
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


def run(command: Sequence[str], *, writes: str | Path = "", check: bool = False) -> subprocess.CompletedProcess[str]:
    """Runs a program that reads a file, as subprocess.run does (its output captured as text), without this process's
    secrets and with no network (sandbox.py; `writes` is the file it makes). One that computes too long, or that the
    file crashes, ends with a signal's code (below 0) and says how in its stderr. OSError when it's this machine's
    trouble: a StalledError when it's stuck or told to stop, or no such program."""
    here = machine.current()
    process = subprocess.Popen(
        sandbox.command(list(command), writes=writes, computing_sec=max(1, round(here.file_computing_min * 60))),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        errors="replace", env=without_secrets(os.environ),
    )
    out, err = until_done(process, command[0])
    code = process.returncode
    if code == -signal.SIGTERM:
        raise StalledError(f"{command[0]} was told to stop")
    if code < 0:
        err = "\n".join(filter(None, (err.strip(), how_it_ended(code))))
    if check and code != 0:
        raise subprocess.CalledProcessError(code, list(command), out, err)
    return subprocess.CompletedProcess(list(command), code, out, err)


def until_done(process: subprocess.Popen[str], name: str) -> tuple[str, str]:
    """What a process says (its output and errors, piped as text), however long it takes. One that computes nothing
    at all for LUMIVERB_FILE_STUCK_MIN is ended: StalledError, which calls it `name`."""
    minutes = machine.current().file_stuck_min
    watch = Watch(process.pid, minutes * 60)
    try:
        while True:
            try:
                return process.communicate(timeout=watch.every)
            except subprocess.TimeoutExpired:
                if watch.stuck():
                    raise StalledError(f"{name} got stuck (nothing computed for {minutes:g} minutes)") from None
    except BaseException:
        _end(process)
        raise


def _end(process: subprocess.Popen) -> None:
    process.kill()
    for pipe in (process.stdout, process.stderr):
        if pipe is not None:
            pipe.close()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(KILLED_SEC)
