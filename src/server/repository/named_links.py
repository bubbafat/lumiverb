"""Named links (/media/<name>), in the control database: a name is one thing's on the whole server."""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy import text
from sqlmodel import Session, select

from src.server.models.control_plane import NamedLink

MAX_NAME = 80


def link_name(typed: str) -> str:
    """A name as it's kept and looked up, whatever was typed: "Picture of me" is "picture-of-me", "Café" is "cafe".
    Lowercase letters, numbers and hyphens (never a dot: a web server takes one for a file's); "" when that leaves
    nothing. The web app shows it as it's typed (src/ui/web/src/lib/linkName.ts)."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", typed) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")


class NamedLinkRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, name: str) -> NamedLink | None:
        return self._session.get(NamedLink, name)

    def listed(self, tenant_id: str, *, made_by: str | None) -> list[NamedLink]:
        """The account's links, by name: one maker's, or everyone's (None)."""
        stmt = select(NamedLink).where(NamedLink.tenant_id == tenant_id).order_by(NamedLink.name)
        if made_by is not None:
            stmt = stmt.where(NamedLink.made_by == made_by)
        return list(self._session.exec(stmt).all())

    def save(self, link: NamedLink) -> None:
        self._session.add(link)
        self._session.commit()
        self._session.refresh(link)

    def end(self, link: NamedLink) -> None:
        self._session.delete(link)
        self._session.commit()

    def end_all(self, tenant_id: str) -> None:
        """Every link of an account; the caller commits."""
        self._session.execute(text("DELETE FROM named_links WHERE tenant_id = :t"), {"t": tenant_id})
