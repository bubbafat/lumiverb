"""Every request Lumiverb makes to an AI machine (Settings › AI), Lumiverb's AI
worker among them: to the address the machine is at, and nowhere else.

A machine's URL is checked when it's added, listed or tried
(vision_endpoint.allowed): loopback and the LAN are where Ollama runs, so
they're allowed; a link-local or cloud metadata address is never an AI
machine. Here the same rule holds at each request: the name is looked up
again before it, and the address each connection reached is checked before
anything is sent on it, so a name that resolves elsewhere later can't take
the work, or the machine's key, there. No redirect is followed: a machine
that answers with one is at fault (Redirected), as one that's unreachable
is, and where it pointed is the log's.

What a machine answers when it fails is the log's too (Admin › Logs, the
server admin's): what it says goes to every signed-in person (a machine's
status, why work waits, a clip's failure) only in Lumiverb's words
(`answered`).

An https machine may be added with its certificate's fingerprint (Lumiverb's
AI worker, which makes its own certificate: src/server/ai_worker/). Its
requests then take that certificate and no other, whoever signed it and
whatever names it has: each connection's is compared with it after the TLS
handshake and before anything is sent (NotItsCertificate when it isn't).
One without a fingerprint is checked as any https site is (a public
authority's: OpenAI's, Anthropic's).

A model writes for as long as its answer is, and a slow computer takes its
time: so a job's requests aren't stopped by the clock, only once the machine
has sent nothing for LUMIVERB_AI_SILENT_MIN (stopped_by_silence). They ask for
the answer as it's written (events), so each word says it's still at work.
"""

from __future__ import annotations

import functools
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ReadTimeoutError

logger = logging.getLogger(__name__)

# Link-local and cloud metadata addresses are never an AI machine. Loopback
# and private (LAN) addresses are allowed: ollama often runs there.
BLOCKED = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)

# How much of what a machine answered goes to the log, in a line.
LOGGED_UP_TO = 1000


def refused(address: str) -> bool:
    """Whether an address (an IP; an IPv6 one with or without its %zone) is one no AI machine is at."""
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in net for net in BLOCKED)


def name_refused(host: str, port: int) -> bool:
    """Whether host resolves to an address refused() refuses. OSError when it doesn't resolve."""
    return any(refused(str(sockaddr[0]))
               for *_, sockaddr in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP))


class AddressRefused(requests.ConnectionError):
    """Nothing was sent: the machine's name resolves to, or its connection reached, an address no AI machine is
    at. The machine's fault, as one that's unreachable."""


class Redirected(requests.RequestException):
    """The machine answered with a redirect, which Lumiverb doesn't follow: its fault. response: its answer."""


class NotItsCertificate(requests.ConnectionError):
    """Nothing was sent: the machine's certificate isn't the one it was added with (its fingerprint). The machine's
    fault, as one that's unreachable."""


class WentQuiet(requests.Timeout):
    """The machine was reached, then sent nothing for as long as it may be silent: its fault. Asked again it would
    most likely be as long about it, so its work goes elsewhere."""

    def __init__(self, url: str, silent_sec: float) -> None:
        minutes = silent_sec / 60
        super().__init__(f"{url} stopped answering: nothing came for {minutes:g} minute{'' if minutes == 1 else 's'}.")


class BrokeOff(requests.ConnectionError):
    """The machine's answer stopped before its end, so what came of it isn't the answer: its fault."""

    def __init__(self, url: str) -> None:
        super().__init__(f"{url} broke off before the end of its answer.")


class JustEnded(BrokeOff):
    """Its answer ended as a whole one does, but saying nothing of why, nor of anything wrong. Ollama's does so too
    when it stops a model that repeats itself (openai_caption._as_whole)."""


# A certificate's SHA-256 fingerprint as Lumiverb keeps and shows it: as `openssl x509 -fingerprint -sha256` and a
# browser show it, 32 pairs of hex, upper case, colon-separated.
FINGERPRINT = re.compile(r"(?:[0-9A-F]{2}:){31}[0-9A-F]{2}")


def fingerprint_typed(typed: str) -> str:
    """A fingerprint as it's kept (FINGERPRINT), from one typed any way: with or without colons or spaces, in
    either case. ValueError for anything else."""
    hexed = re.sub(r"[\s:]", "", typed).upper()
    if not re.fullmatch(r"[0-9A-F]{64}", hexed):
        raise ValueError("A certificate fingerprint is its SHA-256: 64 hex digits, in pairs separated by colons or not.")
    return ":".join(hexed[i:i + 2] for i in range(0, 64, 2))


