"""Lumiverb's own plug-ins that send email (src/own_plugins/smtp, resend), against servers of the test's own on this
machine: a mail server gets the password and the message only when its certificate is trusted and for its name, and
never in the clear unless that was chosen; Resend gets the key and the message as its API takes them. Whatever goes
wrong is said in words the server admin can use, without the password or the key, and one that stops answering is
given up on. Each is also started as its own program and asked over its socket, as the plug-in runner has it."""

from __future__ import annotations

import base64
import importlib.util
import ipaddress
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from email import message_from_string, policy
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from src.server.plugin_client import ask
from src.server.plugin_runner import HANDED_ON

pytestmark = pytest.mark.fast

OWN = Path(__file__).resolve().parents[1] / "src" / "own_plugins"
SECRET = "not-a-real-key"
TEXT = ("Click the link:\n\nhttps://lumiverb.example.com/reset-password#token=" + "abc_-" * 9
        + "\n\nIt’s good for an hour.")


def _program(name: str):
    spec = importlib.util.spec_from_file_location(f"own_{name}", OWN / name / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smtp, resend = _program("smtp"), _program("resend")


def asked(settings: dict, **change) -> dict:
    """What Lumiverb asks (src/server/mail.py)."""
    return {"to": "bo@example.com", "subject": "Reset your Lumiverb password", "text": TEXT,
            "from": {"address": "noreply@example.com", "name": "Lumiverb"}, "settings": settings, "timeout_sec": 10.0,
            **change}


class Authority:
    """One that signs mail servers' certificates, as a real one would."""

    def __init__(self, folder, name: str):
        self.folder, self.name = folder, x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.file = folder / f"{name}.pem"
        self.file.write_bytes(self._signed(self.name, self.key, ca=True).public_bytes(serialization.Encoding.PEM))

    def _signed(self, subject: x509.Name, key, *, ca: bool, names=()) -> x509.Certificate:
        now = datetime.now(UTC)
        made = (x509.CertificateBuilder().subject_name(subject).issuer_name(self.name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
                .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self.key.public_key()),
                               critical=False)
                .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=ca, crl_sign=ca,
                                             content_commitment=False, key_encipherment=False, data_encipherment=False,
                                             key_agreement=False, encipher_only=False, decipher_only=False),
                               critical=True))
        if not ca:
            made = (made.add_extension(x509.SubjectAlternativeName(names), critical=False)
                    .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False))
        return made.sign(self.key, hashes.SHA256())

    def server(self, name: str) -> ssl.SSLContext:
        """What a mail server by this name serves."""
        key = ec.generate_private_key(ec.SECP256R1())
        try:
            alt = x509.IPAddress(ipaddress.ip_address(name))
        except ValueError:
            alt = x509.DNSName(name)
        cert = self._signed(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]), key, ca=False, names=[alt])
        file = self.folder / f"{name}-server.pem"
        file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption())
                         + cert.public_bytes(serialization.Encoding.PEM))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(file)
        return context


