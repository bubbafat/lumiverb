"""Apps and servers at different versions (ADR-026).

One whole number says what this server's API can do: API, one more each time
the API gains something an app could want. Apps are written for a number.
The two are compared when an app first connects: it asks GET /v1/server,
which needs no sign-in, for API and for OLDEST_API, the oldest app this
server still works with, and says its own with every request (HEADER). An
app older than OLDEST_API gets 426 app_too_old, here, before sign-in and
before any route.

A request that doesn't say a number is never refused: a browser, a script, a
playback link. So isn't one whose number can't be read. Nor is one for what
an app needs to find out, to sign out or to be told it's too old (ALWAYS).

A computer that scans (the reader protocol, check_ins.py) and a plug-in have
numbers of their own.
"""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from src.server.api.errors import envelope

# What this server's API can do. One more in the change that adds something an app could want, with a line in
# docs/cursor-api.md (Versions).
API = 3
# The oldest app it works with. Raised only to take something away, and never past an app replaced in the App Store
# less than 12 months ago (ADR-026 decision 2).
OLDEST_API = 1

HEADER = "Lumiverb-Api"
TOO_OLD = "app_too_old"

# Answered whatever the app's number.
ALWAYS = frozenset({"/v1/server", "/health", "/v1/auth/logout"})
ALWAYS_UNDER = ("/v1/stream/",)  # a playback link: a player sends no header of ours


class AppTooOld:
    """A request from an app older than this server works with: 426, before anything else reads it."""

    def __init__(self, app: ASGIApp, headers: dict[str, str]) -> None:
        self.app = app
        self.headers = headers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path, number = scope["path"], says(Headers(scope=scope).get(HEADER))
            if number is not None and number < OLDEST_API and path not in ALWAYS and not path.startswith(ALWAYS_UNDER):
                refused = envelope(426, TOO_OLD, "This app is too old for this server: update it.",
                                   {"api": API, "oldest_api": OLDEST_API}, headers=self.headers)
                await refused(scope, receive, send)
                return
        await self.app(scope, receive, send)


def says(value: str | None) -> int | None:
    """The number an app says it was written for, or None: it didn't say, or not as a number."""
    value = (value or "").strip()
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 9 else None
