#!/usr/bin/env python3
"""What work on Lumiverb leaves behind on a Mac: a report. It deletes nothing by itself.

    .venv/bin/python scripts/leftovers.py                  # the report
    .venv/bin/python scripts/leftovers.py --remove FOLDER  # one folder in a Claude session's scratch folder
                                          [--ignored-too]  # and the files in it that git ignores

Sizes are what deleting would give back. macOS's copies share their blocks until one changes, so what `du` adds up
can be several times more: here only blocks nothing else uses are counted.

--remove refuses a folder a program has open, or one holding a repository with changes that aren't committed, a stash,
commits that are on no remote, or files git ignores that aren't simply built again (an .env, a data folder): those it
names, and deletes when told to. A session's folder can outlive it (a restarted session goes on using the old one), so
nothing here takes "the session ended" to mean the folder is done with.

scripts/update_mac.py ends with this report. A line starts with "!" when it's past what's usual: LIMITS.
"""

from __future__ import annotations

import argparse
import ctypes
import functools
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from src.processing.workers.faces import coreml_leftovers as faces  # noqa: E402

GB = 2**30
# Past these a line is marked: GB of scratch folders, of test runs and of Docker's unused volumes; Lumiverb versions.
LIMITS = {"scratch": 10.0, "tests": 2.0, "volumes": 2.0, "versions": 2}
# Scratch folders smaller than this aren't named.
NAMED_GB = 0.5
# What git ignores and a build or a tool makes again.
MADE_AGAIN = re.compile(r"(^|/)(node_modules|\.?venv|__pycache__|\.(pytest|ruff|mypy)_cache|dist|build|\.build|\.vite|"
                        r"DerivedData|[^/]+\.(egg-info|xcodeproj|tsbuildinfo|pyc)|\.DS_Store)/?$")


class Line(NamedTuple):
    text: str
    past: bool = False


def run(*command: str) -> str:
    """What a command prints; nothing when it isn't here or fails (Docker not running, say)."""
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


# ---------------------------------------------------------------------------
# Sizes
# ---------------------------------------------------------------------------


class _Attributes(ctypes.Structure):  # getattrlist(2)
    _fields_ = [("count", ctypes.c_ushort), ("reserved", ctypes.c_ushort), ("common", ctypes.c_uint32),
                ("volume", ctypes.c_uint32), ("folder", ctypes.c_uint32), ("file", ctypes.c_uint32),
                ("extended", ctypes.c_uint32)]


_PRIVATE_SIZE = _Attributes(5, 0, 0, 0, 0, 0, 0x8)  # ATTR_CMNEXT_PRIVATESIZE: the blocks no copy shares
_NOFOLLOW_EXTENDED = 0x1 | 0x20


def own_size(path: str, status: os.stat_result) -> int:
    """The file's blocks that nothing else uses (all of them where macOS doesn't say)."""
    if sys.platform == "darwin":
        said = ctypes.create_string_buffer(32)
        if _libc().getattrlist(os.fsencode(path), ctypes.byref(_PRIVATE_SIZE), said, len(said),
                               ctypes.c_uint32(_NOFOLLOW_EXTENDED)) == 0:
            return struct.unpack_from("=q", said, 4)[0]
    return status.st_blocks * 512


@functools.cache
def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def size(*folders: Path) -> int:
    seen: set[tuple[int, int]] = set()
    total = 0
    for folder in folders:
        for path in ([str(folder)] if folder.is_file() else _files(folder)):
            try:
                status = os.lstat(path)
            except OSError:  # gone meanwhile
                continue
            if (status.st_dev, status.st_ino) not in seen:
                seen.add((status.st_dev, status.st_ino))
                total += own_size(path, status)
    return total


def _files(folder: Path) -> Iterator[str]:
    for root, _folders, files in os.walk(folder):
        for name in files:
            yield os.path.join(root, name)


def gb(size: float) -> str:
    return f"{size / GB:.1f} GB"


# ---------------------------------------------------------------------------
# Programs
# ---------------------------------------------------------------------------


class Program(NamedTuple):
    pid: int
    parent: int
    command: str
    open: tuple[str, ...]  # the files and folders it has open, where it runs included


def programs() -> list[Program]:
    """This user's, each with what it has open. Raises when macOS doesn't say: what's in use mustn't look unused."""
    opened = run("lsof", "-n", "-P", "-w", "-u", str(os.getuid()), "-F", "pn")
    listed = run("ps", "-x", "-ww", "-o", "pid=,ppid=,command=")
    if not opened or not listed:
        raise RuntimeError(f"couldn't see which programs are running ({'ps' if opened else 'lsof'} said nothing)")
    files: dict[int, list[str]] = {}
    pid = 0
    for line in opened.splitlines():
        if line[:1] == "p":
            pid = int(line[1:])
        elif line[:1] == "n" and line[1:2] == "/":
            files.setdefault(pid, []).append(line[1:])
    found = []
    for line in listed.splitlines():
        one, parent, command = (line.split(None, 2) + ["", "", ""])[:3]
        if one.isdigit() and int(one) != os.getpid():
            found.append(Program(int(one), int(parent), command, tuple(files.get(int(one), ()))))
    return found


