"""How this server sends email (src/server/mail.py, Settings › Email's routes) with a real control database and, for a
plug-in, a socket of the test's own that keeps what it's asked: the server admin chooses one of the installed
plug-ins that send email, or none, and only with their password; what sends an email never knows which it is; a
password reset's link goes out with it, to the address people open Lumiverb at. What goes wrong is said, on the page,
in the log and on the Admin page, without a secret or who it was to. The env file's SMTP_* are taken once, by one
worker, and never over a choice."""

from __future__ import annotations

import json
import logging
import os
import shutil
import socketserver
import tempfile
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from src.server import mail
from src.server.api import rate_limit
from src.server.api.main import app
from src.server.config import Settings, get_settings
from src.server.database import get_control_session
from src.server.own_plugins import install_own
from src.server.plugin_catalog import OnSomewhere, installed, server_settings
from src.server.plugin_client import socket_path, sockets_dir
from src.server.plugin_runner import state_file
from src.server.repository.server_email import ServerEmailRepository
from src.server.sealing import is_sealed
from src.server.sealing import new_key as new_secrets_key
from src.shared.utils import utcnow
from tests.made_keys import bearer, new_key
from tests.real_account import admin_with_database, drop_databases, someone
from tests.test_first_run_setup import (  # noqa: F401 (control: a fixture)
    HERE,
    LAN,
    LOCALHOST,
    PASSWORD,
    control,
)

pytestmark = pytest.mark.slow

ADMIN = "robert@example.com"
KEY = "re_not-a-real-key"
FROM = {"from_address": "noreply@example.com", "from_name": "Lumiverb at home"}
ENV = {"SMTP_HOST": "smtp.example.com", "SMTP_PORT": "2587", "SMTP_USER": "ada", "SMTP_PASSWORD": "not-a-real-password",
       "SMTP_FROM": "Our photos <noreply@example.com>"}


class Plugin:
    """A plug-in running, as the API meets it: its socket, and what the runner says of it."""

    def __init__(self, data: Path, plugin_id: str) -> None:
        self.data, self.plugin_id = data, plugin_id
        self.asked: list[dict] = []
        self.answer: dict = {"sent": True}
        self.says("ready")
        sockets_dir(data).mkdir(parents=True, exist_ok=True)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def address_string(self) -> str:
                return "lumiverb"

            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:  # noqa: N802
                outer.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                raw = json.dumps(outer.answer).encode()
                self.send_response(200 if self.path == "/v1/email" else 404)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = socketserver.ThreadingUnixStreamServer(str(socket_path(data, plugin_id)), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def says(self, state: str, why: str | None = None) -> None:
        file = state_file(self.data)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps({"at": utcnow().isoformat(), "plugins": {self.plugin_id: {"state": state, "why": why}}}))


@pytest.fixture
def data(control, monkeypatch) -> Iterator[Path]:  # noqa: F811
    """An install with Lumiverb's own plug-ins, its data in a folder short enough for a socket's path."""
    root = Path(tempfile.mkdtemp(prefix="lvm", dir="/tmp"))
    monkeypatch.setenv("DATA_DIR", str(root))
    monkeypatch.setenv("LUMIVERB_SECRETS_KEY", new_secrets_key())
    monkeypatch.setenv("APP_HOST", "https://lumiverb.example.com/")
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    for limiter in (rate_limit.login_limiter, rate_limit.forgot_password_limiter, rate_limit.password_check_limiter):
        monkeypatch.setattr(limiter, "_hits", {})
    install_own(control, root, say=lambda _: None)
    yield root
    get_settings.cache_clear()
    for folder, _dirs, _files in os.walk(root):
        os.chmod(folder, 0o755)
    shutil.rmtree(root)


@pytest.fixture
def client(data, control) -> Iterator[tuple[TestClient, dict[str, str], str]]:  # noqa: F811
    """The server admin signed in: (client, their headers, their account)."""
    with TestClient(app, client=HERE, base_url=LOCALHOST) as c:
        robert, tenant_id = admin_with_database(c, control)
        yield c, robert, tenant_id
    drop_databases(control)


def _resend(**change) -> dict:
    return {"sender": "resend", **FROM, "settings": {"api_key": KEY}, "current_password": PASSWORD, **change}


def _row(c: TestClient, headers: dict[str, str]) -> dict | None:
    return next((r for r in c.get("/v1/system/health", headers=headers).json()["rows"] if r["key"] == "email"), None)


