"""How this server's email is sent: by a plug-in the server admin chooses (Robert, 2026-12-31: "Email sending
should be a plugin").

Revision ID: d5b1f7a3c9e4
Revises: c9a4e7d2f5b8
Create Date: 2026-12-31

server_email: one row, once someone has chosen: the plug-in (sender; NULL: off), who it's from, who changed it
last and when, and how the last email went (last_error: why it wasn't sent; NULL: it was). The plug-in's own
settings (a mail server's password, a service's key) are in plugin_server_settings, as any plug-in's. No row is made
by this migration: an install whose env file has SMTP_* takes them when the API starts (src/server/mail.py).

Down: it goes; the SMTP_* lines, if they're still in the env file, are read again by the older version.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d5b1f7a3c9e4"
down_revision: str | Sequence[str] | None = "c9a4e7d2f5b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "server_email",
        sa.Column("one", sa.Boolean(), sa.CheckConstraint("one", name="server_email_one_row"), primary_key=True,
                  server_default=sa.text("true")),
        sa.Column("sender", sa.Text(), nullable=True),
        sa.Column("from_address", sa.Text(), nullable=False),
        sa.Column("from_name", sa.Text(), nullable=False),
        sa.Column("changed_by", sa.Text(), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("server_email")
