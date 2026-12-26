"""A connection that closes before the whole request was read is one line in
the log, not a crash with its traceback (src/server/api/errors.py
hung_up_handler): the iPhone app drops a request it no longer needs."""

from __future__ import annotations

import asyncio
import logging

import pytest

from src.server.api.main import app

pytestmark = pytest.mark.fast


def _hangs_up(method: str, path: str, *first: dict) -> list[dict]:
    """The request as uvicorn hands it over, its connection closed after `first`."""
    said = [*first, {"type": "http.disconnect"}]
    answered: list[dict] = []

    async def receive() -> dict:
        return said.pop(0) if len(said) > 1 else said[0]

    async def send(message: dict) -> None:
        answered.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(b"host", b"testserver"), (b"content-type", b"application/json")],
             "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}
    asyncio.run(app(scope, receive, send))
    return answered


@pytest.mark.parametrize("first", [(), ({"type": "http.request", "body": b'{"a":', "more_body": True},)],
                         ids=["nothing sent", "half a body"])
def test_a_dropped_request_is_one_line(first, caplog) -> None:
    with caplog.at_level(logging.INFO):
        _hangs_up("GET", "/health", *first)  # raises what the server would log as a crash
    said = [r for r in caplog.records if r.name == "src.server.api.errors"]
    assert [(r.levelname, r.getMessage(), r.exc_info) for r in said] == [
        ("INFO", "GET /health: the connection closed before the request was read", None)]


def test_a_playback_link_stays_out_of_the_log(caplog) -> None:
    with caplog.at_level(logging.INFO):
        _hangs_up("GET", "/v1/stream/a-secret-token")
    assert "GET /v1/stream/{token}: the connection closed before the request was read" in caplog.text
    assert "a-secret-token" not in caplog.text
