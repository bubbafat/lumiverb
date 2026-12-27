"""What a JSON body, or part of one, is read as."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class RequestModel(BaseModel):
    """A field it doesn't have is refused, never dropped (ADR-026 decision 6, src/server/api/understood.py)."""

    model_config = ConfigDict(extra="forbid")
