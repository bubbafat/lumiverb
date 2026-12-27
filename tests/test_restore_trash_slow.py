"""A restore and the trash (backups.trash_days_again), on real PostgreSQL 18
with a real backup, the restore command and the purge upkeep runs.

A backup holds the trash as it was, with the times things went in. Put back
a week later, what was then a day short of its trash days is past them, and
upkeep's first run, minutes after Lumiverb starts, would delete it for good:
often the very thing the backup was restored for. So a restore gives what
was in the trash its full days again, counted from the restore."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

from src.server import backups, database
from src.server.config import get_settings
from src.server.lifecycle import cli
from src.shared.utils import utcnow
from tests.clips import make_clip
from tests.test_backups_slow import (  # noqa: F401
    PG_BIN,
    TEN,
    _install,
    _worker,
    pytestmark,  # slow, and skipped where PostgreSQL 18's own tools aren't
    server,  # the fixture
)


def _let_go() -> None:
    """The API's own connections closed, as when Lumiverb stops: a restore is refused while any is open."""
    for engine in database._engines.values():
        engine.dispose()
    database._engines.clear()


@pytest.fixture
def install(server, tmp_path, monkeypatch) -> Iterator[tuple[str, str]]:  # noqa: F811
    """A migrated install the commands and upkeep's purge both reach: its control plane's URL and its account's."""
    base, name = server
    w = _worker()
    control_url, tenant_url = _install(base, name(f"rt_control_{w}"), name(f"rt_ten_{w}"))
    monkeypatch.setenv("CONTROL_PLANE_DATABASE_URL", control_url)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PG_BIN", PG_BIN)
    monkeypatch.delenv("LUMIVERB_ENV_FILE", raising=False)
    get_settings.cache_clear()
    _let_go()
    yield control_url, tenant_url
    _let_go()
    get_settings.cache_clear()


def _restore(monkeypatch, backup: str) -> int:
    """`lumiverb-server restore <backup> --yes`, the accounts' databases kept where the backup's routing has them."""
    with monkeypatch.context() as m:
        m.delenv("TENANT_DATABASE_URL_TEMPLATE", raising=False)
        return cli.main(["restore", backup, "--yes"])


@contextmanager
def _db(url: str) -> Iterator[Session]:
    engine = create_engine(url)
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


def _upkeep_empties_the_trash(tenant_url: str) -> dict[str, int]:
    """What upkeep does for an account every 5 minutes, the first time 2 minutes after Lumiverb starts."""
    from src.server.api.routers.trash import purge_expired_trash

    with _db(tenant_url) as session:
        emptied = purge_expired_trash(session, TEN)
    _let_go()
    return emptied


def _upkeep_purges_plugins(control_url: str, data) -> list[str]:
    """Upkeep's other purge: plug-ins uninstalled to the trash whose days are up, deleted from every account."""
    from src.server import plugin_install

    with _db(control_url) as session:
        purged = plugin_install.purge_trash(data=data, session=session, now=utcnow())
    _let_go()
    return purged


def _purge_after(control_url: str, plugin_id: str):
    with _db(control_url) as session:
        return session.execute(text("SELECT purge_after FROM removed_plugins WHERE plugin_id = :p"),
                               {"p": plugin_id}).scalar()


def _there(tenant_url: str) -> dict[str, list[str]]:
    with _db(tenant_url) as session:
        return {"clips": sorted(session.execute(text("SELECT rel_path FROM assets")).scalars()),
                "libraries": sorted(session.execute(text("SELECT name FROM libraries")).scalars()),
                "projects": sorted(session.execute(text("SELECT name FROM projects")).scalars())}