def inside(path: str, folder: Path) -> bool:
    return path == str(folder) or path.startswith(f"{folder}/")


def using(folder: Path, running: Iterable[Program]) -> list[Program]:
    """The programs with something open in the folder, or started from a file in it."""
    return [p for p in running if f"{folder}/" in p.command or any(inside(f, folder) for f in p.open)]


# ---------------------------------------------------------------------------
# Repositories
# ---------------------------------------------------------------------------


def repositories(folder: Path) -> Iterator[Path]:
    for root, folders, files in os.walk(folder):
        if ".git" in folders or ".git" in files or {"objects", "refs"} <= set(folders) and "HEAD" in files:
            yield Path(root)
        folders[:] = [f for f in folders if f not in {".git", "objects", "refs"}]


def unsaved(repository: Path) -> list[str]:
    """What would be lost with this copy: changes, stashes, commits on no remote."""
    try:
        lost = []
        if (repository / ".git").exists() and (changes := _git(repository, "status", "--porcelain")):
            lost.append(f"{len(changes)} changed or new files")
        commits = ["HEAD"] if _git(repository, "rev-parse", "-q", "--verify", "HEAD", missing_ok=True) else []
        if not (repository / ".git").is_file():  # a linked worktree's branches and stashes are its repository's
            if (repository / ".git").exists() and (stashes := _git(repository, "stash", "list")):
                lost.append(f"{len(stashes)} stashes")
            commits += ["--branches", "--tags"]
        if commits and (mine := _git(repository, "rev-list", *commits, "--not", "--remotes")):
            lost.append(f"{len(mine)} commits on no remote")
        return lost
    except (OSError, RuntimeError) as e:
        return [f"couldn't be read ({e})"]


def ignored(repository: Path) -> list[str]:
    """What git ignores there and nothing makes again."""
    if not (repository / ".git").exists():
        return []
    said = _git(repository, "status", "--porcelain", "--ignored=matching", missing_ok=True)
    return [line[3:] for line in said if line.startswith("!! ") and not MADE_AGAIN.search(line[3:])]


def _git(repository: Path, *command: str, missing_ok: bool = False) -> list[str]:
    done = subprocess.run(["git", "-C", str(repository), *command], capture_output=True, text=True)
    if done.returncode and not missing_ok:
        raise RuntimeError(done.stderr.strip() or "git failed")
    return done.stdout.splitlines()


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def scratch_root() -> Path:
    """Where Claude Code's sessions keep their scratch folders."""
    return Path(f"/private/tmp/claude-{os.getuid()}/s")


def temporary_folder() -> Path:
    """The user's own, whatever TMPDIR says."""
    return faces._users_temporary_folder() or Path(os.environ.get("TMPDIR", "/tmp"))


def scratch_lines(root: Path, running: list[Program]) -> list[Line]:
    sizes = {f: size(f) for f in root.iterdir() if f.is_dir()} if root.is_dir() else {}
    total = sum(sizes.values())
    lines = [Line(f"Sessions' scratch folders: {gb(total)} in {len(sizes)}", total > LIMITS["scratch"] * GB)]
    for folder, own in sorted(sizes.items(), key=lambda item: -item[1]):
        if own < NAMED_GB * GB:
            break
        copies = list(repositories(folder))
        kept = sum(bool(unsaved(c)) for c in copies)
        users = len(using(folder, running))
        lines.append(Line(f"  {gb(own)} {folder}: "
                          f"{f'{users} programs using it' if users else 'no program using it'}, "
                          f"{len(copies)} repositories, {kept} with work saved nowhere else"))
        parts = folder / "scratchpad"
        big = sorted(((size(p), p) for p in (parts.iterdir() if parts.is_dir() else ())), reverse=True)[:5]
        lines += [Line(f"    {gb(own)} {part.name}") for own, part in big if own >= NAMED_GB * GB / 5]
    return lines


def face_lines(folder: Path) -> list[Line]:
    left = faces.left_behind(folder)
    if not left:
        return [Line("Face model files of processes that are gone: none")]
    return [Line(f"Face model files of processes that are gone: {len(left)}, {gb(size(*left))} "
                 "(the next face process clears them)", True)]


def test_lines(folder: Path) -> list[Line]:
    runs = [f for f in folder.glob("pytest-of-*/pytest-*") if f.is_dir() and not f.is_symlink()]
    data = list(folder.glob("lumiverb-tests-data-*"))
    total = size(*runs, *data)
    return [Line(f"Test runs' files: {gb(total)} in {len(runs) + len(data)} folders", total > LIMITS["tests"] * GB)]


def version_lines(cellar: Path) -> list[Line]:
    versions = [f.name for f in cellar.iterdir() if f.is_dir()] if cellar.is_dir() else []
    many = len(versions) > LIMITS["versions"]
    return [Line(f"Lumiverb versions installed: {len(versions)}" + (" (scripts/update_mac.py clears them)" if many else ""),
                 many)] if versions else []