def fingerprint_of(certificate: bytes) -> str:
    """A certificate's fingerprint (its DER bytes), as it's kept."""
    return fingerprint_typed(hashlib.sha256(certificate).hexdigest())


class _RefusedError(Exception):
    """A connection reached a refused address. Not an OSError, so urllib3 and requests pass it on as it is (closing
    the connection) for request() to say."""


class _NotPinnedError(Exception):
    """A connection's certificate isn't the pinned one: passed on as it is, as _RefusedError is."""


class _ThroughSocksError(Exception):
    """A pinned request would go through a SOCKS proxy, whose connections are its own kind: nothing would compare
    the certificate there, so nothing is sent."""


def _checked(sock: socket.socket) -> socket.socket:
    peer = str(sock.getpeername()[0])
    if refused(peer):
        sock.close()
        raise _RefusedError(peer)
    return sock


class _Connection(HTTPConnection):
    def _new_conn(self) -> socket.socket:
        return _checked(super()._new_conn())


class _TLSConnection(HTTPSConnection):
    """pinned: the certificate's fingerprint it must have ("" checks it as any https site's)."""

    def __init__(self, *args: Any, pinned: str = "", **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.pinned = pinned

    def _new_conn(self) -> socket.socket:  # before its TLS handshake
        return _checked(super()._new_conn())

    def connect(self) -> None:
        if not self.pinned:
            super().connect()
            return
        # The pinned certificate, whoever signed it and whatever names it has: no authority or name is asked of it,
        # by a context of its own (never one shared with other requests).
        self.ssl_context, self.cert_reqs, self.assert_hostname, self.assert_fingerprint = None, "CERT_NONE", False, None
        self.ca_certs = self.ca_cert_dir = self.ca_cert_data = None
        super().connect()
        der = self.sock.getpeercert(binary_form=True) if self.sock is not None else None
        if not der or not hmac.compare_digest(hashlib.sha256(der).digest(), bytes.fromhex(self.pinned.replace(":", ""))):
            got = fingerprint_of(der) if der else "none"
            self.close()  # before anything is sent on it
            raise _NotPinnedError(got)
        self.is_verified = True  # by its fingerprint


class _Pool(HTTPConnectionPool):
    ConnectionCls = _Connection


class _TLSPool(HTTPSConnectionPool):
    ConnectionCls = _TLSConnection


_POOLS = {"http": _Pool, "https": _TLSPool}


class _Adapter(HTTPAdapter):
    """requests' own, each connection's address checked as it's made (through a proxy, the proxy's: the machine's
    own name is checked by request() before), and an https one's certificate when it's pinned."""

    def __init__(self, pinned: str = "") -> None:
        self._pools = ({**_POOLS, "https": functools.partial(_TLSPool, pinned=pinned)} if pinned else _POOLS)
        self._pinned = pinned
        super().__init__()

    def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = self._pools

    def proxy_manager_for(self, proxy: str, **kwargs: Any) -> Any:
        socks = proxy.lower().startswith("socks")
        if socks and self._pinned:
            raise _ThroughSocksError(proxy)
        manager = super().proxy_manager_for(proxy, **kwargs)
        if not socks:  # a SOCKS proxy's connections are its own kind
            manager.pool_classes_by_scheme = self._pools
        return manager


def request(method: str, url: str, *, fingerprint: str = "", **kwargs: Any) -> requests.Response:
    """requests.request to an AI machine, never followed elsewhere. fingerprint: the certificate an https machine
    was added with, the only one taken from it. Raises AddressRefused and NotItsCertificate (nothing sent),
    Redirected, and whatever else requests raises."""
    parts = urlsplit(url)
    if fingerprint and parts.scheme != "https":
        raise ValueError(f"{url}: a certificate fingerprint is for an https:// address")
    try:
        name_is_refused = name_refused(parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80))
    except (OSError, UnicodeError, ValueError):
        name_is_refused = False  # one that doesn't resolve: requests says so
    if name_is_refused:
        logger.warning("AI machine %s: its name resolves to an address that isn't allowed; nothing was sent", url)
        raise AddressRefused(f"{url} is at an address that isn't allowed.")
    kwargs["allow_redirects"] = False
    with requests.Session() as session:
        adapter = _Adapter(fingerprint)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        try:
            resp = session.request(method, url, **kwargs)
        except _RefusedError as e:
            logger.warning("AI machine %s: connected to %s, which isn't allowed; nothing was sent", url, e)
            raise AddressRefused(f"{url} is at an address that isn't allowed.") from None
        except _NotPinnedError as e:
            logger.warning("AI machine %s: its certificate is %s, not %s, the one it was added with; nothing was sent",
                           url, e, fingerprint)
            raise NotItsCertificate(f"{url} has a certificate that isn't the one it was added with.") from None
        except _ThroughSocksError as e:
            logger.warning("AI machine %s: the SOCKS proxy %s would reach it, where its certificate can't be compared;"
                           " nothing was sent", url, e)
            raise requests.ConnectionError(f"{url} is reached through a SOCKS proxy, where its certificate can't be "
                                           "checked: nothing was sent.") from None
    if 300 <= resp.status_code < 400:
        logger.warning("AI machine %s answered HTTP %s, a redirect to %s, which Lumiverb doesn't follow",
                       url, resp.status_code, resp.headers.get("Location") or "nowhere")
        raise Redirected(f"{url} answered with a redirect, which Lumiverb doesn't follow.", response=resp)
    return resp