def test_a_server_admin_chooses_what_sends_email_and_a_reset_link_goes_with_it(client, data, caplog):
    c, robert, tenant_id = client
    ours = c.get("/v1/system/email", headers=robert).json()
    assert ours["sender"] is None and ours["problem"] is None and ours["running"] is None and ours["env_unused"] is False
    assert [s["plugin_id"] for s in ours["senders"]] == ["resend", "smtp"] and ours["default_sender"] == "smtp"
    assert ours["links_open_at"] == "https://lumiverb.example.com" and ours["links_only_here"] is False
    assert mail.get_email_provider() is None and _row(c, robert) is None, "off is a choice, not a fault"
    off = c.post("/v1/system/email/test", headers=robert)
    assert (off.status_code, off.json()["error"]["code"]) == (409, "email_off")
    assert c.get("/v1/setup").json()["reset_unavailable"].startswith("Password reset isn't set up here.")

    # Whoever chooses where reset links go could take any account over: their password, again.
    for headers, password, refusal in (
            (robert, None, (400, "password_needed")), (robert, "not it", (400, "wrong_password")),
            (bearer(new_key(robert, "cli")), PASSWORD, (403, "server_admin_required"))):
        unsure = c.put("/v1/system/email", json=_resend(current_password=password), headers=headers)
        assert (unsure.status_code, unsure.json()["error"]["code"]) == refusal
    assert mail.get_email_provider() is None
    chosen = c.put("/v1/system/email", json=_resend(), headers=robert)
    assert chosen.status_code == 200, chosen.text
    said = chosen.json()
    assert (said["sender"], said["from_address"], said["from_name"], said["problem"]) == (
        "resend", "noreply@example.com", "Lumiverb at home", None)
    (key,) = next(s for s in said["senders"] if s["plugin_id"] == "resend")["settings"]
    assert key["set"] is True and key["value"] is None and key["required"] is True and KEY not in chosen.text
    with get_control_session() as session:
        assert is_sealed(session.execute(text(
            "SELECT chosen->>'api_key' FROM plugin_server_settings WHERE plugin_id = 'resend'")).scalar())
    assert KEY not in repr(mail.get_email_provider())
    # The runner runs it, and only it, for no account's sake; its key is in no file.
    found = installed()
    assert OnSomewhere()(found) == {"resend"} and server_settings("resend", found["resend"].manifest) == {}

    # Not running yet: said, and why.
    assert _row(c, robert)["reason"] == "Resend can't send now: the plug-in runner isn't running."
    plugin = Plugin(data, "resend")
    for just_chosen in ("off", "starting"):  # until the runner looks again, it says it's off
        plugin.says(just_chosen, "It starts when it's chosen")
        assert c.get("/v1/system/email", headers=robert).json()["running"]["state"] == "starting"
        assert (_row(c, robert)["state"], _row(c, robert)["reason"]) == ("green", "Resend is starting.")
        why = mail.get_email_provider().send(mail.Message(ADMIN, "Hello", "Hello."))
        assert why == "Resend is still starting: try again in a few seconds" and plugin.asked == []
    c.put("/v1/system/email", json=_resend(settings={}), headers=robert)
    plugin.says("ready")
    assert _row(c, robert) | {"checked_at": None} == {
        "key": "email", "title": "Email", "state": "green", "reason": "Sent with Resend.", "link": "/settings/email",
        "checked_at": None}

    # A reset, from anywhere: the link, to the address people open Lumiverb at.
    with TestClient(app, client=LAN) as elsewhere:
        assert elsewhere.get("/v1/setup").json()["reset_unavailable"] is None
        for email in (ADMIN, "nobody@example.com"):
            assert elsewhere.post("/v1/auth/forgot-password", json={"email": email}).status_code == 204
    (sent,) = plugin.asked
    assert (sent["to"], sent["subject"]) == (ADMIN, "Reset your Lumiverb password")
    assert sent["from"] == {"address": "noreply@example.com", "name": "Lumiverb at home"}
    assert sent["settings"] == {"api_key": KEY} and sent["timeout_sec"] == 30.0
    link = sent["text"].split()[-1]
    assert link.startswith("https://lumiverb.example.com/reset-password#token=") and "?" not in link
    done = c.post("/v1/auth/reset-password", json={"token": link.split("#token=")[1], "password": "an entirely new one"})
    assert done.status_code == 200, "the link works"


