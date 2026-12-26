"""When the nightly jobs run (src/server/nightly.py): 03:00 on the machine's
clock, or the env file's LUMIVERB_NIGHTLY_AT, with a time zone or without."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest
from pydantic import ValidationError

from src.server import backups, nightly
from src.server.lifecycle import upkeep
from src.server.nightly import Nightly, parse

pytestmark = pytest.mark.fast

NEW_YORK = parse("04:00 America/New_York")


def _utc(*when: int) -> datetime:
    return datetime(*when, tzinfo=UTC)


def _local(*when: int) -> datetime:
    return datetime(*when).astimezone()


def test_unset_it_is_three_in_the_morning_on_the_machines_clock():
    assert parse("") == Nightly() and Nightly().at == time(3, 0) and Nightly().zone is None
    assert parse("").latest(_local(2026, 10, 10, 15, 0)) == _local(2026, 10, 10, 3, 0)
    assert parse("").latest(_local(2026, 10, 10, 3, 0)) == _local(2026, 10, 10, 3, 0)
    assert parse("").latest(_local(2026, 10, 10, 2, 59)) == _local(2026, 10, 9, 3, 0)
    assert parse("").next(_local(2026, 10, 11, 2, 0)) == _local(2026, 10, 11, 3, 0)
    assert parse("").next(_local(2026, 10, 11, 3, 0)) == _local(2026, 10, 12, 3, 0)


def test_another_time_on_the_machines_clock():
    assert parse("23:30").latest(_local(2026, 10, 10, 15, 0)) == _local(2026, 10, 9, 23, 30)


def test_a_zones_time_whatever_the_machines_clock_is():
    assert NEW_YORK.latest(_utc(2026, 12, 26, 8, 59)) == _utc(2026, 12, 25, 9, 0)
    assert NEW_YORK.latest(_utc(2026, 12, 26, 9, 0)) == _utc(2026, 12, 26, 9, 0)
    assert NEW_YORK.next(_utc(2026, 12, 26, 2, 0)) == _utc(2026, 12, 26, 9, 0)


def test_a_named_zone_stays_at_four_when_the_clocks_change():
    # New York goes to summer time on 14 March 2027 and back on 7 November.
    assert NEW_YORK.next(_utc(2027, 3, 13, 12, 0)) == _utc(2027, 3, 14, 8, 0)
    assert NEW_YORK.next(_utc(2027, 11, 6, 12, 0)) == _utc(2027, 11, 7, 9, 0)
    # A time the change skips (02:30) or has twice (01:30) still comes once a day.
    for said in ("02:30 America/New_York", "01:30 America/New_York"):
        for day in (_utc(2027, 3, 12, 12, 0), _utc(2027, 11, 5, 12, 0)):
            times = [day]
            for _ in range(4):
                times.append(parse(said).next(times[-1]))
            assert [t.astimezone(NEW_YORK.zone).date() - day.date() for t in times[1:]] == [
                timedelta(days=n) for n in (1, 2, 3, 4)]


@pytest.mark.parametrize("said", ["4", "4:00", "24:00", "04:60", "04:00:00", "4am", "04:00  America/New_York",
                                  "America/New_York", "04:00 ../etc/passwd", "04:00 /etc/localtime", "04:00\nX=1"])
def test_what_isnt_a_time_is_refused_with_how_to_write_it(said):
    with pytest.raises(ValueError, match="write it as 04:00, or with a time zone as 04:00 America/New_York"):
        parse(said)


@pytest.mark.parametrize("zone", ["Eastern", "America", "America/New_Yrok"])
def test_a_zone_there_isnt_is_refused_by_name(zone):
    with pytest.raises(ValueError, match=f"no time zone called {zone}"):
        parse(f"04:00 {zone}")


def test_the_server_doesnt_start_on_a_time_it_cant_read(monkeypatch, tmp_path, capsys):
    from src.server.config import Settings
    from src.server.lifecycle import cli

    monkeypatch.setenv(nightly.SETTING, "4am")
    with pytest.raises(ValidationError, match="isn't a time"):
        Settings()
    monkeypatch.setenv(nightly.SETTING, "04:00 America/New_York")
    assert parse(Settings().lumiverb_nightly_at) == NEW_YORK
    monkeypatch.delenv(nightly.SETTING)
    # A Mac's service says so before it starts anything.
    env = tmp_path / "env"
    env.write_text("CONTROL_PLANE_DATABASE_URL=postgresql://x\nTENANT_DATABASE_URL_TEMPLATE=postgresql://x/{tenant_id}\n"
                   f"DATA_DIR={tmp_path / 'data'}\nLUMIVERB_NIGHTLY_AT=4am\n")
    monkeypatch.setattr(cli, "Supervisor", None)
    assert cli.main(["run", "--env", str(env)]) == 1
    assert "LUMIVERB_NIGHTLY_AT='4am' isn't a time" in capsys.readouterr().err


# -- A change of the time: no night is missed ------------------------------------------


def _nights(before: Nightly, after: Nightly, changed: datetime, hours: int = 96) -> list[datetime]:
    """The backups the 5-minute upkeep makes from 60 hours before `changed` on, the time set anew at `changed`."""
    now, newest, made = changed - timedelta(hours=60), None, []
    while now < changed + timedelta(hours=hours):
        if backups.nightly_due(before if now < changed else after, newest, now):
            newest = now
            made.append(now)
        now += timedelta(minutes=5)
    return made


@pytest.mark.parametrize("hour", range(24))
def test_no_day_goes_without_a_backup_whatever_hour_the_time_changes_at(hour):
    # The demo's: 03:00 UTC, then 04:00 in New York (09:00 UTC).
    changed = _utc(2026, 12, 26, hour, 2)
    made = _nights(parse("03:00 UTC"), NEW_YORK, changed)
    gaps = [b - a for a, b in zip(made[1:], made[2:], strict=False)]
    # Never more than the 6 hours between the two times late, and then one a day at 04:00.
    assert max(gaps) <= timedelta(hours=30, minutes=5)
    after = [t for t in made if t > changed + timedelta(hours=24)]
    assert {(t.hour, t.minute // 5) for t in after} == {(9, 0)}
    assert len({t.date() for t in after}) == len(after)
    # The change itself makes one more at most: today's new time had gone by with none since.
    assert len([t for t in made if changed <= t < changed + timedelta(minutes=5)]) <= 1


def test_the_first_night_after_a_change_makes_one_backup_not_two():
    # Changed in the evening in New York, after the night's 03:00 UTC went by.
    made = _nights(parse("03:00 UTC"), NEW_YORK, _utc(2026, 12, 26, 3, 30))
    assert [t.replace(minute=0) for t in made if t.day in (26, 27)] == [
        _utc(2026, 12, 26, 3, 0), _utc(2026, 12, 26, 9, 0), _utc(2026, 12, 27, 9, 0)]


def test_a_mac_cleans_up_at_the_same_time(tmp_path):
    s = upkeep.Schedule(_utc(2026, 12, 25, 20, 0), tmp_path / "state.json", NEW_YORK)
    s.done("upkeep", _utc(2026, 12, 26, 9, 0))
    assert s.due(_utc(2026, 12, 26, 8, 59)) == []
    assert s.due(_utc(2026, 12, 26, 9, 0)) == ["cleanup"]
    s.done("cleanup", _utc(2026, 12, 26, 9, 0))
    assert "cleanup" not in s.due(_utc(2026, 12, 27, 8, 59))


def test_a_last_cleanup_kept_without_a_zone_still_counts(tmp_path):
    (tmp_path / "state.json").write_text('{"cleanup_at": "2026-12-25T03:00:12"}')
    s = upkeep.Schedule(_local(2026, 12, 25, 20, 0), tmp_path / "state.json", Nightly())
    s.done("upkeep", _local(2026, 12, 25, 20, 0))
    assert s.due(_local(2026, 12, 25, 20, 1)) == []
    assert "cleanup" in s.due(_local(2026, 12, 26, 3, 1))
