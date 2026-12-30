"""A clip's width and height are the way up it's shown.

Revision ID: d1e7b4c9a2f6
Revises: c9f5b3e1a7d4
Create Date: 2026-12-30

Until now a photo taken upright and a video filmed upright were kept with the size they're stored at, lying down:
the grids cropped them to a landscape tile. New ones come in right (src/server/preview_image.py, size_as_shown);
this turns the ones there are, once.

- Photos: those whose orientation tag (5 to 8) lays them on a side. Not HEIC and TIFF, whose size was read once
  turned. A raw only when its size lies down: one developed here can have been read turned, and a camera's sensor
  lies down.
- Videos: those whose size disagrees with what was read of the video itself (video_facets, which allows for its
  rotation).

Going back down changes nothing: the code before reads the size either way.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "d1e7b4c9a2f6"
down_revision: str | Sequence[str] | None = "c9f5b3e1a7d4"
branch_labels = None
depends_on = None

# As they were when this was written (src/shared/file_extensions.py).
_READ_TURNED = r"\.(heic|heif|tif|tiff)$"
_RAW = r"\.(cr2|cr3|crw|nef|nrw|arw|sr2|srf|raf|orf|rw2|raw|rwl|dng)$"


def upgrade() -> None:
    op.execute(f"""
        UPDATE assets SET width = height, height = width
        WHERE media_type = 'image' AND orientation BETWEEN 5 AND 8 AND width <> height
          AND rel_path !~* '{_READ_TURNED}' AND (rel_path !~* '{_RAW}' OR width > height)
    """)
    op.execute("""
        UPDATE assets a SET width = a.height, height = a.width FROM video_facets f
        WHERE f.asset_id = a.asset_id AND a.width <> a.height AND f.width <> f.height
          AND (a.width > a.height) <> (f.width > f.height)
    """)


def downgrade() -> None:
    pass
