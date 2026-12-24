"""What was done to people, and undoing it (Robert, Dec 24).

Merging two people, deleting one, and naming, adding to someone or dismissing a
group of faces are each recorded in the transaction that does them (record):
what every face had before (whose it was, how sure, whether a person said so
and when) and each "not this person" mark a merge moves or drops. Kept as long
as the trash (expire).

An undo puts all of that back, but for what a person has said since: a face
someone named, or took a name off, after the change stays as they left it. The
machine's guesses don't count as a word: those made to the person the faces
went to, by an average the change made, are taken back and guessed again.

Changes that rest on each other are undone newest first: "Bob into Ada" can't
be undone while "Ada into Cy" stands, since Ada isn't there to take Bob from.

Not recorded: renaming someone, naming a dismissed group, and naming one face
or taking its name off. Each is put right by doing it again.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session
from ulid import ULID

from src.server import cursors
from src.server.models.tenant import Person
from src.server.repository.faces import FaceRepository, _lock_faces, _mark_clusters_dirty
from src.shared.utils import utcnow

#: What was done. merge and delete: a person went (person_*). merge, assign, name and dismiss: the faces went to
#: someone (into_*), whom name and dismiss made.
ACTIONS = ("merge", "delete", "assign", "name", "dismiss")

# A change (c) the caller may see and undo: every face it moved is in a library they edit (:libraries; NULL: every
# one), and for a merge every face the person who stayed has, the same as merging asks. One whose faces have all gone
# is an account admin's: nothing says any more whose libraries the name was seen in.
_THEIRS = """(CAST(:libraries AS text[]) IS NULL OR (
    EXISTS (SELECT 1 FROM people_change_faces cf WHERE cf.change_id = c.change_id)
    AND NOT EXISTS (SELECT 1 FROM people_change_faces cf JOIN faces f ON f.face_id = cf.face_id
                    JOIN assets a ON a.asset_id = f.asset_id
                    WHERE cf.change_id = c.change_id AND NOT a.library_id = ANY(CAST(:libraries AS text[])))
    AND NOT (c.action = 'merge' AND EXISTS (
        SELECT 1 FROM face_person_matches m JOIN faces f ON f.face_id = m.face_id
        JOIN assets a ON a.asset_id = f.asset_id
        WHERE m.person_id = c.into_id AND NOT a.library_id = ANY(CAST(:libraries AS text[]))))))"""


@dataclass(frozen=True)
class Change:
    change_id: str
    action: str
    person_id: str | None
    person_name: str | None
    person_dismissed: bool
    person_made_at: datetime | None
    person_face_id: str | None
    into_id: str | None
    into_name: str | None
    faces: int
    made_by: str | None
    made_at: datetime
    undone_at: datetime | None

    def __str__(self) -> str:
        """A merge or a delete, in words (what has to be undone first)."""
        who = "a dismissed group" if self.person_dismissed else self.person_name
        return f"{who} merged into {self.into_name}" if self.action == "merge" else f"{who} deleted"


_COLUMNS = ", ".join(f"c.{name}" for name in Change.__dataclass_fields__)


@dataclass(frozen=True)
class Undone:
    change: Change
    returned: int  # faces back as they were
    stayed: int  # faces left as someone has set them since


class AlreadyUndoneError(Exception):
    """The change was undone before."""


class LaterChangeError(Exception):
    """The person the faces went to has since been merged or deleted: that comes first. later: that change, or
    None when the caller may not see it."""

    def __init__(self, change: Change, later: Change | None) -> None:
        super().__init__(change.change_id)
        self.change = change
        self.later = later


def record(session: Session, action: str, *, by: str | None, gone: Person | None = None, into: Person | None = None,
           face_ids: list[str] | None = None) -> str:
    """Record a change in the caller's transaction; its id. A merge's or a delete's before anything moves, its
    faces locked; a group's (face_ids) once they're named: they were nobody's."""
    change_id = "pch_" + str(ULID())
    ids = {"change_id": change_id, "gone": gone.person_id if gone else None,
           "into": into.person_id if into else None}
    session.execute(text(
        "INSERT INTO people_changes (change_id, action, person_id, person_name, person_dismissed, person_made_at,"
        " person_face_id, into_id, into_name, faces, made_by, made_at)"
        " VALUES (:change_id, :action, :gone, :name, :dismissed, :made, :face, :into, :into_name, 0, :by, :now)"),
        {**ids, "action": action, "name": gone.display_name if gone else None,
         "dismissed": gone.dismissed if gone else False, "made": gone.created_at if gone else None,
         "face": gone.representative_face_id if gone else None, "into_name": into.display_name if into else None,
         "by": by, "now": utcnow()})
    if gone is None:
        session.execute(text(
            "INSERT INTO people_change_faces (change_id, face_id)"
            " SELECT :change_id, face_id FROM faces WHERE face_id = ANY(:face_ids)"),
            {**ids, "face_ids": list(face_ids or [])})
    else:
        # The one who went's, and the names the merge takes off the one who stays: "not Bob" becomes "not Ada".
        session.execute(text(
            "INSERT INTO people_change_faces"
            " (change_id, face_id, match_id, person_id, confidence, confirmed, confirmed_at, matched_at)"
            " SELECT :change_id, m.face_id, m.match_id, m.person_id, m.confidence, m.confirmed, m.confirmed_at,"
            "        m.created_at"
            " FROM face_person_matches m WHERE m.person_id = :gone OR (m.person_id = :into AND EXISTS ("
            "  SELECT 1 FROM face_person_rejections r WHERE r.face_id = m.face_id AND r.person_id = :gone))"), ids)
        session.execute(text(
            "INSERT INTO people_change_marks (change_id, face_id, person_id, marked_at)"
            " SELECT :change_id, r.face_id, r.person_id, r.created_at FROM face_person_rejections r"
            " WHERE r.person_id = :gone OR (r.person_id = :into AND ("
            "  EXISTS (SELECT 1 FROM face_person_rejections o WHERE o.face_id = r.face_id AND o.person_id = :gone)"
            "  OR EXISTS (SELECT 1 FROM face_person_matches m WHERE m.face_id = r.face_id AND m.person_id = :gone)))"),
            ids)
    # As their page counted them: a trashed clip's faces aren't shown, though they go back too.
    session.execute(text(
        "UPDATE people_changes SET faces = (SELECT COUNT(*) FROM people_change_faces cf"
        " JOIN faces f ON f.face_id = cf.face_id JOIN assets a ON a.asset_id = f.asset_id"
        " WHERE cf.change_id = :change_id AND cf.person_id IS NOT DISTINCT FROM CAST(:gone AS text)"
        " AND a.deleted_at IS NULL) WHERE change_id = :change_id"), ids)
    return change_id


