"""When the nightly jobs run: the databases' backup (src/server/backups.py)
and the cleanup (lifecycle/upkeep.py on a Mac, lumiverb-upkeep-daily.timer
on Linux).

03:00 on the machine's own clock, unless the env file's LUMIVERB_NIGHTLY_AT
says another time, with a time zone or without:

    LUMIVERB_NIGHTLY_AT=04:00
    LUMIVERB_NIGHTLY_AT=04:00 America/New_York

A server's own clock is often UTC. A named zone keeps the time through
summer time's changes. deploy-api.sh and update-api.sh read the same line
into the timer (nightly_on), so what's accepted here is what's accepted there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

SETTING = "LUMIVERB_NIGHTLY_AT"
_SHAPE = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])(?: ([A-Za-z][A-Za-z0-9_+/-]*))?")


@dataclass(frozen=True)
class Nightly:
    at: time = time(3, 0)
    zone: ZoneInfo | None = None  # None: the machine's own

    def _on(self, day: date) -> datetime:
        wall = datetime.combine(day, self.at)
        return wall.replace(tzinfo=self.zone) if self.zone else wall.astimezone()

    def latest(self, now: datetime) -> datetime:
        """The latest nightly time at or before `now` (aware, as what's returned)."""
        today = now.astimezone(self.zone).date()
        return self._on(today) if self._on(today) <= now else self._on(today - timedelta(days=1))

    def next(self, now: datetime) -> datetime:
        """The first nightly time after `now`."""
        today = now.astimezone(self.zone).date()
        return self._on(today) if self._on(today) > now else self._on(today + timedelta(days=1))


def parse(said: str) -> Nightly:
    """The setting's value; empty is the default. Raises ValueError saying what's wrong with it."""
    if not said:
        return Nightly()
    shape = _SHAPE.fullmatch(said)
    if shape is None:
        raise ValueError(f"{SETTING}={said!r} isn't a time: write it as 04:00, or with a time zone as "
                         "04:00 America/New_York")
    hour, minute, zone = shape.groups()
    try:
        return Nightly(time(int(hour), int(minute)), ZoneInfo(zone) if zone else None)
    except (OSError, ValueError, LookupError):  # none by that name, or a folder of them (America)
        raise ValueError(f"{SETTING}={said!r}: this computer knows no time zone called {zone}. "
                         "They're named as America/New_York is") from None