def test_what_the_backup_had_in_the_trash_isn_t_deleted_after_a_restore(install, tmp_path, monkeypatch, capsys):
    from src.server.repository.assets import AssetRepository
    from src.server.repository.libraries import LibraryRepository
    from src.server.repository.projects import ProjectRepository

    control_url, tenant_url = install
    # The backup is a week old. 29 of the 30 trash days before it was made, a person trashed a clip, a library
    # and a project, and archived another clip; they had merged two people that day too, and an admin had
    # uninstalled a plug-in to the trash.
    then = utcnow() - timedelta(days=36)
    with _db(control_url) as s:
        s.execute(text("INSERT INTO removed_plugins (plugin_id, version, manifest, on_by_default, permissions, kept,"
                       " removed_by, removed_at, purge_after)"
                       " VALUES ('facts', '1', '{}', true, '{}', 'trash', 'an admin', :then, :after)"),
                  {"then": then, "after": then + timedelta(days=30)})
        s.commit()
    with _db(tenant_url) as s:
        footage = LibraryRepository(s).create("Footage", "/footage").library_id
        wedding = make_clip(s, footage, "wedding.mov", media_type="video")
        rehearsal = make_clip(s, footage, "rehearsal.mov", media_type="video")
        holidays = LibraryRepository(s).create("Holidays", "/holidays").library_id
        make_clip(s, holidays, "beach.mov", media_type="video")
        best_of = ProjectRepository(s).create("Best of").project_id
        assert AssetRepository(s).trash_many([wedding], reason="user")[0] == [wedding]
        assert AssetRepository(s).archive([rehearsal])[0] == [rehearsal]
        LibraryRepository(s).trash(holidays)
        assert ProjectRepository(s).trash(best_of)
        s.execute(text("UPDATE assets SET deleted_at = :then"), {"then": then})
        s.execute(text("UPDATE libraries SET trashed_at = :then WHERE library_id = :lib"), {"then": then, "lib": holidays})
        s.execute(text("UPDATE projects SET deleted_at = :then"), {"then": then})
        s.execute(text("INSERT INTO people_changes (change_id, action, faces, made_at)"
                       " VALUES ('pch_then', 'merge', 0, :then)"), {"then": then})
        s.commit()
        last_modified = dict(s.execute(text("SELECT rel_path, changed_at FROM assets")).all())
    everything = {"clips": ["beach.mov", "rehearsal.mov", "wedding.mov"], "libraries": ["Footage", "Holidays"],
                  "projects": ["Best of"]}
    assert _there(tenant_url) == everything
    made = backups.back_up(tmp_path, control_url, "now", pg_bin=PG_BIN)

    # The next day their days were up, and the trash emptied itself.
    assert _upkeep_empties_the_trash(tenant_url) == {"clips": 1, "libraries": 1, "projects": 1}
    assert _there(tenant_url) == {"clips": ["rehearsal.mov"], "libraries": ["Footage"], "projects": []}
    assert _upkeep_purges_plugins(control_url, tmp_path) == ["facts"]

    # Now they want the library back: the backup is restored, Lumiverb started, and upkeep runs.
    assert _restore(monkeypatch, made.name) == 0
    said = capsys.readouterr().out
    assert _there(tenant_url) == everything
    with _db(tenant_url) as s:
        # An undo leaves alone what a person said after its change was made, so that time is never moved.
        assert s.execute(text("SELECT made_at FROM people_changes WHERE change_id = 'pch_then'")).scalar_one() == then
    assert _upkeep_empties_the_trash(tenant_url) == {"clips": 0, "libraries": 0, "projects": 0}
    assert _there(tenant_url) == everything, "it's all still there to take out of the trash"
    assert _upkeep_purges_plugins(control_url, tmp_path) == []
    assert timedelta(days=29) < _purge_after(control_url, "facts") - utcnow() <= timedelta(days=30)
    assert "✓ What was in the trash has its full days again" in said and "✓ Restored the backup from" in said

    with _db(tenant_url) as s:
        went_in = dict(s.execute(text("SELECT rel_path, deleted_at FROM assets")).all())
        library_went_in = s.execute(text("SELECT trashed_at FROM libraries WHERE library_id = :lib"),
                                    {"lib": holidays}).scalar_one()
        project_went_in = s.execute(text("SELECT deleted_at FROM projects")).scalar_one()
        assert dict(s.execute(text("SELECT rel_path, changed_at FROM assets")).all()) == last_modified, (
            "no clip counts as changed: browsing by last modified is in the order it was")
    just_now = utcnow() - timedelta(minutes=10)
    assert went_in["wedding.mov"] > just_now and went_in["beach.mov"] > just_now, "their days count from the restore"
    assert library_went_in > just_now and project_went_in > just_now
    assert went_in["rehearsal.mov"] == then, "an archived clip isn't in the trash: its time stays"


