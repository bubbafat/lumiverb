"""The database's side of phone backup: a row for each original a phone has sent or is sending (phone_files).

Its state:
- arriving: `received` bytes are here, and `blocks` holds the hash of each whole block of them.
- matching: the phone said its hash, and the library has a kept file like it: that one is being read to be sure.
- arrived: every byte is here, `sha` their hash as they came in. It's being read back from the disk.
- placing: read back and the same; it's getting its name, `rel_path`.
- kept: at `rel_path`, for good. `agreed_at`: the phone has said the same hash.

A photo is safe once each of its files is kept and agreed. Nothing here commits unless it says so.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlmodel import Session
from ulid import ULID

from src.server.api.errors import ConflictError

CHECKING = ("matching", "arrived", "placing")
# A check that hasn't said it's going on for this long was cut short (a restart): another takes it over.
STALE = timedelta(minutes=2)
# A file that arrived this many times as something other than what the phone said waits a day: a phone, or a disk, that
# changes bytes would send it for ever.
TIMES_WRONG = 5
WRONG_FOR = timedelta(days=1)

Row = dict[str, Any]
_ALL = ("file_id, phone_id, photo, file, library_id, name, folder, taken_at, size, said_sha, state, received, blocks, sha,"
        " rel_path, writer, times_wrong, started_at, last_byte_at, checking_at, kept_at, agreed_at")


def _one(session: Session, sql: str, **values: Any) -> Row | None:
    row = session.execute(text(sql), values).mappings().first()
    return _plain(row) if row is not None else None


def _plain(row: Mapping[str, Any]) -> Row:
    """With its blocks as bytes: psycopg2 gives a bytea as a memoryview."""
    return {k: bytes(v) if isinstance(v, memoryview) else v for k, v in row.items()}


def new_id() -> str:
    return "pfl_" + str(ULID())


def get(session: Session, phone_id: str, file_id: str) -> Row | None:
    return _one(session, f"SELECT {_ALL} FROM phone_files WHERE file_id = :f AND phone_id = :p",  # noqa: S608
                f=file_id, p=phone_id)


def known(session: Session, phone_id: str, photos: list[str]) -> list[Row]:
    """What the server has of these photos' files."""
    return [_plain(r) for r in session.execute(text(
        f"SELECT {_ALL} FROM phone_files WHERE phone_id = :p AND photo = ANY(:photos)"  # noqa: S608
        " ORDER BY photo, file"), {"p": phone_id, "photos": photos}).mappings()]


def same_kept(session: Session, row: Row, sha: str) -> str | None:
    """Where the library keeps a file of this size and hash, or None. The oldest: it's the one others point at."""
    return session.execute(text(
        "SELECT rel_path FROM phone_files WHERE state = 'kept' AND library_id = :l AND size = :size AND sha = :sha"
        " AND file_id <> :f ORDER BY kept_at LIMIT 1"),
        {"l": row["library_id"], "size": row["size"], "sha": sha, "f": row["file_id"]}).scalar()


