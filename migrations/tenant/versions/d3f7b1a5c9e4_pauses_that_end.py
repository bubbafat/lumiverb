"""A pause can have an end: until someone resumes it, or for a while (Robert, Dec 21).

Revision ID: d3f7b1a5c9e4
Revises: b7d3f9a1c5e2
Create Date: 2026-12-21

"There is full, permanent, pause and timed pause. Kind of like Google Drive." A switch's pause, Pause all's row
and a library's Scans pause each get an end (paused_until, scans_paused_until; NULL: until someone resumes it),
and a mark (of_all, scans_paused_of_all) for what Pause all became when one switch or library was resumed during
it (repository/lineage.py _end_pause_all), so a later Pause all, or its end, is theirs too. Every pause there is
now has no end and is no part of Pause all's: as before.

Down: a pause with an end goes, as if it had ended, since one that stayed would last until someone resumed it,
and the parts of Pause all go back to being pauses of their own.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d3f7b1a5c9e4"
down_revision: str | Sequence[str] | None = "b7d3f9a1c5e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("producer_pauses", sa.Column("paused_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("producer_pauses", sa.Column("of_all", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("libraries", sa.Column("scans_paused_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("libraries", sa.Column("scans_paused_of_all", sa.Boolean(), nullable=False,
                                         server_default="false"))


def downgrade() -> None:
    op.execute("DELETE FROM producer_pauses WHERE paused_until IS NOT NULL")
    op.execute("UPDATE libraries SET scans_paused_at = NULL, scans_paused_by = NULL"
               " WHERE scans_paused_until IS NOT NULL")
    op.drop_column("libraries", "scans_paused_of_all")
    op.drop_column("libraries", "scans_paused_until")
    op.drop_column("producer_pauses", "of_all")
    op.drop_column("producer_pauses", "paused_until")
