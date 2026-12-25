"""Programs that open a file anyone may have made have no network: ExifTool, ffprobe, ffmpeg, and the processes photos
are opened in (src/processing/proxy/photo_process.py). A file made to take one over could send nothing out.

- Linux: a seccomp filter, no root needed: no socket of any kind. NVIDIA's decoding and encoding (cuda, h264_nvenc)
  needs local ones, so an ffmpeg using it may have those. What they may write is the service's
  (ProtectSystem=strict: the data folder and its own /tmp).
- A Mac, where they run as its owner, with all of their files: a sandbox profile. No network, no asking the Mac to
  open or run something else, and no writing but the one file asked for (a photo's process: a temporary folder).
  Apple calls the function deprecated, and browsers still use it.

Where the system can't do it (another processor, a container that forbids it), files are read without, and the log
says so once. LUMIVERB_FILE_SANDBOX=false turns it off.

Run as a script this file is what starts a program: it shuts itself in, then becomes it (the same process). So it
imports nothing of Lumiverb's: with only the standard library it adds about 10 ms.
"""

from __future__ import annotations

import ctypes
import os
import struct
import sys

SETTING = "LUMIVERB_FILE_SANDBOX"

# How a program is started: as it is, with no sockets, or with local ones only.
OPEN, NO_SOCKETS, LOCAL_SOCKETS = "open", "no-sockets", "local-sockets"

_MAC_PROFILE = b"""(version 1)
(allow default)
(deny network*)
(deny lsopen) (deny appleevent-send) (deny job-creation)
(deny file-write*)
(allow file-write* (literal "/dev/null") (literal (param "FILE")) (subpath (param "FOLDER")))"""

# Linux's numbers, by processor: its name in a filter, then socket(), seccomp() and io_uring_setup() (which opens
# sockets without socket()).
_LINUX = {"x86_64": (0xC000003E, 41, 317, 425), "aarch64": (0xC00000B7, 198, 277, 425)}
_X32 = 0x40000000  # x86-64's other way of numbering the same calls: refused whole
_AF_UNIX = 1


def shut_in(how: str = NO_SOCKETS, *, file: str = "", folder: str = "") -> None:
    """This process, all its threads and whatever it starts, for good. `file` and `folder` are what it may still
    write on a Mac. OSError when the system can't."""
    if how == OPEN:
        return
    if sys.platform == "darwin":
        _mac(file, folder)
    elif sys.platform.startswith("linux"):
        _linux(local=how == LOCAL_SOCKETS)
    else:
        raise OSError(f"no way to on {sys.platform}")


def _mac(file: str, folder: str) -> None:
    # Paths as the system knows them (/tmp is /private/tmp). None: one nothing can be written at.
    paths = [os.path.realpath(path) if path else "/dev/null" for path in (file, folder)]
    system = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    start = system.sandbox_init_with_parameters
    start.argtypes = [ctypes.c_char_p, ctypes.c_uint64, ctypes.POINTER(ctypes.c_char_p),
                      ctypes.POINTER(ctypes.c_char_p)]
    start.restype = ctypes.c_int
    given = (ctypes.c_char_p * 5)(b"FILE", os.fsencode(paths[0]), b"FOLDER", os.fsencode(paths[1]), None)
    why = ctypes.c_char_p()
    if start(_MAC_PROFILE, 0, given, ctypes.byref(why)) != 0:
        raise OSError(f"sandbox_init: {(why.value or b'refused').decode(errors='replace')}")