def start(session: Session, *, phone_id: str, library_id: str, photo: str, file: str, name: str, folder: str,
          taken_at: datetime | None, size: int, sha: str, now: datetime) -> tuple[Row, tuple[str, str] | None]:
    """The phone's file, as the server has it: its row, new or picked up, and the library and id of one it replaced
    (whose bytes are to be dropped), if any. No commit.

    One that's kept stays kept, wherever the library is now. Said another size or hash than before, it's another file:
    it starts over under an id of its own, and what was kept stays where it is."""
    session.execute(text("""
        INSERT INTO phone_files (file_id, phone_id, photo, file, library_id, name, folder, taken_at, size,
                                 said_sha, started_at, last_byte_at)
        VALUES (:id, :p, :photo, :file, :l, :name, :folder, :taken, :size, :sha, :now, :now)
        ON CONFLICT (phone_id, photo, file) DO NOTHING
    """), {"id": new_id(), "p": phone_id, "photo": photo, "file": file, "l": library_id, "name": name,
           "folder": folder, "taken": taken_at, "size": size, "sha": sha, "now": now})
    row = _one(session, f"SELECT {_ALL} FROM phone_files WHERE phone_id = :p AND photo = :photo AND file = :file"  # noqa: S608
                        " FOR UPDATE", p=phone_id, photo=photo, file=file)
    assert row is not None
    row_library = row["library_id"]
    another = size != row["size"] or sha != (row["sha"] if row["state"] == "kept" else row["said_sha"])
    if row["state"] == "kept" and not another:
        return row, None
    if row["times_wrong"] and now - row["last_byte_at"] >= WRONG_FOR:
        row["times_wrong"] = 0
        session.execute(text("UPDATE phone_files SET times_wrong = 0 WHERE file_id = :f"), {"f": row["file_id"]})
    if row["times_wrong"] + another >= TIMES_WRONG:
        raise ConflictError("phone_file_keeps_changing",
                            "This file arrived changed or damaged each time. It's tried again tomorrow.")
    if another or row["library_id"] != library_id:
        was = row["file_id"]
        again(session, row, now=now, wrong=another, library_id=library_id, name=name, folder=folder,
              taken_at=taken_at, size=size, said_sha=sha)
        old = (row_library, was)
    else:
        old = None
    # (One that's part sent goes on: the kept file like it was looked at before that, and wasn't this one.)
    if row["state"] == "arriving" and not row["received"] and same_kept(session, row, row["said_sha"]) is not None:
        row["state"] = "matching"
        session.execute(text("UPDATE phone_files SET state = 'matching', writer = NULL, checking_at = NULL"
                             " WHERE file_id = :f"), {"f": row["file_id"]})
    return row, old


def again(session: Session, row: Row, *, now: datetime, wrong: bool, **changed: Any) -> bool:
    """The file starts over, under an id of its own, so nothing still on its way for the old one counts; `changed` is
    what the phone says of it now. False, and nothing changed, when it isn't as `row` has it any more: another check,
    begun when this one seemed dead, kept it. No commit."""
    was = {"old": row["file_id"], "was": row["state"]}
    new = {**row, "file_id": new_id(), "state": "arriving", "received": 0, "blocks": b"", "sha": None, "rel_path": None,
           "writer": None, "checking_at": None, "kept_at": None, "agreed_at": None, "last_byte_at": now,
           "times_wrong": row["times_wrong"] + wrong, **changed}
    done = session.execute(text("""
        UPDATE phone_files SET file_id = :file_id, state = 'arriving', received = 0, blocks = ''::bytea, sha = NULL,
               rel_path = NULL, writer = NULL, checking_at = NULL, kept_at = NULL, agreed_at = NULL,
               last_byte_at = :last_byte_at, times_wrong = :times_wrong, library_id = :library_id, name = :name,
               folder = :folder, taken_at = :taken_at, size = :size, said_sha = :said_sha
        WHERE file_id = :old AND state = :was
    """), {**{k: new[k] for k in ("file_id", "last_byte_at", "times_wrong", "library_id", "name", "folder", "taken_at",
                                  "size", "said_sha")}, **was}).rowcount
    if done:
        row.update(new)
    return bool(done)


# -- Bytes on their way ------------------------------------------------------------------------------------------------

def take(session: Session, file_id: str, writer: str, offset: int) -> Row | int | None:
    """`writer` sends the file from `offset` on: whoever did before is refused at their next word (progress). When the
    server isn't there, how much it has instead, and whoever sends it goes on. None when it isn't arriving any more, or
    came wrong too often (start says so). Commits."""
    row = _one(session, "UPDATE phone_files SET writer = :w WHERE file_id = :f AND state = 'arriving'"  # noqa: S608
                        f" AND received = :o AND times_wrong < :most RETURNING {_ALL}",
               w=writer, f=file_id, o=offset, most=TIMES_WRONG)
    if row is None:
        has = session.execute(text("SELECT received FROM phone_files WHERE file_id = :f AND state = 'arriving'"
                                   " AND times_wrong < :most"), {"f": file_id, "most": TIMES_WRONG}).scalar()
    session.commit()
    return has if row is None else row


