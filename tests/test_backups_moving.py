"""Backups made already move to a folder chosen since (src/server/backups.py
move_there), in Settings and in a terminal (lifecycle/cli.py backups-folder).
No database."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.server import backups, drives
from src.server import system_health as h
from src.server.backups import BackupError
from src.server.lifecycle import cli
from src.server.nightly import Nightly
from tests.test_backups import _backup

pytestmark = pytest.mark.fast

NOW = datetime.now(UTC)
_rename = Path.rename


@pytest.fixture
def data(tmp_path) -> Path:
    """A data folder with three backups in it, the newest an hour old."""
    for hours in (1, 25, 49):
        _backup(tmp_path / "data" / "backups", NOW - timedelta(hours=hours))
    return tmp_path / "data"


@pytest.fixture
def drive(tmp_path) -> Path:
    (tmp_path / "drive").mkdir()
    return tmp_path / "drive"


@pytest.fixture
def another_disk(monkeypatch, tmp_path) -> None:
    """`drive` is a disk of its own: nothing is renamed onto it, or off it."""

    def rename(self: Path, to: Path):
        if self.is_relative_to(tmp_path / "drive") != Path(to).is_relative_to(tmp_path / "drive"):
            raise OSError(errno.EXDEV, "Cross-device link")
        return _rename(self, to)

    monkeypatch.setattr(Path, "rename", rename)


def _contents(where: Path) -> dict[str, bytes]:
    return {str(p.relative_to(where)): p.read_bytes() for p in where.rglob("*") if p.is_file()}


@pytest.mark.parametrize("disk", ["the same", "another"])
def test_those_made_already_go_to_the_new_folder(data, drive, disk, request):
    if disk == "another":
        request.getfixturevalue("another_disk")
    before = _contents(data / "backups")
    (data / "backups" / "notes.txt").write_text("mine")
    (drive / "photo.jpg").write_bytes(b"mine too")
    assert backups.set_folder(data, drive) == drive
    assert backups.moving_from(data) == [data / "backups"]
    assert len(backups.every_backup(data)) == 3, "still listed while they wait"
    assert backups.move_there(data) == 3
    assert _contents(drive) == {**before, "photo.jpg": b"mine too"}
    assert _contents(data / "backups") == {"notes.txt": b"mine"}, "what isn't a backup stays"
    assert backups.moving_from(data) == [] and backups.folder(data) == drive
    assert not backups.running(data) and backups.read_state(data)["running"] is None
    # And back to the default, which needs no file of its own once they're there.
    assert backups.set_folder(data, None) == data / "backups"
    assert backups.move_there(data) == 3
    assert len(backups.list_backups(data / "backups")) == 3 and not (data / backups.SETTINGS_FILE).exists()


def test_or_stay_where_they_are(data, drive):
    backups.set_folder(data, drive, move=False)
    assert backups.moving_from(data) == [] and backups.every_backup(data) == []
    assert len(backups.list_backups(data / "backups")) == 3


def test_a_folder_written_another_way_is_the_same_folder(data, drive, tmp_path):
    """A Mac's disk takes /Volumes/backup for /Volumes/Backup: moving a backup onto itself mustn't delete it."""
    backups.set_folder(data, drive)
    backups.move_there(data)
    before = _contents(drive)
    link = tmp_path / "the drive"
    link.symlink_to(drive)
    backups.set_folder(data, link)
    assert backups.moving_from(data) == []
    backups._choose(data, link, [drive])  # even if it were asked to
    backups.move_there(data)
    assert _contents(drive) == before and len(before) == 6


@pytest.mark.usefixtures("another_disk")
def test_an_original_goes_only_once_its_copy_is_the_same(data, drive, monkeypatch):
    def cut_short(source, to):
        Path(to).write_bytes(b"")

    monkeypatch.setattr(shutil, "copy2", cut_short)
    before = _contents(data / "backups")
    backups.set_folder(data, drive)
    with pytest.raises(BackupError, match="isn't the same as the original"):
        backups.move_there(data)
    assert _contents(data / "backups") == before and _contents(drive) == {}, "and no half copy left"


@pytest.mark.usefixtures("another_disk")
def test_one_that_cant_move_doesnt_stop_the_others_and_is_tried_again_an_hour_later(data, drive, monkeypatch):
    newest, stuck, oldest = backups.list_backups(data / "backups")
    copy = shutil.copy2

    def unreadable(source, to):
        if stuck.name in str(source):
            raise OSError(errno.EIO, "Input/output error")
        return copy(source, to)

    monkeypatch.setattr(shutil, "copy2", unreadable)
    backups.set_folder(data, drive)
    with pytest.raises(BackupError, match="Input/output error"):
        backups.move_there(data)
    assert [b.name for b in backups.list_backups(drive)] == [newest.name, oldest.name]
    assert [b.name for b in backups.every_backup(data)] == [newest.name, stuck.name, oldest.name]
    assert backups.moving_from(data) == [data / "backups"]
    assert backups.read_state(data)["move_error"] == "Input/output error."

    started = []  # by upkeep, every 5 minutes
    monkeypatch.setattr(backups, "start_move", lambda *a: started.append(a))
    monkeypatch.setattr(backups, "start", lambda *a, **k: started.append("a backup"))
    due = False
    monkeypatch.setattr(backups, "nightly_due", lambda *a: due)
    for minutes, said in ((50, "not due"), (61, "running")):
        later = datetime.now(UTC) + timedelta(minutes=minutes)
        assert backups.start_nightly_if_due(data, "postgresql://x/y", Nightly(), now=later) == said
    assert started == [(data,)]
    due = True
    assert backups.start_nightly_if_due(data, "postgresql://x/y", Nightly(), now=later) == "started"
    assert started == [(data,), "a backup"], "the nightly one never waits for a move that keeps failing"

    monkeypatch.setattr(shutil, "copy2", copy)
    assert backups.move_there(data) == 1
    assert backups.read_state(data)["move_error"] is None and len(backups.list_backups(drive)) == 3


@pytest.mark.usefixtures("another_disk")
def test_a_new_drive_thats_full_stops_the_move(data, drive, monkeypatch):
    tried = []

    def full(source, to):
        tried.append(source)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copy2", full)
    before = _contents(data / "backups")
    backups.set_folder(data, drive)
    with pytest.raises(BackupError, match="The new folder's drive is full"):
        backups.move_there(data)
    assert len(tried) == 1 and _contents(data / "backups") == before and _contents(drive) == {}


@pytest.mark.usefixtures("another_disk")
def test_the_copy_is_on_the_drive_before_the_original_goes(data, drive, monkeypatch):
    """Else a drive unplugged a moment later could lose both."""
    seen = []
    on_the_drive = backups._on_the_drive

    def watched(path):
        name = path.relative_to(drive).parts[0].removesuffix(backups.PARTIAL) if path != drive else ""
        seen.append(path.name)
        assert not name or len(list((data / "backups" / name).iterdir())) == 2, "the original is still whole"
        on_the_drive(path)

    monkeypatch.setattr(backups, "_on_the_drive", watched)
    backups.set_folder(data, drive)
    assert backups.move_there(data) == 3
    assert seen.count("control_plane.dump") == seen.count(backups.MANIFEST) == 3


@pytest.mark.usefixtures("another_disk")
@pytest.mark.parametrize("gone", [None, "control_plane.dump"])
def test_a_move_that_stopped_before_deleting_an_original_goes_on(data, drive, gone):
    newest = backups.list_backups(data / "backups")[0]
    backups.set_folder(data, drive)
    shutil.copytree(newest.path, drive / newest.name)  # copied, then the API restarted
    if gone:
        (newest.path / gone).unlink()  # or as it was being deleted
    (drive / f"{newest.name}{backups.PARTIAL}").mkdir()
    assert len(backups.every_backup(data)) == 3, "listed once"
    assert backups.move_there(data) == 3
    assert backups.list_backups(data / "backups") == [] and len(backups.list_backups(drive)) == 3


def test_never_over_another_of_the_same_name(data, drive):
    newest = backups.list_backups(data / "backups")[0]
    other = shutil.copytree(newest.path, drive / newest.name)
    (other / "control_plane.dump").write_bytes(b"another install's")
    backups.set_folder(data, drive)
    with pytest.raises(BackupError, match="is in .* already"):
        backups.move_there(data)
    assert newest.path.exists() and (other / "control_plane.dump").read_bytes() == b"another install's"


def test_an_old_drive_that_isnt_plugged_in_is_waited_for_until_told_to_leave_them(data, drive, monkeypatch):
    backups.set_folder(data, drive)
    monkeypatch.setattr(drives, "missing", lambda p: "There's no drive at /Volumes/Old. Is it plugged in?"
                        if p == data / "backups" else None)
    with pytest.raises(BackupError, match="Is it plugged in"):
        backups.move_there(data)
    assert backups.moving_from(data) == [data / "backups"]
    monkeypatch.setattr(drives, "missing", lambda p: "Neither is there.")
    backups.leave_them(data)
    assert backups.moving_from(data) == [] and backups.read_state(data)["move_error"] is None
    assert backups.folder(data) == drive


def test_a_folder_on_a_drive_that_isnt_plugged_in_now_is_waited_for_too(data, drive, monkeypatch):
    backups.set_folder(data, drive)
    backups.move_there(data)
    unplugged = drive.rename(drive.with_name("unplugged"))
    monkeypatch.setattr(drives, "missing", lambda p: "There's no drive." if p == drive and not p.exists() else None)
    backups.set_folder(data, None)
    assert backups.moving_from(data) == [drive]
    with pytest.raises(BackupError, match="There's no drive"):
        backups.move_there(data)
    unplugged.rename(drive)
    assert backups.move_there(data) == 3


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
def test_a_folder_it_may_not_read_isnt_taken_for_an_empty_one(data, drive):
    """As a Mac refuses an external drive until it's allowed in its Privacy settings."""
    before = _contents(data / "backups")
    (data / "backups").chmod(0)
    try:
        backups.set_folder(data, drive)
        assert backups.moving_from(data) == [data / "backups"]
        with pytest.raises(BackupError, match="Lumiverb can't read .*: Permission denied"):
            backups.move_there(data)
        assert backups.moving_from(data) == [data / "backups"]
    finally:
        (data / "backups").chmod(0o700)
    assert backups.move_there(data) == 3 and _contents(drive) == before


