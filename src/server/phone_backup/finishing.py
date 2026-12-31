"""From every byte here to a file at its own name. One way there, for a file that has just arrived, for one a restart
cut short, and for one the library has already:

1. It's read back from the disk, and must be what came in, and what the phone said it is when it has said so.
   Otherwise it starts over. A damaged file never gets a name.
2. A kept file with the same size and hash is read too, whole: today's file, not what was written down about it. If
   it's still the same, that's this file as well, and the second copy goes. This is how a new phone, or the app
   installed again, sends nothing twice.
3. Otherwise it gets its name (names.py), in the database first, then on the disk (landing.py).

A small file is done before the phone has its answer. A big one goes on by itself, in a thread; the phone asks again.
If the drive goes meanwhile, or Lumiverb restarts, the next look goes on with it: a phone asking (wake), or upkeep.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from datetime import datetime, timedelta

from sqlmodel import Session

from src.server.phone_backup import names, record, settings
from src.server.phone_backup.landing import AwayError, Landing
from src.shared.utils import utcnow

logger = logging.getLogger(__name__)

# Up to this size a file is checked while the phone waits: two seconds or so on a network share.
WHILE_IT_WAITS = 256 * 1024 * 1024
BEAT_SEC = 20.0
# Big files checked at once, by this process: one more would only slow the disk down for the others.
_AT_ONCE = threading.Semaphore(2)
_going: set[str] = set()
_lock = threading.Lock()


class _Beat:
    """Says a long check is still going on, now and then."""

    def __init__(self, session: Session, file_id: str) -> None:
        self._session, self._file_id, self._last = session, file_id, time.monotonic()

    def __call__(self) -> None:
        if time.monotonic() - self._last >= BEAT_SEC:
            record.still_checking(self._session, self._file_id, utcnow())
            self._last = time.monotonic()


def finish(session: Session, file_id: str) -> None:
    """The file checked and named, unless someone is at it. Commits as it goes; OSError when the drive went."""
    row = record.check(session, file_id, utcnow())
    if row is None:
        return
    try:
        library = settings.library(session, row["library_id"])
        if library is None:
            record.stop_checking(session, file_id)
            return
        landing = Landing.of(library)
        landing.there()
        beat = _Beat(session, file_id)
        if row["state"] == "matching":
            _match(session, landing, row, beat)
        elif row["state"] == "placing" and not landing.part(file_id).exists():
            _was_named(session, landing, row, beat)
        else:
            _name(session, landing, row, beat)
    except (AwayError, OSError) as exc:
        logger.warning("Phone backup: couldn't finish a file (%s); it's tried again", type(exc).__name__)
        session.rollback()
    except BaseException:
        record.stop_checking(session, file_id)
        raise
    else:
        record.stop_checking(session, file_id)


def _like_it(session: Session, landing: Landing, row: record.Row, sha: str | None, beat) -> str | None:
    """A kept file that is this one, read just now, or None."""
    rel_path = record.same_kept(session, row, sha)
    if rel_path is None or landing.hash_of(landing.at(rel_path), beat) != (sha, row["size"]):
        return None
    return rel_path


def _match(session: Session, landing: Landing, row: record.Row, beat) -> None:
    rel_path = _like_it(session, landing, row, row["said_sha"], beat)
    if rel_path is None:
        record.not_that_one(session, row["file_id"])
        return
    landing.drop_part(row["file_id"])
    record.keep(session, row, rel_path, row["said_sha"], utcnow())


def _start_over(session: Session, landing: Landing, row: record.Row) -> None:
    old, claimed = row["file_id"], row["rel_path"] if row["state"] == "placing" else None
    done = record.again(session, row, now=utcnow(), wrong=True)
    session.commit()
    if not done:  # another check kept it meanwhile
        return
    logger.warning("Phone backup: a file of %d bytes wasn't what was sent; the phone sends it again", row["size"])
    landing.drop_part(old)
    if claimed is not None:
        landing.drop_claim(claimed, old)


def _was_named(session: Session, landing: Landing, row: record.Row, beat) -> None:
    """Cut short after its bytes got their name: it's there, or something else is."""
    if landing.hash_of(landing.at(row["rel_path"]), beat) == (row["sha"], row["size"]):
        record.keep(session, row, row["rel_path"], row["sha"], utcnow())
    else:
        _start_over(session, landing, row)


def _name(session: Session, landing: Landing, row: record.Row, beat) -> None:
    part = landing.part(row["file_id"])
    if landing.hash_of(part, beat) != (row["sha"], row["size"]) or row["said_sha"] not in (None, row["sha"]):
        _start_over(session, landing, row)
        return
    if (rel_path := _like_it(session, landing, row, row["sha"], beat)) is not None:
        record.keep(session, row, rel_path, row["sha"], utcnow())
        landing.drop_part(row["file_id"])
        return
    # Its name from before a restart, if its claim is there.
    if row["state"] == "placing" and landing.is_claim(row["rel_path"], row["file_id"]):
        rel_path = row["rel_path"]
    else:
        rel_path = _claimed(session, landing, row)
    landing.give_name(row["file_id"], rel_path, row["taken_at"])
    record.keep(session, row, rel_path, row["sha"], utcnow())