def test_a_test_email_says_how_it_went(client, data, caplog):
    c, robert, _ = client
    c.put("/v1/system/email", json=_resend(), headers=robert)
    plugin = Plugin(data, "resend")
    assert c.post("/v1/system/email/test", headers=robert).json() == {"to": ADMIN, "sent": True, "why": None}
    assert plugin.asked[0]["to"] == ADMIN
    assert c.get("/v1/system/email", headers=robert).json()["last_error"] is None

    # What went wrong is told whole to whoever asked, and never with the key, nor kept with who it was to.
    plugin.answer = {"sent": False, "why": f"550 <{ADMIN.upper()}>\nrefused, with {KEY}\x1b[31m " + "x" * 500}
    with caplog.at_level(logging.ERROR, logger=mail.__name__):
        why = c.post("/v1/system/email/test", headers=robert).json()["why"]
    assert why.startswith("550 <the address> refused, with … [31m xxx") and len(why) == mail.WHY_MAX
    assert [r.getMessage() for r in caplog.records] == [f"An email couldn't be sent with Resend: {why}"]
    assert c.get("/v1/system/email", headers=robert).json()["last_error"] == why
    row = _row(c, robert)
    assert row["state"] == "red" and row["reason"].startswith("The last email wasn't sent (just now): 550")

    # Nor with a link in it, quoted whole or as it was encoded, or the key as it's sent when it was pasted with spaces.
    c.put("/v1/system/email", json=_resend(settings={"api_key": f" {KEY}\n"}), headers=robert)
    link = "https://lumiverb.example.com/reset-password#token=abc123"
    plugin.answer = {"sent": False, "why": f"552 no: {KEY}, Open {link} now, reset-password#token=3Dabc123"}
    why = mail.get_email_provider().send(mail.Message(ADMIN, "Hello", f"Open {link} now"))
    assert why == "552 no: …, Open … now, reset-password#token=…"

    plugin.answer = {"sent": "yes"}
    assert c.post("/v1/system/email/test", headers=robert).json()["why"] == "Resend didn't say why"
    plugin.server.shutdown()
    plugin.server.server_close()
    assert c.post("/v1/system/email/test", headers=robert).json()["why"].startswith("Resend didn't answer (")
    plugin.says("stopped", "It kept stopping")
    assert "It kept stopping" in c.post("/v1/system/email/test", headers=robert).json()["why"]

    # Set up again: how the last one went was the old way's.
    again = c.put("/v1/system/email", json=_resend(settings={}), headers=robert).json()
    assert again["last_error"] is None and again["last_at"] is None and mail.get_email_provider() is not None


def test_what_wont_do_is_refused_before_the_password_is_asked(client):
    c, robert, _ = client

    def refused(**change) -> tuple[int, str, dict]:
        r = c.put("/v1/system/email", json=_resend(current_password=None, **change), headers=robert)
        return r.status_code, r.json()["error"]["code"], r.json()["error"]["details"]

    assert refused(settings={}) == (422, "invalid_settings", {"errors": {"api_key": "It's needed"}})
    assert refused(settings={"nonsense": 1})[:2] == (422, "invalid_settings")
    for address in ("", "nobody", "a@b\nBcc: c@d", "Ada <ada@example.com>", "a@b, c@d"):
        assert refused(from_address=address) == (422, "invalid_from", {"field": "from_address"}), address
    assert refused(from_name="two\nlines") == (422, "invalid_from", {"field": "from_name"})
    assert refused(sender="geonames")[:2] == (404, "no_such_sender")
    assert refused(sender="nothing")[:2] == (404, "no_such_sender")
    assert mail.get_email_provider() is None


def test_a_saved_password_never_follows_to_another_mail_server(client):
    c, robert, _ = client
    ours = {"host": "smtp.example.com", "user": "ada", "password": "open sesame"}
    assert c.put("/v1/system/email", json=_resend(sender="smtp", settings=ours), headers=robert).status_code == 200

    def change(**settings):
        return c.put("/v1/system/email", json=_resend(sender="smtp", settings=settings), headers=robert)

    assert change(port=2587).status_code == 200 and change(host="smtp.example.com").status_code == 200
    r = change(host="evil.example")
    assert (r.status_code, r.json()["error"]["details"]["errors"]) == (
        422, {"password": "Enter it again: Mail server has changed"})
    assert mail.get_email_provider().settings["host"] == "smtp.example.com"
    for none in (None, ""):
        assert change(host="mail.example.com", password=none).status_code == 200, "or taken away"
        assert mail.get_email_provider().settings["password"] == ""