@pytest.mark.usefixtures("another_disk")
@pytest.mark.skipif(not hasattr(fcntl, "F_FULLFSYNC"), reason="a Mac's")
def test_a_drive_that_failed_to_write_keeps_the_original(data, drive, monkeypatch):
    def failed(*_):
        raise OSError(errno.EIO, "Input/output error")

    before = _contents(data / "backups")
    backups.set_folder(data, drive)
    with monkeypatch.context() as m:
        m.setattr(backups, "_one_at_a_time", lambda *a, **k: contextlib.nullcontext())
        m.setattr(fcntl, "fcntl", failed)
        with pytest.raises(BackupError, match="Input/output error"):
            backups.move_there(data)
    assert _contents(data / "backups") == before and _contents(drive) == {}


def test_a_second_change_carries_what_the_first_left(data, drive, tmp_path):
    (tmp_path / "third").mkdir()
    backups.set_folder(data, drive)  # and nothing moved yet
    _backup(drive, NOW)
    backups.set_folder(data, tmp_path / "third")
    assert backups.moving_from(data) == [data / "backups", drive]
    assert backups.move_there(data) == 4
    assert len(backups.list_backups(tmp_path / "third")) == 4


def test_no_room_is_said_before_anything_changes(data, drive, monkeypatch):
    from src.server.storage import move

    monkeypatch.setattr(move, "same_disk", lambda a, b: False)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 9, 1))
    with pytest.raises(BackupError, match=r"There isn't room: the backups made already are 3\.0 KB and .* has 1 bytes free"):
        backups.set_folder(data, drive)
    assert backups.folder(data) == data / "backups"
    for b in backups.list_backups(data / "backups"):  # copied already, their originals not deleted yet
        shutil.copytree(b.path, drive / b.name)
    assert backups.set_folder(data, drive) == drive