def test_with_nothing_in_the_trash_a_restore_says_nothing_of_it(install, tmp_path, monkeypatch, capsys):
    from src.server.repository.libraries import LibraryRepository

    control_url, tenant_url = install
    with _db(tenant_url) as s:
        footage = LibraryRepository(s).create("Footage", "/footage").library_id
        make_clip(s, footage, "wedding.mov", media_type="video")
    made = backups.back_up(tmp_path, control_url, "now", pg_bin=PG_BIN)
    assert _restore(monkeypatch, made.name) == 0
    said = capsys.readouterr().out
    assert "✓ Restored the backup from" in said and "full days again" not in said


def test_stopped_partway_it_says_to_run_it_again_before_starting_lumiverb(install, tmp_path, monkeypatch, capsys):
    """From the first database put back until the trash has its days, the
    databases hold the backup's times: Lumiverb started then would delete
    what's past its days. A restore that stops there says so; one that
    changed nothing doesn't."""
    from sqlalchemy.engine import make_url

    from src.server.lifecycle.migrate import MigrationError
    from src.server.repository.assets import AssetRepository
    from src.server.repository.libraries import LibraryRepository

    control_url, tenant_url = install
    with _db(tenant_url) as s:
        footage = LibraryRepository(s).create("Footage", "/footage").library_id
        wedding = make_clip(s, footage, "wedding.mov", media_type="video")
        assert AssetRepository(s).trash_many([wedding], reason="user")[0] == [wedding]
        s.execute(text("UPDATE assets SET deleted_at = :then"), {"then": utcnow() - timedelta(days=36)})
        s.commit()
    made = backups.back_up(tmp_path, control_url, "now", pg_bin=PG_BIN)
    partway = "  The restore stopped partway. Run it again before starting Lumiverb.\n"

    def again() -> None:
        time.sleep(1.1)  # a backup's folder is named to the second, and each try makes one first

    # Refused while something is still connected: nothing was put back, and it doesn't say anything was.
    monkeypatch.setattr(backups, "CLOSING_GRACE_SEC", 0.5)
    engine = create_engine(tenant_url, connect_args={"application_name": "lumiverb-api"})
    try:
        with engine.connect():
            assert _restore(monkeypatch, made.name) == 1
    finally:
        engine.dispose()
    err = capsys.readouterr().err
    assert "Lumiverb is still running" in err and partway not in err

    # The account's database is put back, then the control plane's can't be.
    put_one_back = backups._restore_one

    def not_the_control_plane(url, *args):
        if make_url(url).database == make_url(control_url).database:
            raise backups.BackupError("Can't put back the control plane: No space left on device")
        put_one_back(url, *args)

    again()
    with monkeypatch.context() as m:
        m.setattr(backups, "_restore_one", not_the_control_plane)
        assert _restore(monkeypatch, made.name) == 1
    assert capsys.readouterr().err == "✗ Can't put back the control plane: No space left on device\n" + partway

    # Every database is put back, then the migration fails.
    def stops(*args, **kwargs):
        raise MigrationError("No space left on device")

    again()
    with monkeypatch.context() as m:
        m.setattr(cli, "migrate", stops)
        assert _restore(monkeypatch, made.name) == 1
    assert capsys.readouterr().err == "✗ No space left on device\n" + partway

    again()
    assert _restore(monkeypatch, made.name) == 0
    assert capsys.readouterr().err == ""
    assert _upkeep_empties_the_trash(tenant_url) == {"clips": 0, "libraries": 0, "projects": 0}
    assert _there(tenant_url)["clips"] == ["wedding.mov"]
