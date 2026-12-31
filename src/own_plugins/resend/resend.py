"""Lumiverb's Resend plug-in: this server's email, handed to Resend (resend.com) over HTTPS, which works where a
hosting company blocks the mail ports (ADR-023). Python's standard library, and nothing of Lumiverb's: what it's
asked and answers is docs/writing-a-plugin.md's "Sending email".

  POST /v1/email  {"to", "subject", "text", "from": {"address", "name"}, "settings", "timeout_sec"}
                  -> {"sent": true}, or {"sent": false, "why"}

Resend's side: https://resend.com/docs/api-reference/emails/send-email. It keeps and logs nothing.
"""

from __future__ import annotations  # it runs on whatever python3 the machine has (a Mac's is 3.9)

import json
import os
import socket
import socketserver
import ssl
import urllib.error
import urllib.request
from email.utils import formataddr
from http.server import BaseHTTPRequestHandler

URL = "https://api.resend.com/emails"
AGENT = "Lumiverb (https://lumiverb.io)"  # Resend refuses a request that doesn't say what it's from


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """The key goes to Resend, never on to wherever an answer points."""

    def redirect_request(self, *_args, **_kwargs):
        return None


def send(sent: dict) -> str | None:
    """None once Resend has taken it, else why it wasn't sent."""
    limit, sender = sent.get("timeout_sec") or None, sent["from"]
    body = {"from": formataddr((sender.get("name") or "", sender["address"])), "to": [sent["to"]],
            "subject": sent["subject"], "text": sent["text"]}
    try:
        request = urllib.request.Request(URL, data=json.dumps(body).encode(), method="POST", headers={
            "Authorization": f"Bearer {sent['settings']['api_key'].strip()}", "Content-Type": "application/json",
            "User-Agent": AGENT})
        with urllib.request.build_opener(_NoRedirects).open(request, timeout=limit) as answer:
            answer.read()
    except urllib.error.HTTPError as exc:
        return refused(exc)
    except Exception as exc:  # noqa: BLE001 — whatever went wrong is what the server admin is told
        return why_not(getattr(exc, "reason", exc), limit)
    return None


def refused(exc: urllib.error.HTTPError) -> str:
    """Resend's own words, which say what to do (a domain to verify, a key that's no longer good)."""
    try:
        told = json.loads(exc.read(64 * 1024)).get("message")
    except (OSError, ValueError, AttributeError):
        told = None
    if exc.code == 401 and not told:
        return "Resend didn't accept the API key"
    return f"Resend answered: {told}" if isinstance(told, str) and told else f"Resend answered HTTP {exc.code}"


def why_not(exc: object, limit: float | None) -> str:
    if isinstance(exc, socket.timeout):
        return "Resend didn't answer" + (f" within {limit:g} seconds" if limit else "")
    if isinstance(exc, ssl.SSLCertVerificationError):
        return f"Resend's certificate isn't one this server trusts: {exc.verify_message}"
    if isinstance(exc, socket.gaierror):
        return "This server can't find Resend: is it on the internet?"
    if isinstance(exc, OSError):
        return f"This server can't reach Resend: {exc.strerror or exc}"
    # Never its words: a key that can't be sent is quoted in them.
    return f"The email couldn't be handed to Resend ({type(exc).__name__}): is the API key pasted whole?"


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