class MailServer:
    """Takes one connection and keeps what it was told, and whether that came encrypted."""

    def __init__(self, tls: ssl.SSLContext | None, *, silent: bool = False, at_once: bool = False,
                 refuses: dict[str, str] | None = None):
        self.tls, self.silent, self.at_once, self.refuses = tls, silent, at_once, refuses or {}
        self.heard: list[tuple[bool, str]] = []
        self.message = ""
        self.listening = socket.create_server(("127.0.0.1", 0))
        self.port = self.listening.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self.listening.accept()
            conn.settimeout(20)
            with conn:
                if self.silent:
                    conn.recv(1)  # says nothing until the other side leaves
                else:
                    self._talk(conn)
        except OSError:
            pass  # the other side left, as it does on a certificate it won't take

    def _talk(self, conn: socket.socket) -> None:
        encrypted = self.at_once
        if self.at_once:
            conn = self.tls.wrap_socket(conn, server_side=True)
        lines = conn.makefile("rb")
        conn.sendall(b"220 ready\r\n")
        while line := lines.readline().decode().rstrip("\r\n"):
            self.heard.append((encrypted, line))
            verb = line.split()[0].upper()
            if verb in self.refuses:
                conn.sendall(f"{self.refuses[verb]}\r\n".encode())
            elif verb == "EHLO":
                offers = "250 AUTH PLAIN" if encrypted else "250 STARTTLS" if self.tls else "250 AUTH PLAIN"
                conn.sendall(f"250-here\r\n{offers}\r\n".encode())
            elif verb == "STARTTLS":
                conn.sendall(b"220 go on\r\n")
                conn = self.tls.wrap_socket(conn, server_side=True)
                encrypted, lines = True, conn.makefile("rb")
            elif verb == "AUTH":
                conn.sendall(b"235 welcome\r\n")
            elif verb == "DATA":
                conn.sendall(b"354 go on\r\n")
                while (said := lines.readline().decode()) != ".\r\n":
                    self.message += said
                conn.sendall(b"250 taken\r\n")
            elif verb == "QUIT":
                conn.sendall(b"221 bye\r\n")
                return
            else:
                conn.sendall(b"250 fine\r\n")

    def verbs(self) -> list[str]:
        self.thread.join(timeout=20)
        return [line.split()[0].upper() for _, line in self.heard]


@pytest.fixture
def authority(tmp_path, monkeypatch):
    """The one this machine trusts."""
    made = Authority(tmp_path, "trusted")
    monkeypatch.setenv("SSL_CERT_FILE", str(made.file))
    return made


def by_smtp(server: MailServer, **change) -> dict:
    return {"host": "localhost", "port": server.port, "security": "starttls", "user": "ada", "password": SECRET, **change}


def _got(server: MailServer):
    return message_from_string(server.message, policy=policy.default)


# --- SMTP -----------------------------------------------------------------------


def test_starttls_encrypts_before_the_password_and_the_message(authority):
    server = MailServer(authority.server("localhost"))
    assert smtp.send(asked(by_smtp(server))) is None
    assert server.verbs() == ["EHLO", "STARTTLS", "EHLO", "AUTH", "MAIL", "RCPT", "DATA", "QUIT"]
    assert [line for encrypted, line in server.heard if not encrypted][1:] == ["STARTTLS"], "the rest is encrypted"
    (signed_in,) = [line for _, line in server.heard if line.startswith("AUTH")]
    assert base64.b64decode(signed_in.split()[-1]).split(b"\0")[1:] == [b"ada", SECRET.encode()]
    got = _got(server)
    assert (got["To"], got["From"], got["Subject"]) == (
        "bo@example.com", "Lumiverb <noreply@example.com>", "Reset your Lumiverb password")
    assert got["Date"] and got["Message-ID"].endswith("@example.com>"), "without them it's taken for spam"
    assert got.get_content().split() == TEXT.split(), "the link whole, on one line"


def test_tls_from_the_start(authority):
    server = MailServer(authority.server("localhost"), at_once=True)
    assert smtp.send(asked(by_smtp(server, security="tls"))) is None
    assert server.verbs() == ["EHLO", "AUTH", "MAIL", "RCPT", "DATA", "QUIT"]
    assert _got(server).get_content().split() == TEXT.split()


def test_a_mail_server_of_ones_own_without_encryption_or_a_sign_in():
    server = MailServer(None)
    assert smtp.send(asked(by_smtp(server, security="none", user="", password=""))) is None
    assert server.verbs() == ["EHLO", "MAIL", "RCPT", "DATA", "QUIT"]


@pytest.mark.parametrize("security", ["starttls", "tls"])
@pytest.mark.parametrize(("signed_by_a_trusted_one", "name", "says"), [
    (False, "localhost", "unable to get local issuer certificate"),
    (True, "mail.example.net", "Hostname mismatch"),
])
def test_one_that_only_says_it_is_that_server_is_told_nothing(tmp_path, authority, signed_by_a_trusted_one, name,
                                                              says, security):
    signer = authority if signed_by_a_trusted_one else Authority(tmp_path, "nobody-knows")
    server = MailServer(signer.server(name), at_once=security == "tls")
    why = smtp.send(asked(by_smtp(server, security=security)))
    assert server.verbs() == (["EHLO", "STARTTLS"] if security == "starttls" else []), "no sign-in and no message"
    assert why.startswith("localhost's certificate isn't one this server trusts: ") and says in why


