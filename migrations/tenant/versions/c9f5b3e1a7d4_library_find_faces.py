"""Find faces is each library's.

Revision ID: c9f5b3e1a7d4
Revises: b8e4a2d0f6c3
Create Date: 2026-12-30

libraries.find_faces: whether faces are looked for in this library's photos and videos (the faces producers apply
to nothing in a library where it's off: src/producers/faces/levels.py). On for every library there is and every
new one, so nothing changes until someone turns one off. The account's levels (Settings, Processing) stay the
account's: they're for the libraries it's on in.

Going back down drops the column: faces are looked for in every library again, at the account's levels, and the
ones a library had removed are found again.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9f5b3e1a7d4"
down_revision: str | Sequence[str] | None = "b8e4a2d0f6c3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("libraries", sa.Column("find_faces", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    op.drop_column("libraries", "find_faces")
