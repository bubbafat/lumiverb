"""The email Lumiverb sends (src/server/mail.py), to a real mail server of the test's own on this machine: the
password and the message go only to one whose certificate is trusted and is for the name it was given, never in the
clear, and one that stops answering is given up on."""

from __future__ import annotations

import base64
import ipaddress
import logging
import socket
import ssl
import threading
import time
from datetime import UTC, datetime, timedelta
from email import message_from_string

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from src.server import mail
from src.server.config import Settings, get_settings

pytestmark = pytest.mark.fast

SECRET = "not-a-real-key"
TEXT = "Click the link:\n\nhttps://lumiverb.example.com/reset-password#token=abc"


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

    def __init__(self, tls: ssl.SSLContext | None, *, silent: bool = False):
        self.tls, self.silent = tls, silent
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
        encrypted, lines = False, conn.makefile("rb")
        conn.sendall(b"220 ready\r\n")
        while line := lines.readline().decode().rstrip("\r\n"):
            self.heard.append((encrypted, line))
            verb = line.split()[0].upper()
            if verb == "EHLO":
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


@pytest.fixture
def send(monkeypatch, caplog):
    """Sends through that server, and returns what the log was told."""
    def sending(server: MailServer, **settings: str) -> list[str]:
        for key, value in {"SMTP_HOST": "localhost", "SMTP_PORT": str(server.port), "SMTP_USER": "ada",
                           "SMTP_PASSWORD": SECRET, "SMTP_FROM": "noreply@example.com", **settings}.items():
            monkeypatch.setenv(key, value)
        get_settings.cache_clear()
        with caplog.at_level(logging.ERROR, logger=mail.__name__):
            mail.send("bo@example.com", "Reset your Lumiverb password", TEXT)
        return [record.getMessage() for record in caplog.records]

    yield sending
    get_settings.cache_clear()


def test_it_goes_to_a_mail_server_with_a_trusted_certificate(authority, send):
    server = MailServer(authority.server("localhost"))
    assert send(server) == []
    assert server.verbs() == ["EHLO", "STARTTLS", "EHLO", "AUTH", "MAIL", "RCPT", "DATA", "QUIT"]
    assert [line for encrypted, line in server.heard if not encrypted][1:] == ["STARTTLS"], "the rest is encrypted"
    (signed_in,) = [line for _, line in server.heard if line.startswith("AUTH")]
    assert base64.b64decode(signed_in.split()[-1]).split(b"\0")[1:] == [b"ada", SECRET.encode()]
    got = message_from_string(server.message)
    assert (got["To"], got["From"], got["Subject"]) == (
        "bo@example.com", "noreply@example.com", "Reset your Lumiverb password")
    assert got.get_payload().split() == TEXT.split()


@pytest.mark.parametrize(("signed_by_a_trusted_one", "name", "says"), [
    (False, "localhost", "unable to get local issuer certificate"),
    (True, "mail.example.net", "Hostname mismatch"),
])
def test_one_that_only_says_it_is_that_server_is_told_nothing(tmp_path, authority, send, signed_by_a_trusted_one,
                                                              name, says):
    signer = authority if signed_by_a_trusted_one else Authority(tmp_path, "nobody-knows")
    server = MailServer(signer.server(name))
    (said,) = send(server)
    assert server.verbs() == ["EHLO", "STARTTLS"], "no sign-in and no message"
    assert said.startswith(f"An email couldn't be sent through localhost:{server.port}: SSLCertVerificationError")
    assert says in said and SECRET not in said


def test_nothing_is_said_in_the_clear(authority, send):
    server = MailServer(None)  # offers a sign-in, and no encryption
    (said,) = send(server)
    assert "AUTH" not in server.verbs() and "DATA" not in server.verbs()
    assert "STARTTLS" in said and SECRET not in said


def test_one_that_stops_answering_is_given_up_on(authority, send):
    server = MailServer(None, silent=True)
    began = time.monotonic()
    (said,) = send(server, SMTP_TIMEOUT_SEC="0.2")
    assert time.monotonic() - began < 15, "the server itself waits 20"
    assert said.endswith("timed out")


def test_how_long_it_waits_can_be_changed_or_the_limit_taken_away(authority, send, monkeypatch):
    assert Settings.model_fields["smtp_timeout_sec"].default == 30.0
    for not_a_time in ("-1", "inf", "nan"):
        monkeypatch.setenv("SMTP_TIMEOUT_SEC", not_a_time)
        with pytest.raises(ValueError):
            Settings()
    server = MailServer(authority.server("localhost"))
    assert send(server, SMTP_TIMEOUT_SEC="0") == [] and server.message
