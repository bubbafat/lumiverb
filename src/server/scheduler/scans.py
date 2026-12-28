"""Scanning: what changed on storage, and each library in full every 15 minutes (ADR-016 phase 4).

The scheduler looks at each account's libraries every 30 seconds:

1. If a library's storage is reachable from here and the storage machine
   reported changes (or a full scan is due), scan the one folder that
   covers them, then acknowledge the changes the scan saw. A file that
   fails to scan doesn't hold its changes back; it's tried again on its
   own, after 5 minutes, then 10, 20 and so on up to a day, each file by
   its own clock. Until then other scans, full scans too, leave it alone
   (found, so never missing, but not read), unless its content changed
   since it failed: replaced, say, it's tried at once. After 3 failures of
   its own in a row (Robert, Dec 25; a crash, no picture or video a reader
   understands: src/processing/failures.py, never the storage's or the
   API's trouble) it's skipped: not tried again until its content
   changes, another version of Lumiverb runs (once: the fix may be in it),
   or someone asks (Scan now, or Retry on Settings → Processing, which
   lists each with why: failed_now). A folder that can't be listed
   (no permission, or the CIFS mount timing out) keeps the changes, which
   wait for the same back-off, and nothing is taken for missing.
2. Each library's storage is looked at again right before its scan (an
   unmounted mount point is an empty folder, and scanning it would mark
   every file missing). What each look finds goes into the account's
   record of its storage (on_roots), which the scheduler otherwise keeps
   itself, every 30 seconds whatever is paused but Pause all
   (account.py look_at_storage): pausing scans stops no other work.

Each library is scanned in full every 15 minutes, unless this machine's
setting says otherwise (LUMIVERB_FULL_SCAN_EVERY_MIN, settings.py), and at
the next pass when a scan of it was asked for (Scan now: the check-in
before each pass says, ADR-018 phase 4): nothing
reports changes on a Mac running the server (no file-system watching), so a
full scan is how its new files are found, and elsewhere it catches a report
that was missed. Each is a plain full scan (Robert, Oct 13): "modified since
the last scan" would miss copies, which keep the camera's time, renames,
which keep theirs, and deletions, which have none.

A library is skipped, never failed: the next look tries again. A library
whose scan itself keeps failing (not one file: the scan raised) is tried
again after a minute, then 2, 4 and so on up to half an hour, and from the
first success as before; its reported changes wait meanwhile, and Settings
→ Processing says so on the Scans row (src/shared/waits.py SCAN_FAILING).
(Moved from the worker, src/client/cli/worker.py, which the scheduler replaces.)
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
import shlex
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from functools import cached_property, partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from rich.console import Console

from src.processing.api import LumiverbAPIError
from src.processing.cache_dir import cache_dir
from src.processing.failures import FileFailure, cause_of, name_cause, readable_name
from src.processing.machine import FULL_SCAN_EVERY_MIN
from src.processing.machine import current as this_machine
from src.processing.originals import Originals, reach, reader_named
from src.shared.io_utils import UnsafeRelPathError, is_within

if TYPE_CHECKING:
    from src.processing.scan import ScanStats

logger = logging.getLogger(__name__)

# Unless the scheduler's setting says otherwise (runners.scan passes it).
DEFAULT_FULL_SCAN_EVERY_SEC = FULL_SCAN_EVERY_MIN * 60
# A library whose scan failed is tried again after this, doubling up to half an hour.
FAIL_FIRST_SEC = 60.0
FAIL_MAX_SEC = 30 * 60.0
# Where the full-scan times and failures are kept (the worker's file, so they
# carry over from it).
STATE_FILE = "worker-state.json"


def scan_scope(rel_paths: list[str], is_dir: Callable[[str], bool]) -> str | None:
    """The one folder whose scan covers every change; None means the whole library.

    A changed folder is scanned itself; a changed or removed file, or a
    removed folder, by its parent. Several changes share their deepest
    common folder, so a file moved between two of them is seen as a move.
    """
    folders: list[tuple[str, ...]] = []
    for rel in rel_paths:
        parts = PurePosixPath(rel).parts if rel else ()
        if parts and not is_dir(rel):
            parts = parts[:-1]
        folders.append(parts)
    if not folders:
        return None
    common = folders[0]
    for parts in folders[1:]:
        n = 0
        while n < min(len(common), len(parts)) and common[n] == parts[n]:
            n += 1
        common = common[:n]
    return "/".join(common) or None


@dataclass(frozen=True)
class Failed:
    """A file the scans couldn't take in, or a folder they couldn't list: why, and when it's tried again. Never
    changed, only replaced: the scheduler's status and its save read these while a scan runs."""

    why: FileFailure
    tries: int  # failures of its own, in a row
    at: float  # when it last failed (wall time, as now)
    delay: float
    due: float
    version: str = ""  # the Lumiverb that tried it
    folder: bool = False

    @property
    def skipped(self) -> bool:
        """Failed too many times through its own doing, the last time too: not tried again by itself."""
        return self.why.own and 0 < this_machine().file_tries <= self.tries

    def is_due(self, now: float, version: str) -> bool:
        return self.version != version or (not self.skipped and now >= self.due)


