"""How this server's email is sent (the control database's one row): the
plug-in the server admin chose, who it's from, and how the last one went.
No row: nobody has chosen, so the env file's SMTP_* may still be taken
(src/server/mail.py take_from_env)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session

FROM_NAME = "Lumiverb"


@dataclass(frozen=True)
class ServerEmail:
    sender: str | None = None  # the plug-in's id; None: off
    from_address: str = ""
    from_name: str = FROM_NAME
    last_at: datetime | None = None  # the last one tried since it was chosen, and why it wasn't sent (None: it was)
    last_error: str | None = None
    changed_at: datetime | None = None  # when it was chosen, or its settings changed


class ServerEmailRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self) -> ServerEmail:
        row = self._session.execute(text(
            "SELECT sender, from_address, from_name, last_at, last_error, changed_at FROM server_email")).mappings().first()
        return ServerEmail(**row) if row else ServerEmail()

    def chosen_before(self) -> bool:
        """Whether anyone has chosen: a sender, or off."""
        return self._session.execute(text("SELECT 1 FROM server_email")).first() is not None

    def choose(self, sender: str | None, from_address: str, from_name: str, *, by: str | None, now: datetime) -> None:
        """How the last one went is forgotten: it was sent as it was set up before. Doesn't commit."""
        self._session.execute(text(
            "INSERT INTO server_email (sender, from_address, from_name, changed_by, changed_at)"
            " VALUES (:sender, :address, :name, :by, :now)"
            " ON CONFLICT (one) DO UPDATE SET sender = EXCLUDED.sender, from_address = EXCLUDED.from_address,"
            "   from_name = EXCLUDED.from_name, changed_by = EXCLUDED.changed_by, changed_at = EXCLUDED.changed_at,"
            "   last_at = NULL, last_error = NULL"
        ), {"sender": sender, "address": from_address, "name": from_name, "by": by, "now": now})

    def choose_first(self, sender: str, from_address: str, from_name: str, *, by: str, now: datetime) -> bool:
        """As choose, unless someone has chosen already: whether it was. Doesn't commit."""
        return self._session.execute(text(
            "INSERT INTO server_email (sender, from_address, from_name, changed_by, changed_at)"
            " VALUES (:sender, :address, :name, :by, :now) ON CONFLICT (one) DO NOTHING"
        ), {"sender": sender, "address": from_address, "name": from_name, "by": by, "now": now}).rowcount == 1

    def went(self, sender: str, error: str | None, *, now: datetime) -> None:
        """How the last one went, while it's still the one chosen. Doesn't commit."""
        self._session.execute(text("UPDATE server_email SET last_at = :now, last_error = :error WHERE sender = :sender"),
                              {"sender": sender, "error": error, "now": now})
