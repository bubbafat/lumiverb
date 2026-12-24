"""What was done to people, kept so it can be undone (Robert, Dec 24).

Revision ID: e8b4d2f6a9c3
Revises: d3f7b1a5c9e4
Create Date: 2026-12-24

A wrong merge, delete or "All ... are" couldn't be taken back: nothing said which faces were whose before. Each is
now recorded with what its faces had (src/server/repository/people_changes.py): a row for the change, one for each
face, and one for each "not this person" mark the change moves or drops. A face that goes takes its rows with it.
What was done before this can't be undone: nothing was kept of it.

Down: the records go, and with them the undoing of what they hold. The people and faces stay as they are.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e8b4d2f6a9c3"
down_revision: str | Sequence[str] | None = "d3f7b1a5c9e4"
branch_labels = None
depends_on = None


def _change() -> sa.Column:
    return sa.Column("change_id", sa.String(), sa.ForeignKey("people_changes.change_id", ondelete="CASCADE"),
                     primary_key=True)


def _face() -> sa.Column:
    return sa.Column("face_id", sa.String(), sa.ForeignKey("faces.face_id", ondelete="CASCADE"), primary_key=True)


def upgrade() -> None:
    op.create_table(
        "people_changes",
        sa.Column("change_id", sa.String(), primary_key=True),
        sa.Column("action", sa.String(), sa.CheckConstraint(
            "action IN ('merge', 'delete', 'assign', 'name', 'dismiss')", name="people_changes_action"), nullable=False),
        # Who went (merged or deleted): enough to make them again. No reference: they aren't there.
        sa.Column("person_id", sa.String(), nullable=True),
        sa.Column("person_name", sa.String(), nullable=True),
        sa.Column("person_dismissed", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("person_made_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("person_face_id", sa.String(), nullable=True),
        # Who the faces went to; they may be merged or deleted later themselves.
        sa.Column("into_id", sa.String(), nullable=True),
        sa.Column("into_name", sa.String(), nullable=True),
        sa.Column("faces", sa.Integer(), nullable=False),
        sa.Column("made_by", sa.String(), nullable=True),
        sa.Column("made_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "people_change_faces",
        _change(),
        _face(),
        # The face's name before, as face_person_matches had it; all empty: nobody's.
        sa.Column("match_id", sa.String(), nullable=True),
        sa.Column("person_id", sa.String(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("confirmed", sa.Boolean(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_people_change_faces_face_id", "people_change_faces", ["face_id"])
    op.create_table(
        "people_change_marks",
        _change(),
        _face(),
        sa.Column("person_id", sa.String(), primary_key=True),
        sa.Column("marked_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_people_change_marks_face_id", "people_change_marks", ["face_id"])


def downgrade() -> None:
    op.drop_table("people_change_marks")
    op.drop_table("people_change_faces")
    op.drop_table("people_changes")