def _claimed(session: Session, landing: Landing, row: record.Row) -> str:
    """Its claim at the name it gets: its photo's, and one more number when that's taken."""
    _, ext = names.cleaned(row["name"])
    folder, stem = _photo_name(session, landing, row)
    n = 1
    while True:
        rel_path = f"{folder}/{names.numbered(stem, n)}{ext}"
        record.placing(session, row["file_id"], rel_path)
        if landing.claim(rel_path, row["file_id"]):
            return rel_path
        n += 1


def _photo_name(session: Session, landing: Landing, row: record.Row) -> tuple[str, str]:
    """The photo's folder and name, chosen at its first file: one no other photo has, nor any file there."""
    if (found := record.photo_name(session, row)) is not None:
        return found
    said, _ = names.cleaned(row["name"])
    folder = row["folder"]
    taken = landing.stems(folder)
    n = 1
    while True:
        stem = names.numbered(said, n)
        if stem.casefold() not in taken and record.name_photo(session, row, folder, stem):
            return folder, stem
        if (found := record.photo_name(session, row)) is not None:  # another of its files, just now
            return found
        n += 1


# -- By itself -----------------------------------------------------------------------------------------------------------

def soon(connection_string: str, file_id: str) -> None:
    """The file finished in a thread of its own."""
    with _lock:
        if file_id in _going:
            return
        _going.add(file_id)

    def run() -> None:
        from src.server.database import get_engine_for_url

        try:
            with _AT_ONCE, Session(get_engine_for_url(connection_string)) as session:
                finish(session, file_id)
        except Exception:  # noqa: BLE001 — said, and gone on with at the next look
            logger.exception("Phone backup: finishing a file failed")
        finally:
            with _lock:
                _going.discard(file_id)

    threading.Thread(target=run, name=f"phone-backup-{file_id}", daemon=True).start()


def wake(session: Session, connection_string: str) -> int:
    """What waits to be finished and no one is at: gone on with. How many."""
    waiting = record.to_check(session, utcnow(), limit=20)
    for file_id in waiting:
        soon(connection_string, file_id)
    return len(waiting)


# -- Leftovers -----------------------------------------------------------------------------------------------------------

LEFTOVER_SEC = 24 * 3600.0


def clean_up(session: Session) -> int:
    """Files that never all arrived, gone with their bytes once the last came long enough ago (Settings), and bytes
    in INCOMING no file claims a day on (a crash's). Never one that arrived. How many files. Commits as it goes."""
    chosen = settings.read(session)
    before = utcnow() - timedelta(days=chosen.keep_days)
    gone = 0
    landings: dict[str, Landing | None] = {}

    def landing_of(library_id: str) -> Landing | None:
        if library_id not in landings:
            landings[library_id] = None
            library = settings.library(session, library_id)
            if library is not None:
                with contextlib.suppress(AwayError):  # another day, with the drive there
                    landing = Landing.of(library)
                    landing.there()
                    landings[library_id] = landing
        return landings[library_id]

    for row in record.expired(session, before):
        landing = landing_of(row["library_id"])
        if landing is not None and record.forget(session, row["file_id"], before):
            landing.drop_part(row["file_id"])
            gone += 1
    if chosen.library_id is not None and (landing := landing_of(chosen.library_id)) is not None:
        live = record.unfinished_ids(session)
        for file_id, written in landing.parts():
            if file_id not in live and written < time.time() - LEFTOVER_SEC:
                landing.drop_part(file_id)
    return gone


# -- The scan -----------------------------------------------------------------------------------------------------------

QUIET = timedelta(minutes=1)
AT_LATEST = timedelta(minutes=10)
_ASKED = "phone_backup.scan_asked"


def ask_for_scan(session: Session) -> None:
    """The library is scanned once nothing more has arrived for a minute, and after ten minutes of steady arriving:
    asked at the scheduler's check-in, each minute. Commits."""
    from src.server import check_ins
    from src.server.repository.system_metadata import SystemMetadataRepository

    chosen = settings.read(session)
    if chosen.library_id is None:
        return
    said = SystemMetadataRepository(session).get_value(_ASKED)
    try:
        asked = datetime.fromisoformat(said) if said else None
    except ValueError:
        asked = None
    since = record.kept_since(session, chosen.library_id, asked)
    now = utcnow()
    if since is None or (now - since[1] < QUIET and now - since[0] < AT_LATEST):
        return
    check_ins.request_scan(session, chosen.library_id, now)
    SystemMetadataRepository(session).set_value(_ASKED, now.isoformat())