def _linux(*, local: bool) -> None:
    machine = os.uname().machine
    if machine not in _LINUX:
        raise OSError(f"no filter for {machine}")
    processor, socket, seccomp, io_uring_setup = _LINUX[machine]
    load, if_equal, if_at_least, answer = 0x20, 0x15, 0x35, 0x06
    number, called_by, first_argument = 0, 4, 16  # where each is in what a filter is shown
    allowed, refused, killed = 0x7FFF0000, 0x00050000 | 13, 0x80000000  # 13: EACCES
    # Each step: what to do, steps to skip when so, steps to skip when not, and its value.
    steps = [
        (load, 0, 0, called_by),
        (if_equal, 1, 0, processor),
        (answer, 0, 0, killed),
        (load, 0, 0, number),
        (if_at_least, 5, 0, _X32),
        (if_equal, 4, 0, io_uring_setup),
        (if_equal, 0, 2, socket),
        (load, 0, 0, first_argument),
        (if_equal, 0, 1, _AF_UNIX if local else 0xFFFFFFFF),
        (answer, 0, 0, allowed),
        (answer, 0, 0, refused),
    ]
    code = ctypes.create_string_buffer(b"".join(struct.pack("HBBI", *step) for step in steps))

    class Filter(ctypes.Structure):
        _fields_ = [("steps", ctypes.c_ushort), ("code", ctypes.c_void_p)]

    libc = ctypes.CDLL(None, use_errno=True)
    set_no_new_privs, set_filter, all_threads = 38, 1, 1
    if libc.prctl(set_no_new_privs, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "no_new_privs refused")
    program = Filter(len(steps), ctypes.addressof(code))
    if libc.syscall(ctypes.c_long(seccomp), ctypes.c_long(set_filter), ctypes.c_long(all_threads),
                    ctypes.byref(program)) != 0:
        raise OSError(ctypes.get_errno(), "seccomp refused")


def works() -> bool:
    """Whether programs are shut in here: the setting's on, and the system can. Said in the log, once, when not."""
    import logging
    import subprocess

    from src.shared.secrets_env import without_secrets

    global _works
    if _works is None:
        logger = logging.getLogger(__name__)
        if os.environ.get(SETTING, "").strip().lower() in ("0", "false", "no", "off"):
            logger.info("Programs that read photos and videos have the network: %s is off", SETTING)
            _works = False
        else:
            tried = subprocess.run([sys.executable, "-I", "-S", os.path.abspath(__file__)], capture_output=True,
                                   text=True, timeout=60, check=False, env=without_secrets(os.environ))
            _works = tried.returncode == 0
            if not _works:
                said = tried.stderr.strip().splitlines()
                logger.warning("Programs that read photos and videos can't be kept off the network here, and are run "
                               "without that (%s)", said[-1] if said else f"exit {tried.returncode}")
    return _works


_works: bool | None = None


def command(program: list[str], *, writes: str | os.PathLike[str] = "", local_sockets: bool = False,
            computing_sec: int = 0) -> list[str]:
    """The command that starts `program` (a program's name and its arguments) shut in: `writes` is the file it makes.
    With `computing_sec`, the system stops it (SIGXCPU) once it has computed for so long. FileNotFoundError when
    there's no such program."""
    import shutil

    found = shutil.which(program[0])
    if found is None:  # said here: the starter could only say it to stderr
        raise FileNotFoundError(f"{program[0]} isn't installed")
    how = OPEN if not works() else LOCAL_SOCKETS if local_sockets else NO_SOCKETS
    if how == OPEN and not computing_sec:
        return [found, *program[1:]]
    return [sys.executable, "-I", "-S", os.path.abspath(__file__), str(computing_sec), how, os.fspath(writes), found,
            *program[1:]]


def _become(computing_sec: str, how: str, writes: str, *program: str) -> None:
    import resource
    import signal

    if int(computing_sec):  # soft: at it the system sends SIGXCPU, which says why it ended
        _, hard = resource.getrlimit(resource.RLIMIT_CPU)
        most = int(computing_sec) if hard == resource.RLIM_INFINITY else min(int(computing_sec), hard)
        resource.setrlimit(resource.RLIMIT_CPU, (most, hard))
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # Python ignores it, and a program it becomes would too
    shut_in(how, file=writes)
    os.execv(program[0], program)


def _try() -> None:
    import socket

    shut_in()
    try:
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM).connect(("127.0.0.1", 9))  # sends nothing
    except PermissionError:
        return
    raise SystemExit("the network still answers")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        _try()
    else:
        _become(*sys.argv[1:])
