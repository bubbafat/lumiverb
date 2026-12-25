"""Files cut off: whether a clip's file is missing its end (assets.cut_off).

Revision ID: f6c2a8d4b1e7
Revises: e8b4d2f6a9c3
Create Date: 2026-12-25

True, false, or null: not looked at yet, or a kind of file that doesn't say. Read by the scan from here on, and
for the clips there already by the Incomplete files producer (src/producers/cut_off/).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6c2a8d4b1e7"
down_revision: str | Sequence[str] | None = "e8b4d2f6a9c3"
branch_labels = None
depends_on = None

# active_assets is SELECT * FROM assets, expanded when the view was made: rebuilt around the column change.
_VIEW_DDL = "CREATE VIEW active_assets AS SELECT * FROM assets WHERE deleted_at IS NULL"


def upgrade() -> None:
    op.execute(sa.text("DROP VIEW IF EXISTS active_assets"))
    op.add_column("assets", sa.Column("cut_off", sa.Boolean(), nullable=True))
    op.execute(sa.text(_VIEW_DDL))


def downgrade() -> None:
    op.execute(sa.text("DROP VIEW IF EXISTS active_assets"))
    op.drop_column("assets", "cut_off")
    op.execute(sa.text(_VIEW_DDL))