def test_a_plug_in_that_checks_its_settings_sees_them_once_the_password_is_given(client, data, monkeypatch):
    import dataclasses

    from src.server.api.routers import system_email

    c, robert, _ = client
    plugin, senders = Plugin(data, "resend"), system_email._senders

    def checking():
        return [dataclasses.replace(e, installed=dataclasses.replace(
            e.installed, manifest=dataclasses.replace(e.installed.manifest, check_settings=True))) for e in senders()]

    monkeypatch.setattr(system_email, "_senders", checking)
    r = c.put("/v1/system/email", json=_resend(current_password=None), headers=robert)
    assert r.json()["error"]["code"] == "password_needed" and plugin.asked == []
    assert c.put("/v1/system/email", json=_resend(), headers=robert).status_code == 200
    assert [a["settings"] for a in plugin.asked] == [{"api_key": KEY}]


def test_one_that_never_starts_is_said_after_a_minute(client, data):
    c, robert, _ = client
    c.put("/v1/system/email", json=_resend(), headers=robert)
    Plugin(data, "resend").says("off", "It starts when it's chosen")
    assert _row(c, robert)["reason"] == "Resend is starting."
    with get_control_session() as session:
        session.execute(text("UPDATE server_email SET changed_at = changed_at - interval '2 minutes'"))
        session.commit()
    row = _row(c, robert)
    assert row["state"] == "red" and row["reason"].startswith("Resend can't send now: ")


def test_it_is_the_installs_and_no_accounts(client):
    c, robert, tenant_id = client
    theirs = someone(c, tenant_id, "admin")
    for method, path in (("GET", ""), ("PUT", ""), ("POST", "/test")):
        r = c.request(method, f"/v1/system/email{path}", headers=theirs, json=_resend() if method == "PUT" else None)
        assert (r.status_code, r.json()["error"]["code"]) == (403, "server_admin_required")
    assert _row(c, theirs) is None
    # No account's switch or settings, the server admin's own included.
    assert [p["plugin_id"] for p in c.get("/v1/plugins", headers=robert).json()["plugins"]] == ["geonames"]
    assert c.put("/v1/plugins/smtp", json={"enabled": True}, headers=robert).status_code == 404
    for scope in ("settings", "server-settings"):
        assert c.put(f"/v1/plugins/smtp/{scope}", json={"settings": {"host": "evil.example"}},
                     headers=robert).status_code == 404


def test_off_needs_no_password_and_keeps_what_was_typed(client):
    c, robert, _ = client
    c.put("/v1/system/email", json=_resend(), headers=robert)
    off = c.put("/v1/system/email", json={"sender": None}, headers=robert).json()
    assert off["sender"] is None and off["from_address"] == "noreply@example.com" and off["problem"] is None
    assert mail.get_email_provider() is None and OnSomewhere()(installed()) == set()
    assert c.put("/v1/system/email", json=_resend(settings={}), headers=robert).status_code == 200, "its key is kept"


def test_one_that_cant_send_any_more_is_said(client, monkeypatch):
    c, robert, _ = client
    c.put("/v1/system/email", json=_resend(), headers=robert)
    # Restored on another install: its key can't be read there.
    monkeypatch.setenv("LUMIVERB_SECRETS_KEY", new_secrets_key())
    get_settings.cache_clear()
    said = c.get("/v1/system/email", headers=robert).json()
    assert said["problem"] == "Resend isn't fully set up: API key can't be read, or was never given"
    assert mail.get_email_provider() is None and _row(c, robert)["state"] == "red"
    r = c.put("/v1/system/email", json=_resend(settings={}), headers=robert)
    assert r.json()["error"]["details"]["errors"] == {"api_key": "It can't be read here: enter it again"}
    # A password it can do without is said too: it's set, and can't be used.
    c.put("/v1/system/email", json=_resend(sender="smtp", settings={"host": "smtp.example.com", "password": "x"}),
          headers=robert)
    monkeypatch.setenv("LUMIVERB_SECRETS_KEY", new_secrets_key())
    get_settings.cache_clear()
    assert "Password can't be read" in c.get("/v1/system/email", headers=robert).json()["problem"]
    c.put("/v1/system/email", json=_resend(), headers=robert)
    # Uninstalled: the server admin is told what stops, and the page says it's gone.
    from src.server.plugin_install import impact, uninstall

    data = Path(get_settings().data_dir)
    with get_control_session() as session:
        assert any("reset link" in line for line in impact("resend", session=session, data=data).stops)
        assert not any("reset link" in line for line in impact("smtp", session=session, data=data).stops)
        uninstall("resend", "keep", data=data, session=session, by="robert", now=utcnow())
    assert "resend isn't installed" in c.get("/v1/system/email", headers=robert).json()["problem"]