@dataclass(frozen=True)
class Failures:
    """What a library's scans couldn't take in, by path."""

    files: dict[str, Failed] = field(default_factory=dict)
    # Changes kept un-acked while a folder that couldn't be listed waits (change_id -> version), instead of being
    # rescanned every cycle.
    held: dict[str, int] = field(default_factory=dict)
    # Files and folders left out for their names, as the scans last found them (ScanStats.refused_names).
    names: tuple[str, ...] = ()

    @cached_property
    def log(self) -> list[dict]:
        """The error log, by path. Each file that failed (or folder that couldn't be listed) with why, its tries, when
        it last failed and when it's tried again (none: skipped); then what's left out for its name. kind says which
        (KINDS). Not those this machine isn't allowed to read: they're said apart (unreadable_now)."""
        failed = [{"path": readable_name(p), "kind": SKIPPED if f.skipped else RETRIED,
                   "cause": cause_of(f.why.error, p), "error": f.why.error, "tries": f.tries, "folder": f.folder,
                   "failed_at": _iso(f.at), "next_try": None if f.skipped else _iso(f.due)}
                  for p, f in sorted(self.files.items()) if f.folder or f.why.seen]
        return failed + [{"path": readable_name(p), "kind": NAME, "cause": (why := name_cause(p)), "error": why,
                          "tries": 0, "folder": p.endswith("/"), "failed_at": None, "next_try": None}
                         for p in sorted(self.names)]

    @cached_property
    def summary(self) -> list[dict]:
        """What the status says of the log, small however many there are: for each kind it has, how many files, how
        many of each cause and the first few."""
        kinds = [(kind, [f for f in self.log if f["kind"] == kind]) for kind in KINDS]
        return [{"kind": kind, "files": len(files), "causes": _causes(files), "named": files[:FAILED_NAMED]}
                for kind, files in kinds if files]


# What the error log holds: files that failed too often to be tried again by themselves, those that will be, and
# files and folders never scanned because of their names.
SKIPPED, RETRIED, NAME = KINDS = ("skipped", "retried", "name")

# The most of a library's files of each kind the status names, and the most causes it counts of each. The rest are in
# the log a person can download.
FAILED_NAMED = 10


def _causes(files: list[dict]) -> list[dict]:
    """How many files each cause has, the most first; past the first few, how many the rest have ("")."""
    counted = Counter(f["cause"] for f in files).most_common()
    first, rest = counted[:FAILED_NAMED], sum(n for _, n in counted[FAILED_NAMED:])
    return [{"cause": cause, "files": n} for cause, n in (*first, *([("", rest)] if rest else []))]


@dataclass
class Failing:
    """A library whose scans keep failing: the latest error, since when (wall
    time, as now), and when it's tried again."""

    error: str
    since: float
    delay: float
    due: float


