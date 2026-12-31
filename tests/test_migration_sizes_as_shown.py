"""Migration d1e7b4c9a2f6: a clip's width and height are the way up it's shown.

The photos and videos kept lying down though they're shown upright are turned
once; the ones that were right already stay. Runs Alembic against a throwaway
testcontainers database only.
"""

import pytest
from sqlalchemy import create_engine, text
from testcontainers.postgres import PostgresContainer

from tests.conftest import PG_IMAGE, _ensure_psycopg2
from tests.test_migration_lineage import _alembic

BEFORE, AFTER = "c9f5b3e1a7d4", "d1e7b4c9a2f6"
LYING, UPRIGHT = (3000, 2000), (2000, 3000)

# name: (media type, orientation, size kept before, the size of the video as read of it, size kept after)
CLIPS = {
    "upright.jpg": ("image", 6, LYING, None, UPRIGHT),
    "Other Way.JPG": ("image", 8, LYING, None, UPRIGHT),
    "scan_on_its_side.jpg": ("image", 6, UPRIGHT, None, LYING),
    "upright.webp": ("image", 5, LYING, None, UPRIGHT),
    "lying.jpg": ("image", 1, LYING, None, LYING),
    "upside_down.jpg": ("image", 3, LYING, None, LYING),
    "no_tag.jpg": ("image", None, LYING, None, LYING),
    "square.jpg": ("image", 6, (2000, 2000), None, (2000, 2000)),
    "no_size.jpg": ("image", 6, (None, None), None, (None, None)),
    "phone.heic": ("image", 6, UPRIGHT, None, UPRIGHT),  # read once turned: right already
    "phone_on_its_side.HEIC": ("image", 6, LYING, None, LYING),
    "scan.tif": ("image", 6, UPRIGHT, None, UPRIGHT),
    "upright.rw2": ("image", 8, LYING, None, UPRIGHT),
    "developed_here.CR3": ("image", 8, UPRIGHT, None, UPRIGHT),
    "a.jpg.dng": ("image", 6, LYING, None, UPRIGHT),
    "upright.mov": ("video", None, LYING, UPRIGHT, UPRIGHT),
    "lying.mov": ("video", None, LYING, LYING, LYING),
    "right_already.mp4": ("video", None, UPRIGHT, UPRIGHT, UPRIGHT),
    "not_read_yet.mov": ("video", None, LYING, None, LYING),
}


@pytest.mark.migration
def test_what_was_kept_lying_down_is_turned_once() -> None:
    with PostgresContainer(PG_IMAGE) as pg:
        url = _ensure_psycopg2(pg.get_connection_url())
        engine = create_engine(url)
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        _alembic(url, "upgrade", BEFORE)
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO libraries (library_id, name, root_path, status, created_at, updated_at)"
                              " VALUES ('lib', 'lib', '/x', 'active', now(), now())"))
            for name, (media, way, (w, h), read, _) in CLIPS.items():
                conn.execute(text(
                    "INSERT INTO assets (asset_id, library_id, rel_path, file_size, media_type, status, availability,"
                    " created_at, updated_at, orientation, width, height)"
                    " VALUES (:id, 'lib', :id, 1, :media, 'proxy_ready', 'online', now(), now(), :way, :w, :h)"),
                    {"id": name, "media": media, "way": way, "w": w, "h": h})
                if read:
                    conn.execute(text("INSERT INTO video_facets (asset_id, width, height, rotation, probed_at)"
                                      " VALUES (:id, :w, :h, 0, now())"), {"id": name, "w": read[0], "h": read[1]})

        def sizes() -> dict:
            with engine.connect() as conn:
                return {r[0]: (r[1], r[2]) for r in conn.execute(text("SELECT asset_id, width, height FROM assets"))}

        turned = {name: after for name, (*_, after) in CLIPS.items()}
        _alembic(url, "upgrade", AFTER)
        assert sizes() == turned
        _alembic(url, "downgrade", BEFORE)
        assert sizes() == turned, "going back changes nothing"
        engine.dispose()