def test_nothing_is_said_in_the_clear(authority):
    server = MailServer(None)  # offers a sign-in, and no encryption
    why = smtp.send(asked(by_smtp(server)))
    assert "AUTH" not in server.verbs() and "DATA" not in server.verbs()
    assert why == f"localhost, port {server.port}, doesn't offer STARTTLS, so nothing was sent to it unencrypted"


@pytest.mark.parametrize(("refuses", "says"), [
    ({"AUTH": "535 5.7.8 Bad credentials"}, "localhost didn't accept the user name and password: 535 5.7.8 Bad credentials"),
    ({"MAIL": "553 not your domain"}, "localhost doesn't take email from this address: 553 not your domain"),
    ({"RCPT": "550 no such person"}, "localhost refused who it was to: 550 no such person"),
])
def test_what_a_mail_server_refuses_is_said_in_its_words(authority, refuses, says):
    server = MailServer(authority.server("localhost"), refuses=refuses)
    why = smtp.send(asked(by_smtp(server)))
    assert why == says and SECRET not in why


def test_a_goodbye_that_goes_wrong_changes_nothing(authority):
    server = MailServer(authority.server("localhost"), refuses={"QUIT": "421 too late"})
    assert smtp.send(asked(by_smtp(server))) is None and server.message


def test_one_that_stops_answering_is_given_up_on():
    server = MailServer(None, silent=True)
    began = time.monotonic()
    why = smtp.send(asked(by_smtp(server), timeout_sec=0.2))
    assert time.monotonic() - began < 15, "the server itself waits 20"
    assert "said nothing for 0.2 seconds" in why and "choose TLS" in why


def test_without_a_limit_it_waits(authority):
    server = MailServer(authority.server("localhost"))
    assert smtp.send(asked(by_smtp(server), timeout_sec=0)) is None and server.message


def test_the_system_giving_up_is_said_without_a_limit_too():
    assert smtp.why_not(TimeoutError(), "localhost", 587, "tls", None).startswith("localhost, port 587, didn't answer. ")
    assert resend.why_not(TimeoutError(), None) == "Resend didn't answer"


def test_a_mail_server_by_its_ipv6_address_in_brackets():
    why = smtp.send(asked({"host": "[::1]", "port": 1, "security": "none", "user": "", "password": ""}))
    assert why == "::1 isn't taking email on port 1"


def test_a_mail_server_that_isnt_there():
    with socket.create_server(("127.0.0.1", 0)) as was:
        port = was.getsockname()[1]
    why = smtp.send(asked({"host": "localhost", "port": port, "security": "starttls", "user": "", "password": ""}))
    assert why == f"localhost isn't taking email on port {port}"


@pytest.mark.parametrize("to", ["bo@example.com\nBcc: everyone@example.com", "nobody", ""])
def test_an_address_that_isnt_one_goes_nowhere(to):
    server = MailServer(None)
    why = smtp.send(asked(by_smtp(server, security="none"), to=to))
    assert why.startswith("An address isn't one") and server.heard == []


# --- Resend ---------------------------------------------------------------------


