"""Phone backup: the phones, and every original each has sent or is sending (ADR-027).

Revision ID: e5a9c3f7b1d8
Revises: d1e7b4c9a2f6
Create Date: 2026-12-31

phones: an iPhone that backs up here, registered by a server admin. Its key is in the control database's api_keys, by
device_id, as a scanning computer's is.

phone_photos: what a phone's photo is called here: its folder and the name its files share, chosen once, at its first
file. No two photos share a name in a folder, whatever its case.

phone_files: one row for each original (a photo, the raw beside it, a video): how much of it has arrived, the SHA-256
of each whole 16 MiB block of that, and once it's kept, where. It stays when its phone is removed: it's how the same
photo sent by the next phone is known.

Going back down forgets what was sent. The files stay where they are, and a phone would send them again.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5a9c3f7b1d8"
down_revision: str | Sequence[str] | None = "d1e7b4c9a2f6"
branch_labels = None
depends_on = None


def _when(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "phones",
        sa.Column("phone_id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        _when("registered_at", nullable=False),
        sa.Column("registered_by", sa.Text(), nullable=True),
        sa.CheckConstraint("phone_id ~ '^pho_[0-9A-Z]{26}$'", name="phones_id"),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="phones_name"),
    )
    op.create_table(
        "phone_photos",
        sa.Column("phone_id", sa.Text(), primary_key=True),
        sa.Column("photo", sa.Text(), primary_key=True),
        sa.Column("library_id", sa.Text(), sa.ForeignKey("libraries.library_id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("folder", sa.Text(), nullable=False),
        sa.Column("stem", sa.Text(), nullable=False),
    )
    op.create_index("phone_photos_name", "phone_photos",
                    ["library_id", "folder", sa.text("lower(stem)")], unique=True)
    op.create_table(
        "phone_files",
        sa.Column("file_id", sa.Text(), primary_key=True),
        sa.Column("phone_id", sa.Text(), nullable=False),
        sa.Column("photo", sa.Text(), nullable=False),
        sa.Column("file", sa.Text(), nullable=False),
        sa.Column("library_id", sa.Text(), sa.ForeignKey("libraries.library_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("folder", sa.Text(), nullable=False),
        _when("taken_at"),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("said_sha", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False, server_default="arriving"),
        sa.Column("received", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("blocks", sa.LargeBinary(), nullable=False, server_default=sa.text("''::bytea")),
        sa.Column("sha", sa.Text(), nullable=True),
        sa.Column("rel_path", sa.Text(), nullable=True),
        sa.Column("writer", sa.Text(), nullable=True),
        sa.Column("times_wrong", sa.Integer(), nullable=False, server_default="0"),
        _when("started_at", nullable=False),
        _when("last_byte_at", nullable=False),
        _when("checking_at"),
        _when("kept_at"),
        _when("agreed_at"),
        sa.UniqueConstraint("phone_id", "photo", "file", name="phone_files_one"),
        sa.CheckConstraint("state IN ('arriving', 'matching', 'arrived', 'placing', 'kept')", name="phone_files_state"),
        sa.CheckConstraint("size > 0 AND received BETWEEN 0 AND size", name="phone_files_size"),
        sa.CheckConstraint("state <> 'kept' OR (rel_path IS NOT NULL AND sha IS NOT NULL AND kept_at IS NOT NULL)",
                           name="phone_files_kept"),
    )
    op.create_index("phone_files_same", "phone_files", ["library_id", "size", "sha"],
                    postgresql_where=sa.text("state = 'kept'"))
    op.create_index("phone_files_unfinished", "phone_files", ["last_byte_at"],
                    postgresql_where=sa.text("state <> 'kept'"))
    op.create_index("phone_files_kept_at", "phone_files", ["library_id", "kept_at"],
                    postgresql_where=sa.text("state = 'kept'"))


def downgrade() -> None:
    op.drop_table("phone_files")
    op.drop_table("phone_photos")
    op.drop_table("phones")