def progress(session: Session, file_id: str, writer: str, received: int, blocks: bytes, now: datetime) -> bool:
    """That much of it is on the disk, with these blocks more. False when someone else sends it now. Commits."""
    done = session.execute(text(
        "UPDATE phone_files SET received = :r, blocks = blocks || :b, last_byte_at = :now"
        " WHERE file_id = :f AND writer = :w AND state = 'arriving'"),
        {"r": received, "b": blocks, "now": now, "f": file_id, "w": writer}).rowcount
    session.commit()
    return bool(done)


def rewind(session: Session, file_id: str) -> None:
    """It's sent from its beginning again, by whoever takes it next. Commits."""
    session.execute(text("UPDATE phone_files SET received = 0, blocks = ''::bytea, writer = NULL WHERE file_id = :f"
                         " AND state = 'arriving'"), {"f": file_id})
    session.commit()


def from_nothing(session: Session, file_id: str, writer: str) -> None:
    """The disk has less of it than was counted: it's sent from its beginning. Commits."""
    session.execute(text("UPDATE phone_files SET received = 0, blocks = ''::bytea WHERE file_id = :f"
                         " AND writer = :w AND state = 'arriving'"), {"f": file_id, "w": writer})
    session.commit()


def arrived(session: Session, file_id: str, writer: str, sha: str) -> bool:
    """Every byte is on the disk. Commits."""
    done = session.execute(text(
        "UPDATE phone_files SET state = 'arrived', sha = :sha, writer = NULL, checking_at = NULL"
        " WHERE file_id = :f AND writer = :w AND state = 'arriving' AND received = size"),
        {"sha": sha, "f": file_id, "w": writer}).rowcount
    session.commit()
    return bool(done)


# -- Checked, and kept -------------------------------------------------------------------------------------------------

def check(session: Session, file_id: str, now: datetime) -> Row | None:
    """The file, to be checked by the caller alone; None when it needs none, or someone is at it. Commits."""
    row = _one(session, f"""
        UPDATE phone_files SET checking_at = :now
        WHERE file_id = :f AND state = ANY(:states) AND (checking_at IS NULL OR checking_at < :stale)
        RETURNING {_ALL}
    """, now=now, f=file_id, states=list(CHECKING), stale=now - STALE)  # noqa: S608
    session.commit()
    return row


def still_checking(session: Session, file_id: str, now: datetime) -> None:
    session.execute(text("UPDATE phone_files SET checking_at = :now WHERE file_id = :f"), {"now": now, "f": file_id})
    session.commit()


def stop_checking(session: Session, file_id: str) -> None:
    """Done with, or there was nothing to do. (One the drive cut short stays claimed until it's STALE, so that those
    that can't be read don't keep the others waiting.) Commits."""
    session.rollback()
    session.execute(text("UPDATE phone_files SET checking_at = NULL WHERE file_id = :f AND state = ANY(:states)"),
                    {"f": file_id, "states": list(CHECKING)})
    session.commit()


def to_check(session: Session, now: datetime, limit: int = 100) -> list[str]:
    """The files waiting to be checked that no one is at."""
    return list(session.execute(text(
        "SELECT file_id FROM phone_files WHERE state = ANY(:states) AND (checking_at IS NULL OR checking_at < :stale)"
        " ORDER BY size LIMIT :n"), {"states": list(CHECKING), "stale": now - STALE, "n": limit}).scalars())


def not_that_one(session: Session, file_id: str) -> None:
    """The kept file like it turned out not to be: the phone sends its own. Commits."""
    session.execute(text("UPDATE phone_files SET state = 'arriving', checking_at = NULL WHERE file_id = :f"
                         " AND state = 'matching'"), {"f": file_id})
    session.commit()


def placing(session: Session, file_id: str, rel_path: str) -> None:
    """The name it's about to take, said before it's taken: after a crash, that's where its claim is. Commits."""
    session.execute(text("UPDATE phone_files SET state = 'placing', rel_path = :r WHERE file_id = :f"),
                    {"r": rel_path, "f": file_id})
    session.commit()