def get(url: str, **kwargs: Any) -> requests.Response:
    return request("GET", url, **kwargs)


def post(url: str, **kwargs: Any) -> requests.Response:
    return request("POST", url, **kwargs)


# How long a machine may take to take the connection.
CONNECT_TIMEOUT_SEC = 10.0


@contextmanager
def stopped_by_silence(url: str, silent_sec: float) -> Iterator[dict[str, Any]]:
    """What to ask with (post(url, **it)) so that a request, and reading its answer, ends only once the machine has
    sent nothing for silent_sec, however long it all takes: WentQuiet then, and BrokeOff when the answer stops short.
    A machine that never took the connection is requests' own ConnectTimeout or ConnectionError."""
    try:
        yield {"timeout": (CONNECT_TIMEOUT_SEC, silent_sec), "stream": True}
    except requests.ReadTimeout:
        raise WentQuiet(url, silent_sec) from None
    except requests.exceptions.ChunkedEncodingError as e:
        logger.warning("AI machine %s broke off: %s", url, e)
        raise BrokeOff(url) from None
    except requests.ConnectionError as e:
        # A silence once the answer has begun: requests says it this way.
        if e.args and isinstance(e.args[0], ReadTimeoutError):
            raise WentQuiet(url, silent_sec) from None
        raise


def in_events(resp: requests.Response) -> bool:
    """Whether an answer comes as it's written (server-sent events), not whole."""
    return str(resp.headers.get("Content-Type") or "").lower().startswith("text/event-stream")


def events(resp: requests.Response, url: str, *, silent_sec: float) -> Iterator[dict]:
    """What a machine says as it writes a chat answer (OpenAI's server-sent events: "data: {json}" lines, then
    "data: [DONE]"), inside stopped_by_silence. BrokeOff when it fails partway, when a line of it is cut or garbled,
    and when it ends saying neither why it finished nor, after some words, [DONE]: the start of an answer is never
    taken for all of it (JustEnded: the last of these)."""
    begun = finished = False
    last = time.monotonic()
    for line in resp.iter_lines():
        if not line.startswith(b"data:"):
            # A comment only keeps the connection open: it isn't an answer.
            if time.monotonic() - last > silent_sec:
                raise WentQuiet(url, silent_sec)
            continue
        last = time.monotonic()
        said = line[len(b"data:"):].strip()
        if said == b"[DONE]":
            finished = begun
            break
        try:
            event = json.loads(said)
        except ValueError:
            event = None
        if not isinstance(event, dict) or event.get("error"):
            logger.warning("AI machine %s failed partway through its answer: %s", url,
                           said[:LOGGED_UP_TO].decode(errors="replace"))
            raise BrokeOff(url)
        for choice in event.get("choices") or []:
            delta = choice.get("delta") or {}
            begun = begun or bool(delta.get("content") or delta.get("reasoning_content"))
            finished = finished or bool(choice.get("finish_reason"))
        yield event
    if not finished:
        raise JustEnded(url)


def answered(resp: requests.Response, *, model: str = "", api: str = "") -> str:
    """What an answer that isn't the work says, in Lumiverb's words: "refused the key", "has no <model> or no
    <api> API there", "answered 500". What the machine said with it is logged, never in these words."""
    status = resp.status_code
    said = " ".join(str(getattr(resp, "text", "") or "").split())
    logger.warning("AI machine %s answered HTTP %s: %s", getattr(resp, "url", "") or "?", status,
                   said[:LOGGED_UP_TO] or "(nothing)")
    if status in (401, 403):
        return "refused the key"
    if status == 404 and (model or api):
        return f"has no {model or 'such model'}" + (f" or no {api} API there" if api else "")
    return f"answered {status}"
