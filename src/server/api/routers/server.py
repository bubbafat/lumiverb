"""GET /v1/server: what an app asks a server before anything else (ADR-026)."""

from __future__ import annotations

from fastapi import APIRouter, Response
from pydantic import BaseModel

from src.server.api import versions

router = APIRouter(prefix="/v1/server", tags=["server"])


class ServerResponse(BaseModel):
    api: int
    oldest_api: int


@router.get("", response_model=ServerResponse)
def get_server(response: Response) -> ServerResponse:
    """What this server's API can do (`api`), and the oldest app it works
    with (`oldest_api`). No sign-in: an app compares them with its own before
    it sends a password. Never kept by a browser or a proxy, so an updated
    server says so at once. Which Lumiverb it is isn't said here: that's an
    admin's (GET /v1/system/health)."""
    response.headers["Cache-Control"] = "no-store"
    return ServerResponse(api=versions.API, oldest_api=versions.OLDEST_API)
