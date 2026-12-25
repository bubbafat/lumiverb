"""A server whose admin accepted the face model's license (src/shared/model_licenses.py), for tests about something
else: every new server's faces wait until one does (tests/test_model_licenses.py)."""

from __future__ import annotations

from src.server.database import get_control_session
from src.server.repository.model_licenses import accept
from src.shared.model_licenses import MODEL_LICENSES
from src.shared.utils import utcnow


def faces_accepted(by: str = "usr_test") -> None:
    with get_control_session() as ctrl:
        accept(ctrl, "buffalo_l", version=MODEL_LICENSES["buffalo_l"].version, by=by, now=utcnow())
        ctrl.commit()