@dataclass
class ScanState:
    """What scanning remembers between passes. Full-scan times and failures
    outlive the process (save_state), so a restart doesn't rescan everything,
    nor forget what's waiting to be tried again. Libraries whose scans keep
    failing don't: a new start (an upgrade with the fix, often) tries each at once."""

    last_full_scan: dict[str, float] = field(default_factory=dict)
    failed: dict[str, Failures] = field(default_factory=dict)
    failing: dict[str, Failing] = field(default_factory=dict)
    # Each library's files this machine isn't allowed to read (their permissions), as its scans last found them:
    # a person's to fix, so Processing says which (unreadable_now). Found again by the next scan, not saved.
    unreadable: dict[str, list[str]] = field(default_factory=dict)
    # Libraries whose storage was out of reach at the last look (a drive that's unplugged, a share that's off): looked
    # for at every pass, and logged when that starts and when it's over.
    away: set[str] = field(default_factory=set)
    # The Lumiverb running: another than the one that last tried a file tries it once more.
    version: str = ""


def load_state(path: Path, version: str = "") -> ScanState:
    """Full-scan times and failures as an earlier run saved them; each empty if unreadable. version: the Lumiverb
    running now (ScanState.version)."""
    state = ScanState(version=version)
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        return state
    unreadable = (TypeError, KeyError, AttributeError, ValueError)
    with contextlib.suppress(*unreadable):
        state.last_full_scan = {str(lib): float(when) for lib, when in saved["last_full_scan"].items()}
    with contextlib.suppress(*unreadable):
        state.failed = {
            str(lib): Failures({str(p): _failed_from(f) for p, f in kept["files"].items()},
                               {str(c): int(v) for c, v in kept["held"].items()},
                               tuple(str(p) for p in kept["names"]))
            for lib, kept in saved.get("failed", {}).items()
        }
    return state


def _failed_from(saved: dict) -> Failed:
    why = saved["why"]
    size, mtime = why["seen"] or (None, None)
    return Failed(
        FileFailure(str(why["error"]), bool(why["own"]), None if size is None else (int(size), mtime),
                    None if why["changed"] is None else float(why["changed"]), why["content_hash"]),
        int(saved["tries"]), float(saved["at"]), float(saved["delay"]), float(saved["due"]), str(saved["version"]),
        bool(saved["folder"]))


def saved_form(state: ScanState) -> dict:
    # Copied first (one step under the GIL): a scan job changes them meanwhile.
    failed = dict(state.failed)
    return {
        "last_full_scan": dict(state.last_full_scan),
        "failed": {lib: {"files": {p: asdict(f) for p, f in kept.files.items()}, "held": dict(kept.held),
                         "names": list(kept.names)}
                   for lib, kept in failed.items()},
    }


