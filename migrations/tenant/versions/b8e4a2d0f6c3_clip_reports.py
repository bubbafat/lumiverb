"""Reports from a public page's visitors about a photo or a video, for the account's admins.

Revision ID: b8e4a2d0f6c3
Revises: a7d3f1c9e5b2
Create Date: 2026-12-26

clip_reports: a row for a clip on a page (a public library's or project's), with how many times each reason was
given and the first few notes, until an admin dismisses it or the clip is gone from that page
(src/server/repository/clip_reports.py). Nothing in it says who sent one. Going back down drops it: nothing else
reads it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8e4a2d0f6c3"
down_revision: str | Sequence[str] | None = "a7d3f1c9e5b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("""
        CREATE TABLE clip_reports (
            place text NOT NULL CHECK (place IN ('library', 'project')),
            place_id text NOT NULL,
            asset_id text NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
            reasons jsonb NOT NULL,
            notes jsonb NOT NULL,
            last_at timestamptz NOT NULL,
            PRIMARY KEY (place, place_id, asset_id)
        )
    """))
    op.execute(sa.text("CREATE INDEX clip_reports_asset ON clip_reports (asset_id)"))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE clip_reports"))
