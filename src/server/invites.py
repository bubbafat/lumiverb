"""Invites: an admin adds someone by email and role (routers/users.py, the web
app's Admin › Users) and gets a link to send them, instead of choosing their
password. Opening it, they choose their own and are signed in
(routers/auth.py join). Until then their password is one nobody knows.

The link is a one-time token (password_reset_tokens), good for 7 days, at
the address other people open Lumiverb at: a Mac's network addresses once
Settings › Network lets other devices use it (lifecycle/network.py): its
name (.local: Apple devices) and then its IP address (which Android phones
and some Windows PCs need); otherwise APP_HOST (a server's public URL; a
Mac's own localhost). A new link for someone who hasn't joined yet voids
the old one.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import bcrypt
from sqlmodel import Session

from src.server.config import get_settings
from src.server.lifecycle import network
from src.server.repository.control_plane import PasswordResetTokenRepository
from src.shared.utils import utcnow

INVITE_FOR = timedelta(days=7)


@dataclass(frozen=True)
class Invite:
    urls: tuple[str, ...]  # the same link at each address, the likeliest to open first
    expires_at: datetime


def unusable_password_hash() -> str:
    """A password nobody knows, hashed as any other (a login's check takes as long)."""
    return bcrypt.hashpw(secrets.token_urlsafe(32).encode(), bcrypt.gensalt(rounds=12)).decode()


def where_people_open_it() -> list[str]:
    """Plain HTTP while other devices have it (any device opens it at once),
    else HTTPS; this Mac only, its own address, on the port Settings ›
    Network says."""
    settings = get_settings()
    data = Path(settings.data_dir)
    if settings.web_port > 0 and network.managed(data, settings.nginx_config):
        chosen = network.choice(data)
        at = network.ports(data, network.default_ports(settings.web_port, settings.web_tls_port))
        if chosen.http_for_others:
            return network.addresses(at.http, "http")
        if chosen.https_for_others:
            return network.addresses(at.https, "https")
        if settings.app_host.rstrip("/") == f"http://localhost:{settings.web_port}":  # init's
            return [f"http://localhost:{at.http}"]
    return [settings.app_host.rstrip("/")]


def new_invite(session: Session, user_id: str) -> Invite:
    """The user's link; any older one they haven't used stops working."""
    tokens = PasswordResetTokenRepository(session)
    tokens.void_unused(user_id)
    plaintext = secrets.token_urlsafe(32)
    expires_at = utcnow() + INVITE_FOR
    tokens.create(user_id, plaintext, expires_at)
    # After "#": a browser never sends that part, so the token reaches no log or Referer (pages/JoinPage.tsx reads it).
    return Invite(tuple(f"{base}/join#token={plaintext}" for base in where_people_open_it()), expires_at)