def test_a_reset_on_a_mac_other_devices_use_leads_to_where_they_open_it(client, data, monkeypatch):
    c, robert, _ = client
    c.put("/v1/system/email", json=_resend(), headers=robert)
    plugin = Plugin(data, "resend")
    from src.server import invites

    monkeypatch.setattr(invites, "where_people_open_it", lambda: ["http://studio.local:6464", "http://192.0.2.7:6464"])
    with TestClient(app, client=LAN) as elsewhere:
        assert elsewhere.post("/v1/auth/forgot-password", json={"email": ADMIN}).status_code == 204
    said = plugin.asked[0]["text"]
    assert said.index("http://studio.local:6464/reset") < said.index("If that doesn't open") < said.index("http://192.0.2.7")
    monkeypatch.setattr(invites, "where_people_open_it", lambda: ["http://localhost:6464"])
    assert c.get("/v1/system/email", headers=robert).json()["links_only_here"] is True
    monkeypatch.setattr(invites, "where_people_open_it", lambda: [""])
    assert c.get("/v1/system/email", headers=robert).json()["links_open_at"] is None
    assert "APP_HOST" in _row(c, robert)["reason"]
    with TestClient(app, client=LAN) as elsewhere:
        assert elsewhere.post("/v1/auth/forgot-password", json={"email": ADMIN}).status_code == 501


# --- The env file's SMTP_* --------------------------------------------------------


@pytest.fixture
def env(data, monkeypatch):
    """The env file as it was before Settings › Email."""
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()


def _chosen():
    with get_control_session() as session:
        return ServerEmailRepository(session).get()


def test_the_env_files_smtp_is_taken_once_as_the_api_starts(env, client, caplog):
    """The API started with it (client): it's what email is sent with, its password sealed and never said."""
    c, robert, _ = client
    provider = mail.get_email_provider()
    assert (provider.plugin_id, provider.from_address, provider.from_name) == ("smtp", "noreply@example.com", "Our photos")
    assert provider.settings == {"host": "smtp.example.com", "port": 2587, "security": "starttls", "user": "ada",
                                 "password": "not-a-real-password"}
    assert "not-a-real-password" not in caplog.text
    with get_control_session() as session:
        assert is_sealed(session.execute(text(
            "SELECT chosen->>'password' FROM plugin_server_settings WHERE plugin_id = 'smtp'")).scalar())
    assert c.get("/v1/system/email", headers=robert).json()["env_unused"] is True
    # Turned off, it stays off, whatever the env file still says.
    c.put("/v1/system/email", json={"sender": None}, headers=robert)
    mail.take_from_env()
    assert _chosen().sender is None


def test_workers_starting_at_once_take_it_once(env):
    began = threading.Barrier(4)

    def start() -> None:
        began.wait()
        mail.take_from_env()

    threads = [threading.Thread(target=start) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert _chosen().sender == "smtp" and mail.get_email_provider() is not None


@pytest.mark.parametrize(("name", "value"), [("SMTP_PASSWORD", ""), ("SMTP_FROM", "nobody"), ("SMTP_HOST", "not a host")])
def test_an_env_file_that_wont_do_chooses_nothing(env, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    mail.take_from_env()
    assert _chosen().sender is None and mail.get_email_provider() is None
    monkeypatch.setenv(name, ENV[name])
    get_settings.cache_clear()
    mail.take_from_env()
    assert _chosen().sender == "smtp", "put right, the next start takes it"


@pytest.mark.fast
def test_how_long_it_waits_can_be_changed_or_the_limit_taken_away(monkeypatch):
    assert Settings.model_fields["lumiverb_email_timeout_sec"].default == 30.0
    for not_a_time in ("-1", "inf", "nan"):
        monkeypatch.setenv("LUMIVERB_EMAIL_TIMEOUT_SEC", not_a_time)
        with pytest.raises(ValueError):
            Settings()