def save_state(path: Path, saved: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_text(json.dumps(saved))
        part.replace(path)
    except OSError as exc:
        logger.warning("scheduler: couldn't save its state to %s: %s", path, exc)


class ServiceLock:
    """One scheduler per machine: two would scan and render the same files.
    It takes the old worker's lock file, so a worker left running and the
    scheduler never both run."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or cache_dir("worker.lock")
        self._fd: int | None = None

    def acquire(self) -> bool:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
        self._fd = fd
        return True

    def release(self) -> None:
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None


def _is_dir(originals: Originals, rel: str) -> bool:
    """False when it can't be checked: its parent's scan covers it either way."""
    try:
        st = originals.stat(rel)
    except (OSError, UnsafeRelPathError):  # a path that leaves the library is no folder of it
        return False
    return st is not None and st.folder


def scan_library(
    client: Any,
    library: dict,
    originals: Originals,
    state: ScanState,
    *,
    now: float,
    full_scan_every: float,
    scan_fn: Callable,
    console: Console,
    asked: bool = False,
    cache_previews: bool | None = None,
    to_upload: Callable[[int, int], None] | None = None,
    remakes: bool = True,
    stopping: threading.Event | None = None,
) -> None:
    """Scan what's due in the library: the folder covering its reported
    changes and retries, or all of it when a full scan is due or one was
    asked for (asked: Scan now, which tries what failed too, skipped or
    not, once). cache_previews: run_scan's; None, the
    scheduler's way (on a machine apart from the API). to_upload, remakes:
    run_scan's. stopping: set once this is told to stop, when what fails
    may have been stopped with it."""
    library_id = library["library_id"]
    resp = client.get(f"/v1/libraries/{library_id}/changes").json()
    changes: list[dict] = resp.get("changes", [])
    kept = state.failed.get(library_id) or Failures()
    due = {p for p, f in kept.files.items() if asked or f.is_due(now, state.version)}
    # Folders that couldn't be listed and wait: what's in them waits with them, and so do the changes they hold.
    shut = [p for p, f in kept.files.items() if f.folder and p not in due]
    due = {p for p in due if not any(is_within(p, folder) for folder in shut)}
    if shut:
        changes = [c for c in changes if kept.held.get(c["change_id"]) != c["version"]]
    full_due = asked or now - state.last_full_scan.get(library_id, float("-inf")) >= full_scan_every
    if not changes and not due and not full_due:
        return

    if full_due or resp.get("truncated"):
        prefix = None
    else:
        paths = [c["rel_path"] for c in changes] + sorted(due)
        prefix = scan_scope(paths, lambda rel: _is_dir(originals, rel))
    logger.info(
        "scheduler: scanning %s%s (%d reported change(s)%s%s)",
        library["name"], f" / {prefix}" if prefix else "", len(changes),
        ", retrying what failed" if due else "",
        ", a scan asked for" if asked else ", full scan due" if full_due else "",
    )
    # Files skipped, or whose retry isn't due, are left alone, unless they changed.
    waiting = {p: f.why for p, f in kept.files.items() if p not in due and f.why.seen is not None}
    # When most of a library looks gone the server asks first (409
    # mass_missing, ADR-016): a person answers, never the scheduler.
    if cache_previews is None:
        from src.server.scheduler.service import stores_here

        cache_previews = not stores_here()
    stats = scan_fn(client, library, path_prefix=prefix, allow_moves=True, allow_mass_delete=False,
                    waiting=waiting, cache_previews=cache_previews, console=console,
                    **({"to_upload": to_upload} if to_upload is not None else {}),
                    **({} if remakes else {"remakes": False}))
    if stats.root_unreachable:
        logger.warning("scheduler: %s became unreachable during the scan; changes kept", library["name"])
        return
    if stats.mass_missing:
        logger.warning("scheduler: in %s, %d clip(s) look missing, most of the library; not archived. "
                       "If they're really gone: lumiverb scan --library %s --allow-mass-delete",
                       library["name"], stats.mass_missing, shlex.quote(library["name"]))
    if prefix is None:
        state.last_full_scan[library_id] = now
    _note_failures(state, library, prefix, stats, changes, now,
                   stopped=stopping is not None and stopping.is_set())
    _note_unreadable(state, library, prefix, stats)
    _say_went_away(library, stats)
    if stats.unlisted:
        logger.warning("scheduler: in %s, %d folder(s) couldn't be listed (%s); changes kept for the retry",
                       library["name"], len(stats.unlisted), ", ".join(stats.unlisted[:5]) or "/")
        return

    # A file still being written is scanned next cycle: changes that cover
    # it wait, the rest are done.
    seen = [c for c in changes if not any(is_within(s, c["rel_path"]) for s in stats.settling_paths)]
    if len(seen) < len(changes):
        logger.info("scheduler: in %s, %d file(s) still being written; %d change(s) wait for the next cycle",
                    library["name"], stats.settling, len(changes) - len(seen))
    if seen:
        # Safe to send twice: a change acknowledged is gone, and one reported again since stays.
        client.post(
            f"/v1/libraries/{library_id}/changes/ack",
            json={"changes": [{"change_id": c["change_id"], "version": c["version"]} for c in seen]},
            retry=True,
        )


def _note_failures(
    state: ScanState, library: dict, prefix: str | None, stats: ScanStats, changes: list[dict], now: float,
    *, stopped: bool = False,
) -> None:
    """Remember the files that failed to scan, each with why, and the folders
    that couldn't be listed, to try each again with a back-off of its own; a
    file that failed too often through its own doing is skipped (Failed.skipped).
    And the files and folders left out for their names, to say which.
    A folder that couldn't be listed also holds back the changes the scan
    covered. stopped: Lumiverb is stopping, so no failure counts as a file's own.

    A scan covering a path clears it (taken in, or gone) unless it fails
    again, or the scan left it alone, still being written or in a folder it
    couldn't list.
    """
    library_id, here = library["library_id"], this_machine()
    old = state.failed.get(library_id) or Failures()
    left_alone = {*stats.waiting_paths, *stats.settling_paths}

    def not_seen(path: str) -> bool:
        return not is_within(path, prefix) or any(is_within(path, u) for u in stats.unlisted)

    files = {p: f for p, f in old.files.items() if p in left_alone or not_seen(p)}
    names = tuple(sorted({*filter(not_seen, old.names), *stats.refused_names}))
    for path, why in stats.touched.items():
        if path in files:
            files[path] = replace(files[path], why=why)
    failed = {**{p: Failed(FileFailure("This folder couldn't be listed"), 0, now, 0, 0, state.version, folder=True)
                 for p in stats.unlisted},
              **{p: Failed(stats.failures.get(p) or FileFailure(), 0, now, 0, 0, state.version)
                 for p in stats.failed_paths}}
    first, most = here.file_retry_min * 60, max(here.file_retry_min, here.file_retry_max_min) * 60
    for path, new in failed.items():
        before = old.files.get(path)
        if before is not None and not _same_content(before.why, new.why):
            before = None  # replaced since: it starts over
        why = replace(new.why, own=new.why.own and not stopped)
        if before is not None and why.content_hash is None:
            why = replace(why, content_hash=before.why.content_hash)
        delay = first if before is None else min(before.delay * 2, most)
        files[path] = replace(new, why=why, tries=(before.tries if before else 0) + why.own, delay=delay,
                              due=now + delay)
    scanned = {c["change_id"] for c in changes}
    held = {cid: v for cid, v in old.held.items() if cid not in scanned}
    if stats.unlisted:
        held |= {c["change_id"]: c["version"] for c in changes}
    if files or held or names:
        state.failed[library_id] = Failures(files, held, names)
    else:
        state.failed.pop(library_id, None)
    _say_failed(library, {p: files[p] for p in failed})
    if new := set(names) - set(old.names):  # once, not at every scan
        from src.processing.scan import some_of

        logger.warning("scheduler: in %s, %d file(s) or folder(s) skipped because of their names: %s. Rename them and "
                       "the next scan takes them in.", library["name"], len(new),
                       some_of(sorted(map(readable_name, new))))


def _same_content(before: FileFailure, now: FileFailure) -> bool:
    if before.content_hash is not None and now.content_hash is not None:
        return before.content_hash == now.content_hash
    return before.seen == now.seen


def _say_failed(library: dict, failed: dict[str, Failed]) -> None:
    skipped = {p: f for p, f in failed.items() if f.skipped}
    if again := [f.delay for f in failed.values() if not f.skipped]:
        logger.warning("scheduler: in %s, %d file(s) or folder(s) failed to scan; the first is tried again in "
                       "%g min", library["name"], len(again), min(again) / 60)
    for path, f in list(skipped.items())[:FAILED_NAMED]:
        logger.warning("scheduler: in %s, %s is skipped from now on: it failed %d times (%s). Retried when it "
                       "changes, when Lumiverb is updated, or when someone asks",
                       library["name"], path, f.tries, f.why.error)


def _note_unreadable(state: ScanState, library: dict, prefix: str | None, stats: ScanStats) -> None:
    """The library's files this machine isn't allowed to read, as this scan found them where it looked (its
    prefix; all of it when None), and as earlier scans found them elsewhere; said in the log when there are any."""
    from src.processing.scan import some_of

    library_id = library["library_id"]
    kept = [p for p in state.unreadable.get(library_id, []) if prefix is not None and not is_within(p, prefix)]
    unreadable = sorted({*kept, *getattr(stats, "unreadable", [])})
    if not unreadable:
        state.unreadable.pop(library_id, None)
        return
    state.unreadable[library_id] = unreadable
    if getattr(stats, "unreadable", None):
        logger.warning("scheduler: in %s, %d file(s) can't be read: %s isn't allowed to read %s. Make them "
                       "readable and the next scan takes them in.", library["name"], len(unreadable),
                       reader_named(), some_of(unreadable))


def _say_went_away(library: dict, stats: ScanStats) -> None:
    """The files deleted or moved while the scan ran, said once in the log: none of them failed, so none is kept
    for a retry."""
    from src.processing.scan import some_of

    if went_away := getattr(stats, "went_away", None):
        logger.info("scheduler: in %s, %d file(s) were deleted or moved during the scan: %s. The next scan finds "
                    "them gone, or where they went.", library["name"], len(went_away),
                    some_of(list(map(readable_name, went_away))))


# Whether this process has said its root map is empty (once per start).
_said_no_root_map = False


def _warn_if_no_root_map() -> None:
    """A library out of reach with no root map: the likely cause, said once."""
    global _said_no_root_map
    from src.processing.machine import current

    if _said_no_root_map or current().root_map:
        return
    _said_no_root_map = True
    logger.warning("scheduler: LUMIVERB_ROOT_MAP is empty; no library can be scanned")


def _run_scan(*args: Any, **kwargs: Any) -> ScanStats:
    """run_scan, imported as a library's scan starts: when it can't be (a libvips too old to use,
    src/processing/libvips.py), that's the library's scan failing, which Processing says, and nothing else stops."""
    from src.processing.scan import run_scan

    return run_scan(*args, **kwargs)


def scan_pass(
    client: Any,
    libraries: list[dict],
    state: ScanState,
    *,
    now: float,
    full_scan_every: float = DEFAULT_FULL_SCAN_EVERY_SEC,
    scan_fn: Callable | None = None,
    console: Console | None = None,
    on_roots: Callable[[dict[str, Originals | None]], None] | None = None,
    scan_now: set[str] | frozenset[str] = frozenset(),
    scanning: Callable[[str | None], None] | None = None,
    cache_previews: bool | None = None,
    to_upload: Callable[[str, int, int], None] | None = None,
    remakes: bool = True,
    stopping: threading.Event | None = None,
) -> dict[str, Originals | None]:
    """Scan what's due in each library whose storage is reachable; each
    library's originals on this machine (src/processing/originals.py; None:
    not reachable). on_roots hears what every library's look found before
    any scan, then a library's alone whenever it changed. Each library is
    looked at again right before its scan: a share can sleep during another
    library's long scan. scan_now: libraries a scan of which was asked for,
    scanned whole now; scanning hears each library as its scan starts, and
    None when it ends. cache_previews: scan_library's (a device keeps none).
    to_upload hears, by library, the files its scan has found to add or read
    again and hasn't sent yet, and their size on disk (run_scan's).
    remakes: run_scan's (False: the reader holds its remakes back)."""
    scan_fn = scan_fn or _run_scan
    console = console or Console(quiet=True)
    # require_entries: an unmounted mount point is an empty folder, and
    # scanning it would mark every file missing.
    found: dict[str, Originals | None] = {
        library["library_id"]: reach(library, require_entries=True) for library in libraries}
    if on_roots is not None:
        on_roots(dict(found))
    for i, library in enumerate(libraries):
        originals = found[library["library_id"]]
        if i > 0 and originals is not None:  # the first was looked at just now
            originals = reach(library, require_entries=True)
            if originals != found[library["library_id"]]:
                found[library["library_id"]] = originals
                if on_roots is not None:  # the others' looks may be older than the scheduler's since
                    on_roots({library["library_id"]: originals})
        if originals is None:
            if library["library_id"] not in state.away:
                state.away.add(library["library_id"])
                logger.info("scheduler: %s isn't reachable from here; not scanning it until it is", library["name"])
            _warn_if_no_root_map()
            continue
        if library["library_id"] in state.away:
            state.away.discard(library["library_id"])
            logger.info("scheduler: %s is reachable again", library["name"])
        failing = state.failing.get(library["library_id"])
        if failing is not None and now < failing.due:
            continue  # its back-off: the scheduler's status says why
        if scanning is not None:
            scanning(library["library_id"])
        try:
            scan_library(client, library, originals, state, now=now, full_scan_every=full_scan_every,
                         scan_fn=scan_fn, console=console, asked=library["library_id"] in scan_now,
                         cache_previews=cache_previews,
                         to_upload=partial(to_upload, library["library_id"]) if to_upload is not None else None,
                         remakes=remakes, stopping=stopping)
        except LumiverbAPIError as exc:
            if exc.code != "scans_paused":
                _scan_failed(state, library, exc, now)
            else:  # paused since the libraries were listed: its changes wait, as a paused library's do
                logger.info("scheduler: %s's scans were paused; not scanning it", library["name"])
        except Exception as exc:  # noqa: BLE001 — one library's trouble doesn't stop the rest
            _scan_failed(state, library, exc, now)
        else:
            if state.failing.pop(library["library_id"], None) is not None:
                logger.info("scheduler: scanning %s works again", library["name"])
        finally:
            if scanning is not None:
                scanning(None)
    return found


