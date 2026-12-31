"""The email Lumiverb sends (a password reset's link), by the plug-in the server admin chose in Settings › Email
(ADR-023). SMTP and Resend come with Lumiverb (src/own_plugins/); anyone can write another
(docs/writing-a-plugin.md). What has an email to send asks for the provider and hands it the message, and never
knows which it is:

    provider = get_email_provider()
    if provider:
        provider.send(Message(to, subject, text))

How it goes out (connecting, signing in) is the plug-in's, in its own process: POST /v1/email on its socket, with
the message and its settings, answered once it's sent or has failed. How the last one went is kept for Settings ›
Email and the Admin page (repository/server_email.py): never who it was to, nor what it said.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parseaddr
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from src.plugins.manifest import Manifest
from src.server.config import get_settings
from src.server.database import get_control_session
from src.server.repository.server_email import FROM_NAME, ServerEmail, ServerEmailRepository
from src.shared.utils import utcnow

logger = logging.getLogger(__name__)

EMAIL = "email"  # what a manifest's sends says
SMTP = "smtp"  # what's offered until one is chosen, and what the env file's SMTP_* are for (take_from_env)
WHY_MAX = 300  # characters of a plug-in's own words
STARTS_WITHIN_SEC = 60.0  # of being chosen: past it, one that isn't up is said not to be running
ANSWER_GRACE_SEC = 5.0  # its time to answer, past the time it's given to send in
_ADDRESS = re.compile(r"[^\s@<>,;:\"()\[\]\\]+@[^\s@<>,;:\"()\[\]\\]+")


@dataclass(frozen=True)
class Message:
    to: str  # one person's address
    subject: str
    text: str


@dataclass(frozen=True)
class EmailProvider:
    """The plug-in this server's email is sent with, set up and ready to be asked."""

    plugin_id: str
    title: str
    from_address: str
    from_name: str
    settings: dict[str, Any] = field(repr=False)
    secrets: tuple[str, ...] = field(default=(), repr=False)  # of its settings: never in what's said of a failure
    chosen_at: datetime | None = None

    def send(self, message: Message) -> str | None:
        """None once it's sent, else why it wasn't: said in the log and kept for the Admin page too, so a caller with
        nobody to tell can leave it."""
        why = self._ask(message)
        if why is not None:
            logger.error("An email couldn't be sent with %s: %s", self.title, why)
        try:
            with get_control_session() as session:
                ServerEmailRepository(session).went(self.plugin_id, why, now=utcnow())
                session.commit()
        except Exception:  # noqa: BLE001 — the email went, or didn't, all the same
            logger.exception("How an email went couldn't be kept")
        return why

    def _ask(self, message: Message) -> str | None:
        from src.server.plugin_client import PluginAnswerError, ask, socket_path

        data, limit = Path(get_settings().data_dir), get_settings().lumiverb_email_timeout_sec
        if starting(self.plugin_id, self.chosen_at):
            return f"{self.title} is still starting: try again in a few seconds"
        if why := not_running(self.plugin_id):
            return f"{self.title} can't send now: {why}"
        body = {"to": message.to, "subject": message.subject, "text": message.text,
                "from": {"address": self.from_address, "name": self.from_name},
                "settings": self.settings, "timeout_sec": limit}
        try:
            answer = ask(socket_path(data, self.plugin_id), "POST", "/v1/email", body=body,
                         timeout=limit + ANSWER_GRACE_SEC if limit else None)
        except PluginAnswerError as exc:
            if isinstance(exc.__cause__, httpx.ReadTimeout):
                return (f"{self.title} said nothing for {limit + ANSWER_GRACE_SEC:g} seconds, so the email may or may"
                        " not have gone")
            return f"{self.title} didn't answer ({exc})"
        except OSError as exc:
            return f"{self.title} can't be reached ({exc})"
        if answer.get("sent") is True:
            return None
        why = answer.get("why")
        return self._told(why, message) if isinstance(why, str) and why.strip() else f"{self.title} didn't say why"

    def _told(self, why: str, message: Message) -> str:
        """Its words, on one line, without who the email was to, a link in it (whoever has a reset link can use it) or
        a secret of its settings: a mail server may quote any of them back."""
        for private in (*self.secrets, *(word for word in message.text.split() if "://" in word)):
            why = why.replace(private, "…")
        why = re.sub(r"token=\S+", "token=…", why)
        why = re.sub(re.escape(message.to), "the address", why, flags=re.IGNORECASE)
        why = " ".join("".join(c if c.isprintable() else " " for c in why).split())
        return why if len(why) <= WHY_MAX else why[:WHY_MAX - 1] + "…"


@dataclass(frozen=True)
class Chosen:
    """What the server admin chose, and the provider it makes, or why it makes none."""

    row: ServerEmail
    title: str = ""  # the plug-in's; "": none's chosen
    provider: EmailProvider | None = None
    why_not: str | None = None


def is_address(address: str) -> bool:
    return _ADDRESS.fullmatch(address) is not None