class Resend:
    """Its API's one address, over HTTPS, answering as told."""

    def __init__(self, tls: ssl.SSLContext, status: int = 200, body: dict | bytes | None = None, headers=()):
        self.got: list[tuple[str, dict, dict]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:  # noqa: N802
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                outer.got.append((self.path, dict(self.headers), json.loads(raw)))
                answer = body if isinstance(body, bytes) else json.dumps(body or {"id": "49a3999c"}).encode()
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            do_GET = do_POST  # noqa: N815

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.socket = tls.wrap_socket(self.server.socket, server_side=True)
        self.url = f"https://localhost:{self.server.server_port}/emails"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def at_resend(authority, monkeypatch):
    made = []

    def answering(*args, **kw) -> Resend:
        made.append(Resend(authority.server("localhost"), *args, **kw))
        monkeypatch.setattr(resend, "URL", made[-1].url)
        return made[-1]

    yield answering
    for one in made:
        one.server.shutdown()
        one.server.server_close()


def test_resend_gets_the_key_and_the_message_as_its_api_takes_them(at_resend):
    there = at_resend()
    assert resend.send(asked({"api_key": f" {SECRET}\n"})) is None, "a key pasted with a space around it is the key"
    ((path, headers, body),) = there.got
    assert path == "/emails" and headers["Authorization"] == f"Bearer {SECRET}"
    assert headers["Content-Type"] == "application/json" and headers["User-Agent"].startswith("Lumiverb"), "403 without"
    assert body == {"from": "Lumiverb <noreply@example.com>", "to": ["bo@example.com"],
                    "subject": "Reset your Lumiverb password", "text": TEXT}


@pytest.mark.parametrize(("status", "body", "says"), [
    (403, {"name": "validation_error", "message": "The example.com domain is not verified."},
     "Resend answered: The example.com domain is not verified."),
    (401, b"", "Resend didn't accept the API key"),
    (502, b"<html>Bad gateway</html>", "Resend answered HTTP 502"),
    (500, ["not", "an", "object"], "Resend answered HTTP 500"),
])
def test_what_resend_refuses_is_said_in_its_words(at_resend, status, body, says):
    at_resend(status, body)
    assert resend.send(asked({"api_key": SECRET})) == says


def test_the_key_never_follows_an_answer_elsewhere(at_resend):
    elsewhere = at_resend()
    at_resend(302, headers=[("Location", elsewhere.url)])
    assert resend.send(asked({"api_key": SECRET})) == "Resend answered HTTP 302" and elsewhere.got == []


def test_a_key_that_cant_be_sent_is_never_quoted(at_resend):
    there = at_resend()
    why = resend.send(asked({"api_key": f"{SECRET}\r\nX: y"}))
    assert "is the API key pasted whole?" in why and SECRET not in why and there.got == []


def test_resend_out_of_reach(monkeypatch):
    with socket.create_server(("127.0.0.1", 0)) as was:
        monkeypatch.setattr(resend, "URL", f"https://127.0.0.1:{was.getsockname()[1]}/emails")
    assert resend.send(asked({"api_key": SECRET})).startswith("This server can't reach Resend: ")


# --- As the plug-in runner has them ----------------------------------------------


@pytest.mark.parametrize("name", ["smtp", "resend"])
def test_each_is_a_program_that_answers_on_its_socket(name, authority):
    folder = Path(tempfile.mkdtemp(prefix="lvm", dir="/tmp"))
    sock = folder / "s.sock"
    run = json.loads((OWN / name / "lumiverb-plugin.json").read_text())["run"]
    assert "SSL_CERT_FILE" in HANDED_ON
    process = subprocess.Popen([sys.executable, *run[1:]], cwd=OWN / name, env={
        "PATH": os.environ["PATH"], "LUMIVERB_PLUGIN_SOCKET": str(sock), "SSL_CERT_FILE": str(authority.file)})
    try:
        until = time.monotonic() + 30
        while not sock.exists() and time.monotonic() < until:
            time.sleep(0.02)
        assert ask(sock, "GET", "/v1/health") == {"state": "ready"}
        if name == "smtp":
            server = MailServer(authority.server("localhost"))
            assert ask(sock, "POST", "/v1/email", body=asked(by_smtp(server)), timeout=20) == {"sent": True}
            assert _got(server).get_content().split() == TEXT.split()
        else:
            answer = ask(sock, "POST", "/v1/email", body=asked({"api_key": "no\nkey"}), timeout=20)
            assert answer["sent"] is False and "is the API key pasted whole?" in answer["why"]
    finally:
        process.kill()
        process.wait()
        shutil.rmtree(folder)