_UNITS = {"B": 1, "kB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}


def _dockers(said: str) -> float:
    """Docker's "77.2MB" in bytes."""
    number = re.fullmatch(r"([\d.]+)\s*([A-Za-z]+)", said or "")
    return float(number[1]) * _UNITS.get(number[2], 0) if number else 0.0


def docker_lines() -> list[Line]:
    said = run("docker", "system", "df", "-v", "--format", "{{json .}}")
    if not said.strip():
        return [Line("Docker: not running, or not here")]
    use = json.loads(said)
    unused = [v for v in use.get("Volumes") or [] if str(v.get("Links")) == "0"]
    unnamed = [v for v in unused if re.fullmatch(r"[0-9a-f]{64}", v["Name"])]
    named = [v for v in unused if v not in unnamed]
    stopped = [c for c in use.get("Containers") or [] if c.get("State") == "exited"]
    total = sum(_dockers(v.get("Size", "")) for v in unnamed)
    lines = [Line(f"Docker volumes with no name that nothing uses: {len(unnamed)}, {gb(total)} "
                  "(`docker rm -v` takes a container's with it)", total > LIMITS["volumes"] * GB)]
    lines += [Line(f"  {len(named)} named ones nothing uses, which may hold data: "
                   + ", ".join(f"{v['Name']} {v.get('Size', '')}" for v in named))] if named else []
    lines += [Line(f"  {len(stopped)} stopped containers: " + ", ".join(c["Names"] for c in stopped))] if stopped else []
    return lines


def program_lines(root: Path, running: list[Program]) -> list[Line]:
    """Programs whose starter is gone, still at work in a scratch folder. Not macOS's own (Docker's machine is one:
    it has the folders its containers use open)."""
    left = [p for p in using(root, running) if p.parent == 1 and not p.command.startswith("/System/")]
    if not left:
        return [Line("Programs left running from a scratch folder: none")]
    return [Line(f"Programs left running from a scratch folder: {len(left)} (their session may still want them)", True),
            *(Line(f"  {p.pid} {p.command[:110]}") for p in left)]


def report(brew: Path = Path("/opt/homebrew")) -> list[Line]:
    root, temporary, running = scratch_root(), temporary_folder(), programs()
    free = shutil.disk_usage(Path.home()).free
    return [Line(f"Free: {gb(free)}"), *scratch_lines(root, running), *face_lines(temporary), *test_lines(temporary),
            *version_lines(brew / "Cellar/lumiverb"), *docker_lines(), *program_lines(root, running)]


def show(lines: Iterable[Line]) -> None:
    for line in lines:
        print(("! " if line.past else "  ") + line.text)


# ---------------------------------------------------------------------------
# One folder, named
# ---------------------------------------------------------------------------


def why_not(folder: Path, root: Path, running: Iterable[Program], ignored_too: bool = False) -> list[str]:
    """Why this folder stays: nothing when it can go."""
    if folder.is_symlink() or not folder.is_dir():
        return ["it isn't a folder"]
    where, top = folder.resolve(), root.resolve()
    parts = where.relative_to(top).parts if where.is_relative_to(top) else ()
    if len(parts) < (3 if parts[1:2] == ("scratchpad",) else 2):
        return [f"it isn't one folder of a session's scratch folder in {root}"]
    reasons = [f"in use by {p.pid} {p.command[:80]}" for p in using(where, running)]
    for copy in repositories(where):
        reasons += [f"{copy}: {lost}" for lost in unsaved(copy)]
        if not ignored_too and (files := ignored(copy)):
            reasons.append(f"{copy}: files git ignores, which --ignored-too deletes: {', '.join(files[:10])}"
                           + (f" and {len(files) - 10} more" if len(files) > 10 else ""))
        # A repository other copies are worktrees of: they'd stop working.
        others = [f for w in (copy / ".git/worktrees").glob("*/gitdir")
                  if (f := (w.parent / w.read_text().strip()).resolve()).exists() and not inside(str(f), where)]
        reasons += [f"{copy}: {len(others)} worktrees elsewhere are its"] if others else []
    return reasons


def remove(folder: Path) -> None:
    for root, _folders, _files in os.walk(folder):  # an installed plug-in's program folder is read-only
        mode = os.lstat(root).st_mode
        if not mode & stat.S_IWUSR:
            os.chmod(root, mode | stat.S_IWUSR)
    shutil.rmtree(folder)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="What work on Lumiverb leaves behind on a Mac.")
    parser.add_argument("--remove", type=Path, metavar="FOLDER", help="delete one folder of a session's scratch folder")
    parser.add_argument("--ignored-too", action="store_true", help="and the files in it that git ignores")
    chosen = parser.parse_args(argv)
    folder = chosen.remove
    if folder is None:
        show(report())
        return 0
    folder = folder.absolute()
    if reasons := why_not(folder, scratch_root(), programs(), chosen.ignored_too):
        print(f"{folder} stays:", *(f"  {r}" for r in reasons), sep="\n")
        return 1
    own = size(folder)
    remove(folder)
    print(f"Deleted {folder}: {gb(own)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
