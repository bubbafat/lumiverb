"""Who accepted a model's license for this server (Robert 2026-12-24).

Revision ID: b7e3f1a9d5c2
Revises: a1f5d9c3e7b2
Create Date: 2026-12-24

model_licenses_accepted: each time a server admin accepted the license of a model Lumiverb fetches but doesn't own
(src/shared/model_licenses.py: InsightFace's face model): the model, the version of the text they were shown, who and
when. Rows are added, never changed. Nothing is accepted by this migration: a server that found faces before finds
no new ones until its admin accepts; the faces and names it has are the accounts' and stay as they are.

Down: it goes, with who accepted what.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e3f1a9d5c2"
down_revision: str | Sequence[str] | None = "a1f5d9c3e7b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_licenses_accepted",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("accepted_by", sa.Text(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("model_licenses_accepted")
