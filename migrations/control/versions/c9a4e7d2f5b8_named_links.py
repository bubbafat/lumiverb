"""Names for what Lumiverb holds: /media/picture-of-me (Robert 2026-12-25).

Revision ID: c9a4e7d2f5b8
Revises: b7e3f1a9d5c2
Create Date: 2026-12-25

named_links: a name and what it opens, a clip, a project or a library, which its maker can change (src/server/api/
routers/links.py). A name is one thing's on the whole server, whatever the account. No link is made by this
migration.

Down: it goes, with every name; what they opened stays as it is.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9a4e7d2f5b8"
down_revision: str | Sequence[str] | None = "b7e3f1a9d5c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "named_links",
        sa.Column("name", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.tenant_id"), nullable=False, index=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("library_id", sa.Text(), nullable=True),
        sa.Column("made_by", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("named_links")
