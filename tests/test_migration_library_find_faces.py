"""Migration c9f5b3e1a7d4: Find faces is each library's.

Every library there is gets it on, and so does one made after, so nothing
changes until someone turns one off. Down drops the column. Runs Alembic
against a throwaway testcontainers database only.
"""

import pytest
from sqlalchemy import create_engine, text
from testcontainers.postgres import PostgresContainer

from tests.conftest import PG_IMAGE, _ensure_psycopg2
from tests.test_migration_lineage import _alembic

BEFORE, AFTER = "b8e4a2d0f6c3", "c9f5b3e1a7d4"
ADD = ("INSERT INTO libraries (library_id, name, root_path, status, created_at, updated_at)"
       " VALUES (:l, :l, '/x', 'active', now(), now())")


def _libraries(url: str, add: str | None = None) -> dict | None:
    """Each library's find_faces (None: no such column), after adding one."""
    engine = create_engine(url)
    with engine.begin() as conn:
        if add is not None:
            conn.execute(text(ADD), {"l": add})
        there = conn.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name = 'libraries'"
                                  " AND column_name = 'find_faces'")).first()
        out = dict(conn.execute(text("SELECT library_id, find_faces FROM libraries")).all()) if there else None
    engine.dispose()
    return out


@pytest.mark.migration
def test_every_library_finds_faces_until_one_is_turned_off() -> None:
    with PostgresContainer(PG_IMAGE) as pg:
        url = _ensure_psycopg2(pg.get_connection_url())
        engine = create_engine(url)
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        engine.dispose()
        _alembic(url, "upgrade", BEFORE)
        assert _libraries(url, add="lib_before") is None

        _alembic(url, "upgrade", AFTER)
        assert _libraries(url, add="lib_after") == {"lib_before": True, "lib_after": True}

        _alembic(url, "downgrade", BEFORE)
        assert _libraries(url) is None
