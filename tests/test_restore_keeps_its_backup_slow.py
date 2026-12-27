"""A restore never removes the backup it's putting back, on real PostgreSQL
18 with the restore command.

A restore backs up what's here first. Were that backup to prune as every
other does, it could take the very one being restored: last night's prune
kept a nightly backup then a few minutes short of 7 days old, and by noon
it's past them. So a restore's own backup removes nothing, and the next
backup prunes as usual."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine

from src.server import backups
from src.server.backups import Backup
from src.server.lifecycle import cli
from tests.test_backups_slow import (  # noqa: F401
    PG_BIN,
    _install,
    _run,
    _value,
    _worker,
    pytestmark,  # slow, and skipped where PostgreSQL 18's own tools aren't
    server,  # the fixture
)


class _Clock:
    """The time backups are made and pruned at, set by the test: what's kept
    goes by a backup's age, and by the day of the week it was made on."""

    def __init__(self, monkeypatch) -> None:
        self.at = datetime.now().astimezone()
        make, prune = backups.make, backups.prune
        monkeypatch.setattr(backups, "make", lambda *a, **k: make(*a, **{"now": lambda: self.at, **k}))
        monkeypatch.setattr(backups, "prune", lambda where, now=None: prune(where, now or self.at))


def _local(*args: int) -> datetime:
    """A wall-clock time here, aware."""
    return datetime(*args).astimezone()


NOON = _local(2026, 1, 21, 12, 0)  # a Wednesday


@pytest.fixture
def week_old(server, tmp_path, monkeypatch) -> tuple[_Clock, str, str, Backup]:  # noqa: F811
    """An install at Wednesday noon after nine nights of backups, each made
    and pruned as upkeep does it: a little after three, when its five-minute
    round gets there. The clock, the control plane's URL, the account's, and
    the backup of a week ago (made at 03:04; last night's at 03:01 found it
    three minutes short of 7 days old, and kept it)."""
    base, name = server
    w = _worker()
    control_url, tenant_url = _install(base, name(f"rk_control_{w}"), name(f"rk_ten_{w}"))
    monkeypatch.setenv("CONTROL_PLANE_DATABASE_URL", control_url)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PG_BIN", PG_BIN)
    monkeypatch.delenv("TENANT_DATABASE_URL_TEMPLATE", raising=False)
    monkeypatch.delenv("LUMIVERB_ENV_FILE", raising=False)
    clock = _Clock(monkeypatch)
    _run(tenant_url, "INSERT INTO system_metadata (key, value, updated_at) VALUES ('note', 'before', now())")
    wanted = None
    for nights_ago in range(8, -1, -1):
        clock.at = NOON.replace(hour=3, minute=4 if nights_ago == 7 else 1) - timedelta(days=nights_ago)
        if nights_ago == 7:
            _run(tenant_url, "UPDATE system_metadata SET value = 'a week ago' WHERE key = 'note'")
        made = backups.back_up(tmp_path, control_url, "nightly", pg_bin=PG_BIN)
        if nights_ago == 7:
            wanted = made
            _run(tenant_url, "UPDATE system_metadata SET value = 'since' WHERE key = 'note'")
    assert wanted is not None and wanted.path.is_dir(), "last night's prune kept it: not yet 7 days old"
    clock.at = NOON
    listed = backups.list_backups(tmp_path / "backups")
    assert wanted.path not in backups.to_keep(listed, NOON), "past its 7 days now: the next prune takes it"
    return clock, control_url, tenant_url, wanted


def test_a_backup_just_past_its_seven_days_is_restored_and_is_still_there(week_old, tmp_path, capsys):
    clock, control_url, tenant_url, wanted = week_old
    assert cli.main(["restore", wanted.name, "--yes"]) == 0
    assert "✓ Restored the backup from" in capsys.readouterr().out
    assert _value(tenant_url, "note") == "a week ago"
    backups.verify(backups.read(wanted.path))  # whole, to restore again

    # The next night's backup prunes as every backup does: the week-old one goes then, by the rule.
    clock.at = NOON.replace(hour=3, minute=2) + timedelta(days=1)
    backups.back_up(tmp_path, control_url, "nightly", pg_bin=PG_BIN)
    assert not wanted.path.exists()
    kinds = [b.kind for b in backups.list_backups(tmp_path / "backups")]
    assert kinds.count("before-restore") == 1, "what was here before the restore is kept, to undo it"


def test_refused_while_lumiverb_runs_the_backup_is_still_there_for_the_next_try(week_old, monkeypatch, capsys):
    clock, _, tenant_url, wanted = week_old
    monkeypatch.setattr(backups, "CLOSING_GRACE_SEC", 0.5)
    engine = create_engine(tenant_url, connect_args={"application_name": "lumiverb-api"})
    try:
        with engine.connect():
            assert cli.main(["restore", wanted.name, "--yes"]) == 1
    finally:
        engine.dispose()
    assert "Lumiverb is still running (connected: " in capsys.readouterr().err
    assert _value(tenant_url, "note") == "since", "nothing was changed"
    backups.verify(backups.read(wanted.path))

    # Lumiverb stopped, the same command again five minutes later, as the message and the guide say.
    clock.at = NOON + timedelta(minutes=5)
    assert cli.main(["restore", wanted.name, "--yes"]) == 0
    assert _value(tenant_url, "note") == "a week ago"
