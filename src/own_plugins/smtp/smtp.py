"""Lumiverb's SMTP plug-in: this server's email, handed to a mail server (ADR-023). Python's standard library, and
nothing of Lumiverb's: what it's asked and answers is docs/writing-a-plugin.md's "Sending email".

  POST /v1/email  {"to", "subject", "text", "from": {"address", "name"}, "settings", "timeout_sec"}
                  -> {"sent": true}, or {"sent": false, "why"}

The mail server's certificate and name are checked before anything is told to it (Python checks neither without a
context): the password, and the link in the text, go to that server and nobody else. Only "none" sends them in the
clear, which is for one on this machine or its own network. It keeps and logs nothing.
"""

from __future__ import annotations  # it runs on whatever python3 the machine has (a Mac's is 3.9)

import contextlib
import json
import os
import smtplib
import socket
import socketserver
import ssl
from email.errors import MessageError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, localtime, make_msgid
from http.server import BaseHTTPRequestHandler

STARTTLS, TLS, NONE = "starttls", "tls", "none"
NOT_ONE = (ValueError, IndexError, MessageError)  # what Python says of an address that isn't one


def written(sent: dict) -> EmailMessage:
    """The email itself. NOT_ONE for an address that isn't one."""
    sender = sent["from"]
    message = EmailMessage()
    message["From"] = Address(sender.get("name") or "", addr_spec=sender["address"])
    message["To"] = Address(addr_spec=sent["to"])
    message["Subject"] = sent["subject"]
    message["Date"] = format_datetime(localtime())
    message["Message-ID"] = make_msgid(domain=sender["address"].rpartition("@")[2])
    message.set_content(sent["text"])
    return message


def send(sent: dict) -> str | None:
    """None once the mail server has taken it, else why it wasn't sent."""
    settings, limit = sent["settings"], sent.get("timeout_sec") or None
    host, port = settings["host"].strip().strip("[]"), settings["port"]  # an IPv6 address may come in brackets
    try:
        message = written(sent)
    except NOT_ONE as exc:
        return f"An address isn't one an email can go to or come from ({exc})"
    try:
        deliver(settings, host, port, limit, message)
    except Exception as exc:  # noqa: BLE001 — whatever went wrong is what the server admin is told
        return why_not(exc, host, port, settings["security"], limit)
    return None


def deliver(settings: dict, host: str, port: int, limit: float | None, message: EmailMessage) -> None:
    how = settings["security"]
    context = ssl.create_default_context()
    if how == TLS:
        server = smtplib.SMTP_SSL(host, port, timeout=limit, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=limit)
    try:
        if how == STARTTLS:
            server.starttls(context=context)
        if settings["user"] or settings["password"]:
            server.login(settings["user"], settings["password"])
        server.send_message(message)
        # Taken: how the goodbye goes changes nothing.
        with contextlib.suppress(OSError):
            server.quit()
    finally:
        server.close()


def said(exc: smtplib.SMTPResponseException) -> str:
    text = exc.smtp_error.decode("utf-8", "replace") if isinstance(exc.smtp_error, bytes) else str(exc.smtp_error)
    return f"{exc.smtp_code} {text}".strip()


def why_not(exc: Exception, host: str, port: int, how: str, limit: float | None) -> str:
    """In words, for whoever set it up."""
    at = f"{host}, port {port},"
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return f"{host} didn't accept the user name and password: {said(exc)}"
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return f"{host} doesn't take email from this address: {said(exc)}"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        code, words = next(iter(exc.recipients.values()), (0, b""))
        return f"{host} refused who it was to: {said(smtplib.SMTPResponseException(code, words))}"
    if isinstance(exc, smtplib.SMTPResponseException):
        return f"{host} answered: {said(exc)}"
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        if how == STARTTLS and "STARTTLS" in str(exc):
            return f"{at} doesn't offer STARTTLS, so nothing was sent to it unencrypted"
        return f"{at} can't do what was asked: {exc}"
    if isinstance(exc, socket.gaierror):
        return f"There's no mail server at {host}: is its name right?"
    if isinstance(exc, socket.timeout):
        within = f" within {limit:g} seconds" if limit else ""
        return (f"{at} didn't answer{within}. Some hosting companies block the usual mail ports: ask "
                "your email service for another one")
    if isinstance(exc, ssl.SSLCertVerificationError):
        return f"{host}'s certificate isn't one this server trusts: {exc.verify_message}"
    if isinstance(exc, ssl.SSLError):
        return f"{at} doesn't speak TLS that way: try the other kind of encryption"
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        did = f"said nothing for {limit:g} seconds" if limit and "timed out" in str(exc) else "hung up"
        return f"{at} {did}. If it expects TLS from the start (port 465 usually does), choose TLS"
    if isinstance(exc, ConnectionRefusedError):
        return f"{host} isn't taking email on port {port}"
    return f"{at} couldn't be used: {exc or type(exc).__name__}"


class Handler(BaseHTTPRequestHandler):
    def address_string(self) -> str:  # a Unix socket's peer has no host
        return "lumiverb"

    def log_message(self, format: str, *args) -> None:  # noqa: A002 — http.server's name
        pass

    def do_GET(self) -> None:  # noqa: N802 — http.server's name
        if self.path == "/v1/health":
            self._answer(200, {"state": "ready"})
        else:
            self._answer(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 — http.server's name
        sent = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path != "/v1/email":
            self._answer(404, {"error": "not found"})
            return
        why = send(sent)
        self._answer(200, {"sent": True} if why is None else {"sent": False, "why": why})

    def _answer(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        request, _ = super().get_request()
        return request, ("lumiverb", 0)


if __name__ == "__main__":
    path = os.environ["LUMIVERB_PLUGIN_SOCKET"]
    if os.path.exists(path):
        os.unlink(path)
    with Server(path, Handler) as server:
        server.serve_forever()