def _scan_failed(state: ScanState, library: dict, exc: Exception, now: float) -> None:
    """A library's scan raised: it's tried again after FAIL_FIRST_SEC, twice
    as long each time it fails again, up to FAIL_MAX_SEC."""
    library_id = library["library_id"]
    error = (str(exc).strip().splitlines() or [type(exc).__name__])[0][:300]
    old = state.failing.get(library_id)
    delay = min(old.delay * 2, FAIL_MAX_SEC) if old else FAIL_FIRST_SEC
    state.failing[library_id] = Failing(error, old.since if old else now, delay, now + delay)
    if old is None:
        logger.exception("scheduler: scanning %s failed; trying again in %.0f min", library["name"], delay / 60)
    else:
        logger.warning("scheduler: scanning %s failed again (%s); trying again in %.0f min",
                       library["name"], error, delay / 60)


# The most of a library's unreadable files the status names (it says how many there are).
UNREADABLE_NAMED = 20


def unreadable_now(state: ScanState | None, library_ids: list[str]) -> list[dict]:
    """Of these libraries, those with files this machine isn't allowed to read: how many, the first of them by
    path, and who it reads them as, as the scheduler's status says them."""
    found =dict(state.unreadable) if state is not None else {}  # a copy: a scan job changes it meanwhile
    return [{"library_id": i, "files": len(paths), "paths": paths[:UNREADABLE_NAMED], "reader": reader_named()}
            for i in library_ids if (paths := found.get(i))]


def failed_now(state: ScanState | None, library_ids: list[str]) -> list[dict]:
    """Of these libraries, those with files their scans couldn't take in or left out for their names, or folders they
    couldn't list, each kind apart, as the scheduler's status says them (Failures.summary)."""
    found = dict(state.failed) if state is not None else {}  # a copy: a scan job changes it meanwhile
    return [{"library_id": i, **said} for i in library_ids if (kept := found.get(i)) for said in kept.summary]


def _iso(when: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(when, UTC).isoformat()


def failing_now(state: ScanState | None, library_ids: list[str]) -> list[dict]:
    """Of these libraries, those whose scans keep failing: the error, since
    when and the next try (ISO times), as the scheduler's status says them."""
    failing = dict(state.failing) if state is not None else {}  # a copy: a scan job changes it meanwhile
    return [{"library_id": i, "error": f.error, "since": _iso(f.since), "next_try": _iso(f.due)}
            for i in library_ids if (f := failing.get(i)) is not None]