def settle_dismissal(session: Session, person_id: str) -> None:
    """A dismissed group was named, or let go: there's no dismissal left to undo."""
    session.execute(text("DELETE FROM people_changes WHERE into_id = :p AND action = 'dismiss'"), {"p": person_id})


def expire(session: Session, *, before: datetime) -> int:
    """Drop the changes made before then, and commit: they can't be undone any more."""
    dropped = session.execute(text("DELETE FROM people_changes WHERE made_at < :before"), {"before": before})
    session.commit()
    return int(dropped.rowcount)  # type: ignore[attr-defined]


class PeopleChangeRepository:
    """Changes to people that can be undone. libraries: those the caller edits (None: every one)."""

    def __init__(self, session: Session, libraries: list[str] | None = None) -> None:
        self._session = session
        self._libraries = None if libraries is None else list(libraries)

    def _one(self, where: str, **params: Any) -> Change | None:
        row = self._session.execute(text(f"SELECT {_COLUMNS} FROM people_changes c WHERE {where}"), params).first()
        return Change(*row) if row else None

    def undoable(self, *, after: str | None = None, limit: int = 50) -> list[Change]:
        """The changes the caller can undo, the latest first. after: the last one's id."""
        rows = self._session.execute(text(
            f"SELECT {_COLUMNS} FROM people_changes c WHERE c.undone_at IS NULL"
            f" AND (CAST(:after AS text) IS NULL OR c.change_id < :after) AND {_THEIRS}"
            " ORDER BY c.change_id DESC LIMIT :limit"),
            {"after": cursors.plain(after), "limit": limit, "libraries": self._libraries}).all()
        return [Change(*row) for row in rows]

    def undo(self, change_id: str) -> Undone | None:
        """Undo a change, all of it or nothing; commits. None when there's no such change for the caller."""
        from src.server.repository.people import PersonRepository

        if self._one(f"c.change_id = :c AND {_THEIRS}", c=change_id, libraries=self._libraries) is None:
            return None
        session = self._session
        _lock_faces(session, list(session.execute(text(
            "SELECT face_id FROM people_change_faces WHERE change_id = :c"
            " UNION SELECT face_id FROM people_change_marks WHERE change_id = :c"
            " UNION SELECT m.face_id FROM face_person_matches m JOIN people_changes c ON c.into_id = m.person_id"
            " WHERE c.change_id = :c"), {"c": change_id}).scalars()))
        change = self._one("c.change_id = :c FOR UPDATE", c=change_id)
        if change is None:
            return None
        if change.undone_at is not None:
            raise AlreadyUndoneError(change_id)
        if later := self._gone_since(change):
            theirs = self._one(f"c.change_id = :c AND {_THEIRS}", c=later.change_id, libraries=self._libraries)
            raise LaterChangeError(change, theirs)

        ids = {"c": change_id, "into": change.into_id, "made": change.made_at}
        # What each face has now, and whether it goes back (the docstring's rule).
        faces = session.execute(text(
            "SELECT cf.face_id, cf.person_id AS was, m.person_id AS now, COALESCE("
            "  (m.face_id IS NULL AND cf.person_id IS NULL)"
            "  OR ((m.face_id IS NULL"
            "       OR (m.person_id IS NOT DISTINCT FROM CAST(:into AS text)"
            "           AND NOT (m.confirmed AND COALESCE(m.confirmed_at, m.created_at) > :made))"
            "       OR (NOT m.confirmed AND m.created_at > :made))"
            "      AND NOT EXISTS (SELECT 1 FROM face_person_rejections r WHERE r.face_id = cf.face_id"
            "                      AND r.person_id = :into AND r.created_at > :made)), false) AS back"
            " FROM people_change_faces cf LEFT JOIN face_person_matches m ON m.face_id = cf.face_id"
            " WHERE cf.change_id = :c"), ids).all()
        back = [f.face_id for f in faces if f.back]
        if change.person_id:
            session.add(Person(person_id=change.person_id, display_name=change.person_name or "",
                               dismissed=change.person_dismissed, created_at=change.person_made_at or utcnow()))
            session.flush()
        session.execute(text("DELETE FROM face_person_matches WHERE face_id = ANY(:back)"), {"back": back})
        session.execute(text(
            "INSERT INTO face_person_matches"
            " (match_id, face_id, person_id, confidence, confirmed, confirmed_at, created_at)"
            " SELECT match_id, face_id, person_id, confidence, confirmed, confirmed_at, matched_at"
            " FROM people_change_faces WHERE change_id = :c AND person_id IS NOT NULL AND face_id = ANY(:back)"),
            {**ids, "back": back})
        session.execute(text(
            "UPDATE faces f SET person_id = cf.person_id FROM people_change_faces cf"
            " WHERE cf.change_id = :c AND cf.face_id = f.face_id AND f.face_id = ANY(:back)"), {**ids, "back": back})
        # The "not this person" marks: the ones handed on come off, and each goes back but where the face is theirs.
        session.execute(text(
            "DELETE FROM face_person_rejections r USING people_change_marks cm"
            " WHERE cm.change_id = :c AND r.face_id = cm.face_id AND r.person_id = :into AND r.created_at <= :made"),
            ids)
        session.execute(text(
            "INSERT INTO face_person_rejections (face_id, person_id, created_at)"
            " SELECT cm.face_id, cm.person_id, cm.marked_at FROM people_change_marks cm"
            " JOIN people p ON p.person_id = cm.person_id"
            " WHERE cm.change_id = :c AND NOT EXISTS (SELECT 1 FROM face_person_matches m"
            "  WHERE m.face_id = cm.face_id AND m.person_id = cm.person_id)"
            " ON CONFLICT DO NOTHING"), ids)
        # Guesses made of them since are made again, those in a library the caller doesn't edit left as they are.
        guessed = list(session.execute(text(
            "DELETE FROM face_person_matches m USING faces f, assets a"
            " WHERE m.person_id = :into AND NOT m.confirmed AND m.created_at > :made"
            " AND f.face_id = m.face_id AND a.asset_id = f.asset_id"
            " AND (CAST(:libraries AS text[]) IS NULL OR a.library_id = ANY(CAST(:libraries AS text[])))"
            " RETURNING m.face_id"), {**ids, "libraries": self._libraries}).scalars())
        session.execute(text("UPDATE faces SET person_id = NULL WHERE face_id = ANY(:g)"), {"g": guessed})
        session.execute(text("UPDATE people_changes SET undone_at = :now WHERE change_id = :c"),
                        {**ids, "now": utcnow()})
        self._delete_if_unmade(change.into_id)

        people = PersonRepository(session)
        touched = {change.person_id, change.into_id} | {f.now for f in faces if f.back}
        for person_id in sorted(p for p in touched if p):
            people.recompute(person_id, shown_by=change.person_face_id if person_id == change.person_id else None)
        _mark_clusters_dirty(session)
        session.commit()
        if guessed:  # upkeep reads only the clearest unnamed faces, so it may never come to these
            FaceRepository(session).propagate_assignments(face_ids=guessed)
        moved = [bool(f.back) for f in faces if f.was == change.person_id]
        return Undone(change, returned=sum(moved), stayed=len(moved) - sum(moved))

    def _gone_since(self, change: Change) -> Change | None:
        """The change that merged or deleted who the faces went to, when they aren't there any more."""
        if change.into_id is None or self._session.execute(
                text("SELECT 1 FROM people WHERE person_id = :p"), {"p": change.into_id}).first():
            return None
        return self._one("c.person_id = :p AND c.undone_at IS NULL ORDER BY c.change_id DESC LIMIT 1",
                         p=change.into_id)

    def _delete_if_unmade(self, person_id: str | None) -> None:
        """Whom an undone change made (a named or a dismissed group) goes when they have no faces left."""
        self._session.execute(text(
            "DELETE FROM people p WHERE p.person_id = :p"
            " AND NOT EXISTS (SELECT 1 FROM face_person_matches m WHERE m.person_id = p.person_id)"
            " AND NOT EXISTS (SELECT 1 FROM faces f WHERE f.person_id = p.person_id)"
            " AND EXISTS (SELECT 1 FROM people_changes c WHERE c.into_id = p.person_id"
            "  AND c.action IN ('name', 'dismiss') AND c.undone_at IS NOT NULL)"), {"p": person_id})
