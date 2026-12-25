"""Whether this server's admin accepted a model's license (src/shared/model_licenses.py), in the control database:
one yes for the whole server, every account and AI machine, kept for good with who, which text and when. A model
without a license to accept may always be used."""

from __future__ import annotations

from datetime import datetime
from typing import NamedTuple

from sqlalchemy import text
from sqlmodel import Session

from src.plugins.contract import Acknowledgment
from src.server.repository.plugins import stands
from src.shared.model_licenses import MODEL_LICENSES


class Accepted(NamedTuple):
    version: str
    by: str  # a user's id
    at: datetime


class LicenseNotAcceptedError(RuntimeError):
    """A model asked for before this server's admin accepted its license."""


def accepted(ctrl: Session, model: str) -> Accepted | None:
    """The yes that stands for the model's license as it is now (the latest); None without one, or without a license."""
    ack = MODEL_LICENSES.get(model)
    if ack is None:
        return None
    rows = ctrl.execute(text("SELECT version, accepted_by, accepted_at FROM model_licenses_accepted"
                             " WHERE model = :m ORDER BY id DESC"), {"m": model}).all()
    return next((Accepted(*r) for r in rows if stands(ack, r.version)), None)


def to_accept(ctrl: Session, model: str) -> Acknowledgment | None:
    """The license to accept before the model may be used; None when it may be now."""
    return None if accepted(ctrl, model) else MODEL_LICENSES.get(model)


def accept(ctrl: Session, model: str, *, version: str, by: str, now: datetime) -> None:
    """Accepted, kept for good. Accepted already: nothing more is kept. Doesn't commit."""
    if accepted(ctrl, model) is None:
        ctrl.execute(text("INSERT INTO model_licenses_accepted (model, version, accepted_by, accepted_at)"
                          " VALUES (:m, :v, :by, :now)"), {"m": model, "v": version, "by": by, "now": now})


def require_accepted(model: str) -> None:
    """LicenseNotAcceptedError unless the model may be used on this server: asked where the API uses one itself."""
    from src.server.database import get_control_session

    with get_control_session() as ctrl:
        ack = to_accept(ctrl, model)
    if ack is not None:
        raise LicenseNotAcceptedError(f"{ack.title} hasn't been accepted on this server.")
