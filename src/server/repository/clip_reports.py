"""What a public page's visitors reported (src/server/api/routers/reports.py), in the account's database: a row for
a clip on a page, until it's dismissed or the clip is gone from there."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

# Clips waiting for an admin, at most: a script can't fill the list, or the disk.
MOST_OPEN = 100
# Notes kept for a clip, the first ones: later reports only count.
MOST_NOTES = 5


class ClipReportRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, place: str, place_id: str, asset_id: str, reason: str, note: str, now: datetime) -> None:
        """One more report of the clip there; nothing when MOST_OPEN others wait and it's a new one."""
        self._session.execute(text("""
            INSERT INTO clip_reports (place, place_id, asset_id, reasons, notes, last_at)
            SELECT :place, :place_id, :asset_id, jsonb_build_object(CAST(:reason AS text), 1),
                CAST(:notes AS jsonb), :now
            WHERE (SELECT count(*) FROM clip_reports) < :most_open OR EXISTS (
                SELECT 1 FROM clip_reports WHERE place = :place AND place_id = :place_id AND asset_id = :asset_id)
            ON CONFLICT (place, place_id, asset_id) DO UPDATE SET
                reasons = clip_reports.reasons || jsonb_build_object(
                    CAST(:reason AS text), COALESCE((clip_reports.reasons ->> :reason)::int, 0) + 1),
                notes = CASE WHEN jsonb_array_length(clip_reports.notes) < :most_notes
                    THEN clip_reports.notes || EXCLUDED.notes ELSE clip_reports.notes END,
                last_at = EXCLUDED.last_at
        """), {"place": place, "place_id": place_id, "asset_id": asset_id, "reason": reason, "now": now,
               "notes": json.dumps([note] if note else []), "most_open": MOST_OPEN, "most_notes": MOST_NOTES})
        self._session.commit()

    def listed(self) -> list[dict[str, Any]]:
        """Every one waiting, the latest reported first."""
        return [dict(r) for r in self._session.execute(text(
            "SELECT place, place_id, asset_id, reasons, notes, last_at FROM clip_reports"
            " ORDER BY last_at DESC, asset_id")).mappings()]

    def close(self, place: str, place_id: str, asset_id: str) -> None:
        """Gone, its notes with it."""
        self._session.execute(text(
            "DELETE FROM clip_reports WHERE place = :place AND place_id = :place_id AND asset_id = :asset_id"),
            {"place": place, "place_id": place_id, "asset_id": asset_id})
        self._session.commit()