def missing(manifest: Manifest, chosen: dict[str, Any]) -> dict[str, str]:
    """Of the settings it can't do without, those not given here, and any secret this server can't read (sealed by
    another's key), by key, each with what to do."""
    from src.server.plugin_settings import SECRET, server_values
    from src.server.sealing import opened

    values = server_values(manifest, chosen)
    unread = {s.key for s in manifest.settings
              if s.type == SECRET and isinstance(chosen.get(s.key), str) and opened(chosen[s.key]) is None}
    return {s.key: "It can't be read here: enter it again" if s.key in unread else "It's needed"
            for s in manifest.settings if s.key in unread or (s.required and not str(values[s.key]).strip())}


def chosen() -> Chosen:
    from src.server.plugin_catalog import installed
    from src.server.plugin_settings import SECRET, SERVER, PluginSettingsRepository, server_values

    with get_control_session() as session:
        row = ServerEmailRepository(session).get()
        saved = PluginSettingsRepository(session, SERVER).get(row.sender) if row.sender else {}
    if row.sender is None:
        return Chosen(row)
    found = installed().get(row.sender)
    if found is None or EMAIL not in found.manifest.sends:
        return Chosen(row, row.sender, why_not=f"The plug-in {row.sender} isn't installed, or doesn't send email")
    m = found.manifest
    if absent := missing(m, saved):
        labels = [s.label for s in m.settings if s.key in absent]
        return Chosen(row, m.title, why_not=f"{m.title} isn't fully set up: {', '.join(labels)} can't be read, or was"
                                            " never given")
    values = server_values(m, saved)
    return Chosen(row, m.title, EmailProvider(
        m.plugin_id, m.title, row.from_address, row.from_name, values,
        # As they're sent: a plug-in may leave out the spaces a key was pasted with.
        tuple(v for s in m.settings if s.type == SECRET and (v := values[s.key].strip())), row.changed_at))


def get_email_provider() -> EmailProvider | None:
    """What this server's email is sent with; None when email is off, or what was chosen can't send."""
    return chosen().provider


def _said() -> dict[str, Any] | None:
    from src.server.plugin_runner import read_state

    return read_state(Path(get_settings().data_dir))


def starting(plugin_id: str, chosen_at: datetime | None) -> bool:
    """The one chosen isn't up yet, as it is for seconds after it's chosen: the runner has it as off, or not at all,
    until it next looks."""
    from src.server.plugin_runner import OFF, STARTING

    said = _said()
    if said is None:
        return False
    state = (said.get(plugin_id) or {}).get("state", OFF)
    just_chosen = chosen_at is not None and (utcnow() - chosen_at).total_seconds() < STARTS_WITHIN_SEC
    return state == STARTING or (state == OFF and just_chosen)


def not_running(plugin_id: str) -> str | None:
    """Why its process can't be asked now; None when it can."""
    from src.server.plugin_runner import not_ready

    return not_ready(_said(), plugin_id)


def links_open_at() -> list[str]:
    """Where a link in an email leads: the addresses people open Lumiverb at (as an invite's), likeliest first."""
    from src.server.invites import where_people_open_it

    return [address for address in where_people_open_it() if address]


def only_here(address: str) -> bool:
    """An address that opens Lumiverb on this machine alone."""
    return urlsplit(address).hostname in ("localhost", "127.0.0.1", "::1")


def take_from_env() -> None:
    """The env file's SMTP_*, how email was set up before it was sent by plug-ins, become the SMTP plug-in's settings,
    chosen: once, as the API starts, while nobody has chosen in Settings › Email. Nothing here stops the API."""
    s = get_settings()
    if not all((s.smtp_host, s.smtp_user, s.smtp_password, s.smtp_from)):
        return
    try:
        _take(s.smtp_host, s.smtp_port, s.smtp_user, s.smtp_password, s.smtp_from)
    except Exception:  # noqa: BLE001 — the next start tries again
        logger.exception("The env file's SMTP_* couldn't be taken into Settings › Email; the next start tries again")


def _take(host: str, port: int, user: str, password: str, sender: str) -> None:
    from src.server.plugin_catalog import installed
    from src.server.plugin_settings import SERVER, PluginSettingsRepository, changed

    name, address = parseaddr(sender)
    with get_control_session() as session:
        if ServerEmailRepository(session).chosen_before():
            return
    found = installed().get(SMTP)
    if found is None or not is_address(address):
        logger.warning("The env file's SMTP_* aren't used yet: %s", "SMTP_FROM isn't an email address"
                       if found is not None else "Lumiverb's SMTP plug-in isn't installed")
        return
    now = utcnow()
    with get_control_session() as session:
        if not ServerEmailRepository(session).choose_first(SMTP, address, name or FROM_NAME, by="lumiverb", now=now):
            return  # another worker did, just now
        settings = PluginSettingsRepository(session, SERVER)
        after, errors = changed(found.manifest, SERVER, settings.get(SMTP), {
            "host": host.strip(), "port": port, "security": "starttls", "user": user, "password": password})
        if errors:
            session.rollback()
            logger.warning("The env file's SMTP_* aren't used: %s", "; ".join(errors.values()))
            return
        settings.save(SMTP, after, by="lumiverb", now=now)
        session.commit()
    logger.info("Email is sent with SMTP, set up as the env file's SMTP_* said. Change it in Settings › Email: those"
                " lines aren't read again and can be deleted")