def keep(session: Session, row: Row, rel_path: str, sha: str, now: datetime) -> None:
    """It's there, for good. Agreed when the phone has said the same hash. Commits."""
    session.execute(text(
        "UPDATE phone_files SET state = 'kept', rel_path = :r, sha = :sha, received = size, blocks = ''::bytea,"
        " checking_at = NULL, writer = NULL, kept_at = :now,"
        " agreed_at = CASE WHEN said_sha = :sha THEN CAST(:now AS timestamptz) END WHERE file_id = :f"),
        {"r": rel_path, "sha": sha, "now": now, "f": row["file_id"]})
    session.commit()


# -- What a photo is called --------------------------------------------------------------------------------------------

def photo_name(session: Session, row: Row) -> tuple[str, str] | None:
    """The photo's folder and name here, once it has them."""
    found = _one(session, "SELECT folder, stem FROM phone_photos WHERE phone_id = :p AND photo = :photo"
                          " AND library_id = :l", p=row["phone_id"], photo=row["photo"], l=row["library_id"])
    return (found["folder"], found["stem"]) if found else None


def name_photo(session: Session, row: Row, folder: str, stem: str) -> bool:
    """False when another photo has that name. Commits."""
    done = session.execute(text(
        "INSERT INTO phone_photos (phone_id, photo, library_id, folder, stem) VALUES (:p, :photo, :l, :folder, :stem)"
        " ON CONFLICT DO NOTHING"), {"p": row["phone_id"], "photo": row["photo"], "l": row["library_id"],
                                     "folder": folder, "stem": stem}).rowcount
    session.commit()
    return bool(done)


# -- Counts, scans and leftovers ---------------------------------------------------------------------------------------

def counts(session: Session) -> dict[str, Row]:
    """For each phone: its photos that are safe (every file it sent kept and agreed), those that aren't yet, the
    bytes kept, and when it last sent something."""
    rows = session.execute(text("""
        SELECT phone_id, count(*) FILTER (WHERE safe) AS safe, count(*) FILTER (WHERE NOT safe) AS unfinished,
               COALESCE(sum(bytes), 0) AS bytes, max(last) AS last_at
        FROM (SELECT phone_id, photo, bool_and(agreed_at IS NOT NULL) AS safe,
                     sum(size) FILTER (WHERE state = 'kept') AS bytes, max(last_byte_at) AS last
              FROM phone_files GROUP BY phone_id, photo) p
        GROUP BY phone_id
    """)).mappings()
    return {r["phone_id"]: dict(r) for r in rows}


def kept_since(session: Session, library_id: str, since: datetime | None) -> tuple[datetime, datetime] | None:
    """When the first and the last file kept in the library after `since` were; None when none was."""
    row = _one(session, "SELECT min(kept_at) AS first, max(kept_at) AS last FROM phone_files WHERE state = 'kept'"
                        " AND library_id = :l AND (CAST(:since AS timestamptz) IS NULL OR kept_at > :since)",
               l=library_id, since=since)
    return (row["first"], row["last"]) if row and row["first"] else None


def expired(session: Session, before: datetime) -> list[Row]:
    """The files whose last byte came before then and that never all arrived. (One being checked has every byte.)"""
    return [_plain(r) for r in session.execute(text(
        f"SELECT {_ALL} FROM phone_files WHERE state = 'arriving' AND last_byte_at < :b"  # noqa: S608
        " ORDER BY last_byte_at LIMIT 1000"), {"b": before}).mappings()]


def forget(session: Session, file_id: str, before: datetime) -> bool:
    """The row of one that never all arrived, unless it went on meanwhile. Commits."""
    done = session.execute(text("DELETE FROM phone_files WHERE file_id = :f AND state = 'arriving'"
                                " AND last_byte_at < :b"), {"f": file_id, "b": before}).rowcount
    session.commit()
    return bool(done)


def unfinished_ids(session: Session) -> set[str]:
    return set(session.execute(text("SELECT file_id FROM phone_files WHERE state <> 'kept'")).scalars())
