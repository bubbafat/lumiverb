"""A job's AI work only while a machine doing it offers the account's model (ADR-016 phase 3).

Before a job's steps, the worker checks each of the account's machines
doing it (Settings → AI) and tells the server what each said; Settings
shows it. Requests go to the online machines (src/processing/ai_pool.py);
one that fails is skipped and its item goes to another. When no machine can
be used, the job's work doesn't start, or stops: that's the machines'
problem, not any clip's, so no clip is charged a failure. An item's failure
is charged to the clip only when no machine was at fault (the machine
answered, but not usefully) and a check started after the failure finds a
machine offering the model.

The checks run every minute. The log says why a job is on hold when that
starts or changes, and once more when it's over.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from src.processing.ai_pool import BuiltInCheck, MachinePool

logger = logging.getLogger(__name__)


class JobGuard:
    def __init__(self, client: Any, job: str, clock: Callable[[], float] = time.monotonic, *,
                 built_in_check: BuiltInCheck | None = None) -> None:
        self._clock = clock
        # built_in_check: how the job's built-in machine is checked (the transcripts job's Whisper by default).
        self.pool = MachinePool(client, job, clock=clock, built_in_check=built_in_check)
        self.job = job
        self.label = self.pool.label
        self.error: str | None = None
        # Why it's on hold, as last logged.
        self._logged: str | None = None
        # The account's model for the job has been read (a check got its
        # settings): until then `model` says nothing, "" included.
        self.model_read = False
        # When the last check started: a failure after it needs a new one.
        self._checked_at: float | None = None
        # Steps fail items from several threads at once: one check at a time.
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return self.pool.model

    @property
    def down(self) -> bool:
        """No machine can be used: the job's work stops."""
        return self.error is not None

    def check(self) -> bool:
        """Read the account's model and machines and check each. True when the job's work can go ahead."""
        self._checked_at = self._clock()
        try:
            self.pool.check()
        except Exception as e:  # noqa: BLE001 — the server didn't answer: none of the job's work this time
            error = f"Couldn't read the {self.label.lower()} settings: {e}"
        else:
            self.model_read = True
            error = self.pool.error
        self._hold(self.missing_here() or error)
        return not self.down

    def missing_here(self) -> str:
        """Why this computer can't do its own part of the job, whichever machine does the rest ("": it can)."""
        return ""

    def _hold(self, error: str | None) -> None:
        """The job is on hold for this reason (None: it goes ahead); logged only when that's news."""
        self.error = error
        before, self._logged = self._logged, error
        if error and error != before:
            logger.warning("%s: on hold. %s", self.job, error)
        elif before and not error:
            logger.info("%s: no longer on hold", self.job)

    def describe(self) -> str:
        return self.pool.describe()

    def capacity(self) -> int:
        """Requests the online machines take at once, together (at least one)."""
        return max(1, self.pool.capacity())

    def charges(self, error: object) -> bool:
        """Whether a clip's failure is the clip's (charge it) or the machines'
        (it waits, uncharged). A machine's fault reaches here only when no
        machine is left: the job's work stops. Otherwise the machines are
        checked again; it's the clip's only when a check started after its
        failure finds one offering the model."""
        if getattr(error, "model_changed", False):  # caught in a model change: it waits
            return False
        if getattr(error, "endpoint_fault", False):
            with self._lock:
                if not self.down:
                    self._hold(str(error))
            return False
        failed_at = self._clock()
        with self._lock:
            if not self.down and (self._checked_at is None or self._checked_at <= failed_at):
                self._checked_at = self._clock()
                self.pool.recheck()
                self._hold(self.pool.error)
        if self.down:
            return False
        # The machine that served it, found down since: its doing, not the clip's.
        served_by = getattr(error, "machine", None)
        return served_by is None or served_by.online
