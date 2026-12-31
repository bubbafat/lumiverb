"""The phones that back up here, each registered by a server admin. A phone's key is in the control database, as a
scanning computer's is (ApiKeyRepository.new_device_key), under the phone's id; what it may do: src/server/api/devices.py.
Removing a phone ends its key and forgets the phone; what it sent stays, and so does the record of it (record.py)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session
from ulid import ULID

PREFIX = "pho_"


def is_phone(device_id: str | None) -> bool:
    return device_id is not None and device_id.startswith(PREFIX)


def every(session: Session) -> list[dict[str, Any]]:
    return [dict(r) for r in session.execute(text(
        "SELECT phone_id, name, registered_at FROM phones ORDER BY name, phone_id")).mappings()]


def get(session: Session, phone_id: str) -> dict[str, Any] | None:
    row = session.execute(text("SELECT phone_id, name, registered_at FROM phones WHERE phone_id = :p"),
                          {"p": phone_id}).mappings().first()
    return dict(row) if row is not None else None


def add(session: Session, name: str, registered_by: str | None, now: datetime) -> str:
    """No commit. Its id."""
    phone_id = PREFIX + str(ULID())
    session.execute(text("INSERT INTO phones (phone_id, name, registered_at, registered_by)"
                         " VALUES (:p, :n, :now, :by)"), {"p": phone_id, "n": name, "now": now, "by": registered_by})
    return phone_id


def remove(session: Session, phone_id: str) -> bool:
    """No commit. False when there's no such phone."""
    return bool(session.execute(text("DELETE FROM phones WHERE phone_id = :p"), {"p": phone_id}).rowcount)
