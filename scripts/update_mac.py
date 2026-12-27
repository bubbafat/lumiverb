#!/usr/bin/env python3
"""Update Lumiverb on this Mac, keeping the version before to go back to.

    .venv/bin/python scripts/update_mac.py [--dry-run] [--wait SECONDS]

`brew upgrade lumiverb` alone deletes the version before at once. Holding all of Homebrew's cleaning back
(HOMEBREW_NO_INSTALL_CLEANUP=1) keeps every version there ever was, each with some 230 MB of its own, and every old
version of what Lumiverb needs. This asks Homebrew to leave only Lumiverb's versions alone, waits until the server runs
the new one, then deletes the versions (and their downloads) older than the one before it. One a program still runs
from is never deleted. When the new version doesn't come up, nothing is.

It ends with scripts/leftovers.py's report.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import leftovers  # noqa: E402

BREW = Path("/opt/homebrew")
TAP = "Library/Taps/bubbafat/homebrew-lumiverb"
HEALTH = "http://127.0.0.1:6364/health"
# The server backs its databases up before it changes them, so coming up can take minutes.
WAIT_SEC = 900.0
LOOK_SEC = 3.0


def number(version: str) -> tuple[int, ...]:
    """0.1.99 before 0.1.213, and a formula's revision (0.1.213_1) after both."""
    return tuple(int(n) for n in re.findall(r"\d+", version))


def installed(brew: Path) -> list[str]:
    """Oldest first."""
    return sorted((f.name for f in (brew / "Cellar/lumiverb").iterdir() if f.is_dir() and f.name[:1].isdigit()), key=number)


def linked(brew: Path) -> str:
    """The version Homebrew points at: the one the server starts."""
    return (brew / "opt/lumiverb").resolve(strict=True).name


def to_delete(versions: list[str], current: str, before: str, in_use: Callable[[str], bool]) -> list[str]:
    """Those older than the one before the current, but for the one that ran until now and any a program runs from."""
    older = [v for v in versions if number(v) < number(current)]
    return [v for v in older[:-1] if v != before and not in_use(v)]


def healthy() -> bool:
    try:
        with urllib.request.urlopen(HEALTH, timeout=5) as answer:
            return answer.status == 200
    except OSError:
        return False


def server() -> set[int]:
    """The programs that answer at HEALTH."""
    port = HEALTH.split(":")[2].split("/")[0]
    return {int(pid) for pid in leftovers.run("lsof", "-t", "-n", "-P", f"-iTCP:{port}", "-sTCP:LISTEN").split()}


def running_versions(brew: Path, running: Iterable[leftovers.Program]) -> set[str]:
    """Those these programs have open, or were started from."""
    version = re.compile(re.escape(f"{brew}/Cellar/lumiverb/") + r"([^/\s]+)/")
    return {name for program in running for path in (program.command, *program.open) for name in version.findall(path)}


def wait_until_it_runs(brew: Path, version: str, within: float, *, clock: Callable[[], float] = time.monotonic,
                       sleep: Callable[[float], None] = time.sleep) -> bool:
    """The server answers, and runs from this version: the one before answers too, until it notices the new one."""
    deadline = clock() + within
    while True:
        pids = server()
        if running_versions(brew, [p for p in leftovers.programs() if p.pid in pids]) == {version} and healthy():
            return True
        if clock() >= deadline:
            return False
        sleep(LOOK_SEC)


def downloads(cache: Path, versions: list[str]) -> list[Path]:
    """These versions' downloads: Homebrew's link to each, and the file it names."""
    found = []
    for version in versions:
        link = cache / f"lumiverb--{version}.tar.gz"
        if link.is_symlink():
            file = link.parent / os.readlink(link)
            found += [f for f in (file, link) if f == link or (f.parent == cache / "downloads" and f.is_file())]
    return found


def cached_versions(cache: Path) -> list[str]:
    names = (re.fullmatch(r"lumiverb--(\d[\w.]*?)\.tar\.gz", f.name) for f in cache.glob("lumiverb--*.tar.gz"))
    return [m[1] for m in names if m]


def main(argv: list[str] | None = None, brew: Path = BREW) -> int:
    parser = argparse.ArgumentParser(description="Update Lumiverb on this Mac, keeping the version before.")
    parser.add_argument("--dry-run", action="store_true", help="say what would be deleted, and change nothing")
    parser.add_argument("--wait", type=float, default=WAIT_SEC, metavar="SECONDS",
                        help=f"how long the new version may take to come up (default {WAIT_SEC:.0f})")
    chosen = parser.parse_args(argv)
    if not (brew / "opt/lumiverb").exists():
        print("Lumiverb isn't installed by Homebrew here.")
        return 1
    before, free = linked(brew), shutil.disk_usage(brew).free
    if not chosen.dry_run:
        subprocess.run(["git", "-C", str(brew / TAP), "pull", "-q", "--ff-only"], check=True)
        subprocess.run([str(brew / "bin/brew"), "upgrade", "lumiverb"], check=True,
                       env=os.environ | {"HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_CLEANUP_FORMULAE": "lumiverb"})
    current = linked(brew)
    print(f"Lumiverb {current}" + (f" (it was {before})" if current != before else ": no newer version"))
    if not wait_until_it_runs(brew, current, 0 if chosen.dry_run else chosen.wait):
        print(f"The server isn't running {current} yet, so no version was deleted. Its log: {brew}/var/log/lumiverb.log")
        return 1
    versions, used = installed(brew), running_versions(brew, leftovers.programs())
    old = to_delete(versions, current, before, used.__contains__)
    kept = [v for v in versions if v not in old]
    cache = Path(subprocess.run([str(brew / "bin/brew"), "--cache"], capture_output=True, text=True, check=True).stdout.strip())
    files = downloads(cache, [v for v in cached_versions(cache) if number(v) < number(kept[0])])
    print(f"Kept: {', '.join(kept)}. {'Would delete' if chosen.dry_run else 'Deleting'}: {', '.join(old) or 'none'}"
          f", and {sum(not f.is_symlink() for f in files)} old downloads")
    if not chosen.dry_run:
        for version in old:
            leftovers.remove(brew / "Cellar/lumiverb" / version)
        for file in files:
            file.unlink()
        print(f"Free: {leftovers.gb(free)} before, {leftovers.gb(shutil.disk_usage(brew).free)} now")
    print()
    leftovers.show(leftovers.report(brew))
    return 0


if __name__ == "__main__":
    sys.exit(main())
