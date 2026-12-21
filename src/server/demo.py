"""Try it as a viewer: a demo server (try.lumiverb.io, docs/demo-server.md)
lets anyone in, with no password, as the one viewer its env file names
(LUMIVERB_DEMO_VIEWER, an email). Off unless that names a viewer who isn't a
server admin, in an account that isn't deleted.

A demo session reads only: its token says it's one (the "demo" claim), and
the middleware refuses it anything but a read, whatever the viewer's roles
on each library. Visitors share the one person, so nothing one of them does
is seen by the next. The setting removed, or that person no longer the
demo's viewer, ends every demo session at its next request."""

from __future__ import annotations

import logging

from sqlmodel import Session

from src.server.config import get_settings
from src.server.repository.control_plane import TenantRepository, UserRepository

logger = logging.getLogger(__name__)

# What a demo session may send: reads. Nothing else, a sign-out included (routers/auth.py, which the
# middleware doesn't see), is let through.
READS = frozenset({"GET", "HEAD"})


# A demo server without LUMIVERB_EXPOSURE.
OPEN_EVERYWHERE = ("LUMIVERB_DEMO_VIEWER is set and LUMIVERB_EXPOSURE isn't: every route answers from anywhere, "
                   "signing in with a password too. Set LUMIVERB_EXPOSURE=demo in the env file and restart Lumiverb.")


def named() -> bool:
    """The env file names a demo's viewer (whoever they are: demo_viewer says whether the demo is on)."""
    return bool(get_settings().lumiverb_demo_viewer.strip())


def open_everywhere() -> str | None:
    """What to say of a demo server that holds back no route from elsewhere (src/server/api/exposure.py), or
    None. It's allowed (docs/demo-server.md, "Turning it off"), so it's said, in the API's log as it starts and
    on the Admin page (system_health.py demo_row), and stops nothing."""
    return OPEN_EVERYWHERE if named() and not get_settings().lumiverb_exposure else None


def warn_if_open_everywhere() -> None:
    """open_everywhere, in the log (the API calls it as it starts)."""
    if warning := open_everywhere():
        logger.warning(warning)


def demo_viewer(session: Session):
    """The person demo sessions are, or None while the demo is off."""
    email = get_settings().lumiverb_demo_viewer.strip()
    if not email:
        return None
    user = UserRepository(session).get_by_email(email)
    if user is None or user.role != "viewer" or user.server_admin or TenantRepository(session).gone(user.tenant_id):
        logger.warning("LUMIVERB_DEMO_VIEWER names %s, who isn't a viewer here (one who isn't a server admin, "
                       "in an account that isn't deleted): the demo is off", email)
        return None
    return user


def is_demo_viewer(session: Session, user) -> bool:
    """A demo session's person is still the demo's viewer."""
    viewer = demo_viewer(session)
    return viewer is not None and user is not None and viewer.user_id == user.user_id
