"""AI work that fails the same way every time is skipped sooner.

Revision ID: a7d3f1c9e5b2
Revises: f6c2a8d4b1e7
Create Date: 2026-12-25

artifact_lineage.asked_with: what an AI model was asked with (version, settings, file) when it answered with nothing
usable; null for any other failure. failed_alike: how many times in a row it did so for the same reason. After three
the clip is skipped until what it's asked with changes, or someone asks (src/server/repository/lineage.py).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7d3f1c9e5b2"
down_revision: str | Sequence[str] | None = "f6c2a8d4b1e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("artifact_lineage", sa.Column("asked_with", sa.Text(), nullable=True))
    op.add_column("artifact_lineage", sa.Column("failed_alike", sa.SmallInteger(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("artifact_lineage", "failed_alike")
    op.drop_column("artifact_lineage", "asked_with")
