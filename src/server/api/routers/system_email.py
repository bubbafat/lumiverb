"""How this server sends email (Settings › Email; src/server/mail.py): with one of the installed plug-ins that send
it, or not at all. The install's, so its server admins' alone.

GET  /v1/system/email       — what it's sent with, each plug-in that could, and how the last one went
PUT  /v1/system/email       — choose one, who it's from, and its settings; or turn email off
POST /v1/system/email/test  — an email to whoever asks, answered once it's sent or has failed

Whoever chooses where reset links go could take over any account here, so a choice asks for the person's password
again (auth.py person_confirms). Turning email off doesn't.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from src.server import mail
from src.server.api.dependencies import get_current_user_id, require_server_admin
from src.server.api.errors import ApiError, ConflictError
from src.server.api.routers.auth import person_confirms
from src.server.api.routers.plugins import (
    RunningOut,
    SettingOut,
    SettingsChange,
    _by,
    _check,
    _running,
    _said,
)
from src.server.config import get_settings
from src.server.database import get_control_session
from src.server.models.request_model import RequestModel
from src.server.plugin_catalog import entries
from src.server.plugin_settings import SERVER, PluginSettingsRepository
from src.server.plugin_settings import shown as setting_shown
from src.server.repository.control_plane import UserRepository
from src.server.repository.server_email import FROM_NAME, ServerEmailRepository
from src.shared.utils import utcnow

router = APIRouter(prefix="/v1/system/email", tags=["system"], dependencies=[Depends(require_server_admin)])

SIGNED_IN = "Email is set up signed in, not with an API key: in the web app, Settings › Email."


class EmailSender(BaseModel):
    """An installed plug-in that sends email."""

    plugin_id: str
    title: str
    description: str
    author: str | None = None
    homepage: str | None = None
    settings: list[SettingOut]


class EmailOut(BaseModel):
    sender: str | None = None  # the plug-in chosen; None: email is off
    from_address: str = ""
    from_name: str = FROM_NAME
    senders: list[EmailSender]
    default_sender: str | None = None  # the one to offer until one is chosen; None: none is installed
    problem: str | None = None  # why the one chosen can't send at all (not installed, a key this server can't read)
    running: RunningOut | None = None  # its process, as the plug-in runner last said
    last_at: datetime | None = None  # the last email tried since it was chosen, and why it wasn't sent
    last_error: str | None = None
    # Where a link in an email leads (None: this server doesn't know its own address), and whether that opens on this
    # machine alone.
    links_open_at: str | None = None
    links_only_here: bool = False
    env_unused: bool = False  # the env file still has SMTP_*, which nothing reads any more


class EmailChange(RequestModel):
    sender: str | None  # null turns email off; the rest is then left as it is
    from_address: str = Field(default="", max_length=320)
    from_name: str = Field(default=FROM_NAME, max_length=100)
    # The plug-in's settings it changes, as PUT /v1/plugins/{id}/settings takes them.
    settings: dict[str, int | float | bool | str | None] = Field(default_factory=dict, max_length=100)
    current_password: str | None = None  # the asker's own, unless email is being turned off


class EmailTest(BaseModel):
    to: str
    sent: bool
    why: str | None = None  # why it wasn't


def _senders():
    return [e for e in entries() if mail.EMAIL in e.installed.manifest.sends]


def _default(ids: list[str]) -> str | None:
    """SMTP, which nearly any email service takes; without it, the first there is."""
    return mail.SMTP if mail.SMTP in ids else next(iter(ids), None)


def _out() -> EmailOut:
    now = mail.chosen()
    row, opens_at = now.row, mail.links_open_at()
    running = None
    if now.provider:
        running = RunningOut(state="starting") if mail.starting(row.sender, row.changed_at) else _running(row.sender, _said())
    with get_control_session() as control:
        saved = PluginSettingsRepository(control, SERVER)
        senders = [EmailSender(
            plugin_id=e.spec.plugin_id, title=e.spec.title, description=e.spec.description,
            author=e.installed.manifest.author or None, homepage=e.installed.manifest.homepage or None,
            settings=[SettingOut(**setting_shown(s, saved.get(e.spec.plugin_id), editable=True))
                      for s in e.installed.manifest.settings]) for e in _senders()]
        env_unused = bool(get_settings().smtp_host) and ServerEmailRepository(control).chosen_before()
    return EmailOut(
        sender=row.sender, from_address=row.from_address, from_name=row.from_name, senders=senders,
        default_sender=_default([s.plugin_id for s in senders]), problem=now.why_not, running=running,
        last_at=row.last_at, last_error=row.last_error, links_open_at=opens_at[0] if opens_at else None,
        links_only_here=bool(opens_at) and mail.only_here(opens_at[0]), env_unused=env_unused)


@router.get("", response_model=EmailOut)
def get_email() -> EmailOut:
    """How this server's email is sent."""
    return _out()


@router.put("", response_model=EmailOut)
def choose_email(body: EmailChange, request: Request) -> EmailOut:
    """Choose what sends it: 422 invalid_from (details.field) for who it's from, 422 invalid_settings (details.errors
    by key) for a setting its schema or the plug-in refuses, or one it can't do without. In use within seconds."""
    by, now = _by(request), utcnow()
    if body.sender is None:
        with get_control_session() as control:
            repo = ServerEmailRepository(control)
            was = repo.get()
            repo.choose(None, was.from_address, was.from_name, by=by, now=now)
            control.commit()
        return _out()
    entry = next((e for e in _senders() if e.spec.plugin_id == body.sender), None)
    if entry is None:
        raise ApiError(404, "no_such_sender", "No installed plug-in of that name sends email.")
    address, name = body.from_address.strip(), body.from_name.strip()
    if not mail.is_address(address):
        raise ApiError(422, "invalid_from", "Enter the address email comes from, like lumiverb@example.com.",
                       {"field": "from_address"})
    if not name.isprintable():
        raise ApiError(422, "invalid_from", "Enter a name on one line.", {"field": "from_name"})
    with get_control_session() as control:
        settings = PluginSettingsRepository(control, SERVER)

        def first(after: dict) -> None:
            if absent := mail.missing(entry.installed.manifest, after):
                raise ApiError(422, "invalid_settings", f"{entry.spec.title} needs more to send email.", {"errors": absent})
            person_confirms(request, body.current_password, SIGNED_IN)

        after, _ = _check(entry, SERVER, settings.get(body.sender), SettingsChange(settings=body.settings), {}, first)
        settings.save(body.sender, after, by=by, now=now)
        ServerEmailRepository(control).choose(body.sender, address, name or FROM_NAME, by=by, now=now)
        control.commit()
    return _out()


@router.post("/test", response_model=EmailTest)
def test_email(user_id: Annotated[str, Depends(get_current_user_id)]) -> EmailTest:
    """An email to whoever asks, at the address they sign in with. 409 email_off while there's nothing to send with."""
    chosen = mail.chosen()
    if chosen.provider is None:
        raise ConflictError("email_off", chosen.why_not or "Email is off.")
    with get_control_session() as control:
        user = UserRepository(control).get_by_id(user_id)
    if user is None:
        raise ApiError(403, "signed_in_only", SIGNED_IN)
    why = chosen.provider.send(mail.Message(
        user.email, "Lumiverb can send email",
        "This is the test you asked for in Settings › Email. When someone forgets their password, their link to "
        "choose a new one comes the same way."))
    return EmailTest(to=user.email, sent=why is None, why=why)