def test_not_while_a_backup_is_made(data, drive, monkeypatch):
    monkeypatch.setattr(backups, "LOOK_WAIT_SEC", 0.1)
    with backups._one_at_a_time(data):
        with pytest.raises(BackupError, match="A backup is being made already") as refused:
            backups.set_folder(data, drive)
        assert (refused.value.code, refused.value.status) == ("backup_running", 409)
        backups._update_state(data, running={"kind": backups.MOVING})
        with pytest.raises(BackupError, match="The backups are being moved"):
            backups.back_up(data, "postgresql://x/y", "now")
    assert backups.folder(data) == data / "backups"


def test_the_admin_row_says_how_it_goes():
    hour = timedelta(hours=1)
    row = h.backups_row(newest=NOW - hour, running={"kind": "moving", "done": 2, "of": 18}, now=NOW)
    assert row.state == h.GREEN and "Moving the backups now (3 of 18)." in row.reason
    row = h.backups_row(newest=NOW - hour, move_error="The drive is full.", now=NOW)
    assert row.state == h.YELLOW and row.reason.endswith("Some backups aren't in the new folder yet. The drive is full.")


# -- In a terminal -------------------------------------------------------------------


@pytest.fixture
def terminal(data, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("CONTROL_PLANE_DATABASE_URL", "postgresql://x/y")
    monkeypatch.delenv("LUMIVERB_ENV_FILE", raising=False)
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("it asked"))
    return lambda *args: cli.main(["backups-folder", *map(str, args)])


