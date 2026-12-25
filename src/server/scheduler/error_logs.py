"""Each library's error log, kept for the API to hand out.

The scheduler's status says how many files failed, by cause, and names the
first few (scans.failed_now): it's written every few seconds and read by every
open Processing page, so it stays small. The whole list, which can be every
file of a library, is kept apart, one value per library in system_metadata,
and written only when a scan changed it. Settings → Processing downloads it
(GET /v1/libraries/{id}/scan-errors).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import TYPE_CHECKING

from sqlalchemy import text

if TYPE_CHECKING:
    from sqlmodel import Session

    from src.server.scheduler.scans import Failures, ScanState

# system_metadata's key for a library's, by its id. (Not "producer.": those tell the devices they changed.)
KEY = "scan_errors."

# Writes these libraries' logs for an account, and removes every one but those kept.
Write = Callable[[str, dict[str, list[dict]], list[str]], None]


class ErrorLogs:
    def __init__(self, write: Write | None = None) -> None:
        self._write = write or _to_database
        self._saved: dict[str, dict[str, Failures]] = {}

    def save(self, tenant_id: str, state: ScanState | None, library_ids: list[str]) -> None:
        """Keep the libraries' logs as their scans left them. The first time also removes any left behind by a
        library that's gone, or that has nothing in it any more."""
        found = dict(state.failed) if state is not None else {}
        now = {i: kept for i in library_ids if (kept := found.get(i)) and kept.log}
        before = self._saved.get(tenant_id)
        changed = {i: kept.log for i, kept in now.items() if before is None or i not in before or before[i].log != kept.log}
        if before is not None and not changed and before.keys() == now.keys():
            return
        self._write(tenant_id, changed, sorted(now))
        self._saved[tenant_id] = now


def _to_database(tenant_id: str, logs: dict[str, list[dict]], keep: list[str]) -> None:
    from src.server.database import get_tenant_session

    with get_tenant_session(tenant_id) as session:
        session.execute(text("DELETE FROM system_metadata WHERE starts_with(key, :all) AND key <> ALL(:keep)"),
                        {"all": KEY, "keep": [KEY + i for i in keep]})
        for library_id, files in logs.items():
            session.execute(text(
                "INSERT INTO system_metadata (key, value, updated_at) VALUES (:k, :v, now())"
                " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"),
                {"k": KEY + library_id, "v": json.dumps(files)})
        session.commit()


def error_log(session: Session, library_id: str) -> list[dict]:
    """The library's error log as the scheduler last kept it (Failures.log); empty when nothing failed."""
    from src.server.repository.system_metadata import SystemMetadataRepository

    return json.loads(SystemMetadataRepository(session).get_value(KEY + library_id) or "[]")
