"""Whether phones back up here, into which library, and how long a half-sent file is kept: the account's, set by a
server admin (Settings › Phone backup)."""

from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from src.server.repository.system_metadata import SystemMetadataRepository

KEY = "phone_backup"
# A half-sent file goes this many days after its last byte: a paused file and a long trip fit in it.
KEEP_DAYS = 30
MOST_DAYS = 3650


@dataclass(frozen=True)
class Settings:
    library_id: str | None = None  # None: off
    keep_days: int = KEEP_DAYS


def read(session: Session) -> Settings:
    try:
        said = json.loads(SystemMetadataRepository(session).get_value(KEY) or "{}")
    except ValueError:
        said = {}
    library_id, days = said.get("library_id"), said.get("keep_days")
    return Settings(library_id if isinstance(library_id, str) else None,
                    days if isinstance(days, int) and 1 <= days <= MOST_DAYS else KEEP_DAYS)


def write(session: Session, chosen: Settings) -> None:
    """Commits."""
    SystemMetadataRepository(session).set_value(
        KEY, json.dumps({"library_id": chosen.library_id, "keep_days": chosen.keep_days}))


def library(session: Session, library_id: str | None) -> dict | None:
    """A library as landing.py takes it, or None: none chosen (it's off), or deleted since."""
    if library_id is None:
        return None
    row = session.execute(text("SELECT library_id, name, root_path, reader, status, is_public FROM libraries"
                               " WHERE library_id = :l"), {"l": library_id}).mappings().first()
    return dict(row) if row is not None else None


def backs_up_into(session: Session, library_id: str) -> bool:
    return read(session).library_id == library_id