def test_the_command_says_where_they_go_and_changes_it(terminal, data, drive, capsys, monkeypatch):
    assert terminal() == 0
    assert capsys.readouterr().out.strip() == str(data / "backups")
    assert terminal(drive) == 0
    said = capsys.readouterr().out
    assert f"✓ Backups go to {drive}" in said and "✓ Moved 3 backup(s) there" in said
    assert len(backups.list_backups(drive)) == 3
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    assert terminal(drive / "new") == 1 and not (drive / "new").exists()
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("it asked"))
    assert terminal(drive / "new", "--yes", "--leave") == 0
    assert backups.folder(data) == drive / "new" and len(backups.list_backups(drive)) == 3
    assert terminal("--default") == 0
    assert backups.folder(data) == data / "backups"
    assert terminal("") == 1 and "Say which folder" in capsys.readouterr().err


def test_the_command_says_what_went_wrong(terminal, data, drive, capsys, monkeypatch):
    def stops(*_):
        raise BackupError("The drive is full.")

    def busy(_):
        raise BackupError("The backups are being moved. Try again when that's done.", "backup_running", 409)

    assert terminal("/lumiverb-no-such-drive/b") == 1
    assert "There's no drive" in capsys.readouterr().err
    assert terminal(data / "tmp") == 1
    assert "choose another name" in capsys.readouterr().err
    with monkeypatch.context() as m:
        m.setattr(backups, "_check_room", stops)
        assert terminal(drive / "new", "--yes") == 1 and not (drive / "new").exists(), "made, then taken away again"
        assert "The drive is full." in capsys.readouterr().err
    with monkeypatch.context() as m:
        m.setattr(backups, "move_there", busy)
        assert terminal(drive) == 0
        assert "It moves them itself when that's done." in capsys.readouterr().out
    backups.set_folder(data, None)

    monkeypatch.setattr(backups, "move_there", stops)
    assert terminal(drive) == 1
    assert "✗ Not all of them moved. The drive is full. Lumiverb tries again in an hour." in capsys.readouterr().err
    assert terminal() == 0
    assert f"! Some are still in {data / 'backups'}: waiting to be moved" in capsys.readouterr().out
