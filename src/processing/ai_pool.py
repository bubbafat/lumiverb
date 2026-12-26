"""The account's AI machines doing a job, for the worker (Settings → AI).

Each machine is an OpenAI-compatible endpoint with its own limit of
requests at once (Lumiverb's AI worker lists its models the same way,
ADR-022); the job has one model (Robert's call, Oct 8). Before sending a
machine work, the worker checks it offers the model, and tells the server
what it found, per machine. The built-in machine is the worker's own
computer: it's checked here (faster-whisper installed and the model one it
knows; CLIP's model one the scheduler loads: the job's guard says how), not
asked. A server is asked for the model by the
name it lists it as (Systran/faster-whisper-small for small). Requests go to online machines, each
up to its limit, least busy for its size first. A machine that fails a
request (the endpoint's fault: unreachable, out of memory, the model gone)
is skipped and its item goes to another; it's checked again a minute
later. Only when no machine is left is it the endpoint's fault for the job,
which then waits without charging any clip.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.processing.workers.captions.base import CaptionError, CaptionProvider
from src.processing.workers.embeddings.base import EmbeddingError
from src.processing.workers.faces import FaceError
from src.processing.workers.transcripts.base import Heard, Transcriber, TranscriptError
from src.shared.ai_jobs import AI_JOBS, JOBS
from src.shared.vision_endpoint import VisionEndpointError, list_models
from src.shared.whisper_models import BUILT_IN_MODELS, canonical, served_as

logger = logging.getLogger(__name__)

# How long a machine that failed waits before it's checked again.
RECHECK_SEC = 60.0
# How long a request waits for a free slot before looking again (for a machine back online).
WAIT_SEC = 1.0


@dataclass(eq=False)
class Machine:
    machine_id: str
    name: str
    api_url: str
    api_key: str | None
    at_once: int
    # The certificate an https machine was added with, the only one taken from it ("": any trusted one).
    fingerprint: str = ""
    # The worker's own computer (no URL): it does the job itself.
    built_in: bool = False
    # It shares the GPU video is decoded on here: video work comes first.
    shares_gpu: bool = False
    # The name it knows the job's model by, once checked.
    serves: str = ""
    online: bool = False
    error: str = ""
    checked_at: float | None = None
    # Why it can't be used, as last logged: a check says it again only when that changes.
    logged: str = ""
    busy: int = 0
    checking: bool = field(default=False, repr=False)


# How the built-in machine is checked for a job's model: (the models it offers, the name it
# serves this one by, why it can't do it: "" when it can).
BuiltInCheck = Callable[[str], tuple[list[str], str, str]]


class MachinePool:
    def __init__(self, client: Any, job: str, *, clock: Callable[[], float] = time.monotonic,
                 recheck_sec: float = RECHECK_SEC, built_in_check: BuiltInCheck | None = None) -> None:
        self._client = client
        self.job = job
        self._built_in_check = built_in_check
        # Whether its built-in machine gives this machine's GPU to video work (AiJob.built_in_yields).
        self._built_in_yields = AI_JOBS[job].built_in_yields if job in AI_JOBS else True
        self.label = JOBS.get(job, job)
        self._clock = clock
        self._recheck_sec = recheck_sec
        self.model = ""
        # Why no machine may be asked for the model yet, whatever it offers (its license isn't accepted on this
        # server: src/server/repository/model_licenses.py); "" when they may.
        self.waits = ""
        self.machines: list[Machine] = []
        # Why the job can't go ahead; None while a machine is online.
        self.error: str | None = None
        self._cond = threading.Condition()
        # Requests a machine sharing the GPU gives up while video is decoded
        # on it (the scheduler sets it): video work comes first, down to none.
        self.gpu_hold = 0

    def load(self) -> None:
        """The job's model and machines, from the server (raises when it can't say).
        Machines already known are updated in place, so requests in flight keep
        counting against them; ones no longer listed are dropped. A machine
        whose address, key or certificate changed, or every machine when the
        model did, is checked again before it's sent anything (the next request
        checks it), so nothing the old model makes is saved as the new one's."""
        data = self._client.get(f"/v1/ai/jobs/{self.job}").json()
        model = data.get("model") or ""
        with self._cond:
            known = {m.machine_id: m for m in self.machines}
            machines = []
            for m in data.get("machines") or []:
                api_key = m.get("api_key") or None
                fingerprint = m.get("fingerprint") or ""
                machine = known.get(m["machine_id"])
                if machine is None:
                    machine = Machine(machine_id=m["machine_id"], name=m["name"], api_url=m["api_url"],
                                      api_key=api_key, at_once=1, fingerprint=fingerprint)
                elif model != self.model or (machine.api_url, machine.api_key, machine.fingerprint) != (
                        m["api_url"], api_key, fingerprint):
                    machine.online, machine.serves, machine.checked_at = False, "", None
                machine.name, machine.api_url, machine.api_key = m["name"], m["api_url"], api_key
                machine.fingerprint = fingerprint
                machine.at_once = max(1, int(m.get("at_once") or 1))
                machine.built_in = bool(m.get("built_in"))
                machine.shares_gpu = bool(m.get("shares_gpu")) or (machine.built_in and self._built_in_yields)
                machines.append(machine)
            self.machines = machines
            self.model = model
            self.waits = data.get("waits") or ""
            self._cond.notify_all()

    def check(self) -> bool:
        """Read the job's machines and check each. True when one is online.
        Safe while requests are in flight (load() keeps what they hold)."""
        self.load()
        return self.recheck()

    def recheck(self) -> bool:
        """Check each machine again (mid-run too). True when one is online."""
        if self.model:
            for machine in self.machines:
                self._check(machine)
        self._why()
        return not self.down

    @property
    def down(self) -> bool:
        return not self.model or bool(self.waits) or not any(m.online for m in self.machines)

    def limit(self, machine: Machine) -> int:
        """Requests the machine takes at once now: fewer while video work has
        the GPU it shares."""
        return max(0, machine.at_once - self.gpu_hold) if machine.shares_gpu else machine.at_once

    def set_gpu_hold(self, hold: int) -> None:
        with self._cond:
            self.gpu_hold = max(0, hold)
            self._cond.notify_all()

    def capacity(self) -> int:
        """Requests the online machines take at once, together (now)."""
        with self._cond:
            return 0 if self.waits else sum(self.limit(m) for m in self.machines if m.online)

    def describe(self) -> str:
        on = [f"{m.name} ({m.at_once} at once)" for m in self.machines if m.online]
        off = [f"{m.name}: {m.error}" for m in self.machines if not m.online]
        return f"{self.model} on {', '.join(on) or 'no machine'}" + (f"; offline: {'; '.join(off)}" if off else "")

    def acquire(self, exclude: Collection[Machine] = ()) -> Machine | None:
        """A slot on an online machine not in exclude (waiting for one to free,
        or for a check under way), or None when none is left. Release it when
        the request is done."""
        while True:
            self._recheck_due()
            with self._cond:
                if self.waits:
                    self._why()
                    return None
                left = [m for m in self.machines if m not in exclude]
                online = [m for m in left if m.online]
                if not online:
                    if any(m.checking for m in left):
                        self._cond.wait(WAIT_SEC)  # it may be back in a moment
                        continue
                    self._why()
                    return None
                free = [m for m in online if m.busy < self.limit(m)]
                if free:
                    machine = min(free, key=lambda m: m.busy / max(1, self.limit(m)))
                    machine.busy += 1
                    return machine
                self._cond.wait(WAIT_SEC)

    def release(self, machine: Machine) -> None:
        with self._cond:
            machine.busy = max(0, machine.busy - 1)
            self._cond.notify_all()

    def fault(self, machine: Machine, error: object) -> None:
        """A request failed for the machine's sake: skip it until it's checked again."""
        with self._cond:
            newly = machine.online
            if newly:
                machine.online = False
                machine.error = machine.logged = str(error)
                machine.checked_at = self._clock()
            self._cond.notify_all()
        if newly:
            logger.warning("%s: %s failed (%s); the others take its work", self.label, machine.name, error)
            self._report(machine, [])

    def _check(self, machine: Machine) -> None:
        model = self.model
        detail = None  # what went wrong there, for the log alone
        if machine.built_in:
            models, serves, error = (self._built_in_check(model) if self._built_in_check is not None
                                     else self._check_built_in())
        else:
            try:
                models = list_models(machine.api_url, machine.api_key, fingerprint=machine.fingerprint, log=False)
                serves = served_as(models, model) or ""
                error = "" if serves else f"{machine.api_url} doesn't offer {model}."
            except VisionEndpointError as e:
                models, serves, error, detail = [], "", str(e), e.detail
        why = f"{error} {detail}" if detail else error
        with self._cond:
            if self.model != model:  # the model changed meanwhile: checked again, with it
                machine.checking = False
                self._cond.notify_all()
                return
            machine.online = not error
            machine.error = error
            machine.serves = serves
            machine.checked_at = self._clock()
            machine.checking = False
            before, machine.logged = machine.logged, why
            self._cond.notify_all()
        if why and why != before:
            logger.warning("%s: %s can't be used: %s", self.label, machine.name, why)
        elif before and not why:
            logger.info("%s: %s can be used again", self.label, machine.name)
        self._report(machine, models)

    def _check_built_in(self) -> tuple[list[str], str, str]:
        """(models, the name it serves the model by, why it can't): this computer's Whisper."""
        from src.processing.workers.transcripts.local import unavailable

        why = unavailable()
        if why:
            return [], "", why
        if canonical(self.model) not in BUILT_IN_MODELS:
            return BUILT_IN_MODELS, "", f"The built-in Whisper doesn't know {self.model}."
        return BUILT_IN_MODELS, canonical(self.model), ""

    def _recheck_due(self) -> None:
        now = self._clock()
        with self._cond:
            due = [m for m in self.machines if not m.online and not m.checking
                   and (m.checked_at is None or now - m.checked_at >= self._recheck_sec)]
            for m in due:
                m.checking = True
        for m in due:
            self._check(m)

    def _report(self, machine: Machine, models: list[str]) -> None:
        try:
            self._client.post(f"/v1/ai/machines/{machine.machine_id}/status",
                              json={"online": machine.online, "error": machine.error, "models": models})
        except Exception as e:  # noqa: BLE001 — never let reporting stop the work
            logger.warning("Couldn't tell the server what %s said: %s", machine.name, e)

    def _why(self) -> None:
        if not self.model:
            self.error = f"No model is chosen for {self.label.lower()}. An admin picks one in Settings → AI."
        elif self.waits:
            self.error = self.waits
        elif not self.machines:
            self.error = f"No machine does {self.label.lower()}. An admin adds one in Settings → AI."
        elif not any(m.online for m in self.machines):
            why = "; ".join(f"{m.name}: {m.error}" for m in self.machines)
            self.error = f"No machine doing {self.label.lower()} is online ({why}). Settings → AI shows each."
        else:
            self.error = None


class _OnAMachine:
    """Work on whichever of the pool's machines is free; a machine's own
    failure moves the item to another. error: the job's error type, which
    says whether a failure was the machine's (endpoint_fault)."""

    error: type[CaptionError] | type[TranscriptError] | type[EmbeddingError] | type[FaceError]
    # A failure that's the item's, not the machine's: try the other machines
    # before giving up on it (a server may refuse what another takes).
    move_item_faults = False

    def __init__(self, pool: MachinePool, make: Callable[[Machine], Any]) -> None:
        self._pool = pool
        self._make = make
        # The model its work is saved as made with: once the job's model
        # changes, nothing more is asked of it (the next model would answer).
        self.model = pool.model
        self._providers: dict[tuple, Any] = {}
        self._lock = threading.Lock()

    def _provider(self, machine: Machine) -> Any:
        # A machine whose address, key, certificate or model name changed gets a new one.
        key = (machine.machine_id, machine.api_url, machine.api_key, machine.fingerprint, machine.serves)
        with self._lock:
            if key not in self._providers:
                self._providers = {k: v for k, v in self._providers.items() if k[0] != machine.machine_id}
                self._providers[key] = self._make(machine)
            return self._providers[key]

    def _on_a_machine(self, call: Callable[[Any], Any]) -> Any:
        """Each machine at most once per item: machines that list the model but
        fail every request come back after their recheck, and an item mustn't
        go round them forever. A failure that isn't the machine's says which
        machine served it (the guard charges the clip only if it's still fine)."""
        tried: list[Machine] = []
        last: Exception | None = None
        item_fault: Exception | None = None
        while True:
            machine = self._pool.acquire(exclude=tried)
            if machine is None:
                if item_fault is not None:
                    raise item_fault
                why = self._pool.error if self._pool.down else None
                raise self.error(why or (f"Every machine failed it; the last: {last}" if last else "No machine is online."),
                                 endpoint_fault=True)
            if self._pool.model != self.model:
                self._pool.release(machine)
                changed = self.error(f"The model changed to {self._pool.model}: this clip waits for work with it.",
                                     endpoint_fault=False)
                changed.model_changed = True
                raise changed
            tried.append(machine)
            try:
                return call(self._provider(machine))
            except self.error as e:
                if not e.endpoint_fault:
                    e.machine = machine
                    if not self.move_item_faults:
                        raise
                    item_fault = e
                    continue
                last = e
                self._pool.fault(machine, e)
            finally:
                self._pool.release(machine)


class PooledCaptionProvider(_OnAMachine, CaptionProvider):
    """Describes and reads images on whichever of the pool's machines is free."""

    error = CaptionError

    @property
    def provider_id(self) -> str:
        return "openai_compatible"

    def describe(self, proxy_path: Path) -> dict:
        return self._on_a_machine(lambda p: p.describe(proxy_path))

    def describe_text(self, text: str) -> dict:
        return self._on_a_machine(lambda p: p.describe_text(text))

    def extract_text(self, proxy_path: Path) -> str:
        return self._on_a_machine(lambda p: p.extract_text(proxy_path))


class PooledTranscriber(_OnAMachine, Transcriber):
    """Transcribes speech on whichever of the pool's machines is free; a
    clip one machine refuses (too big for it, say) goes to the others first."""

    error = TranscriptError
    move_item_faults = True

    def transcribe(self, speech_wav: Path, language: str = "", several_places: bool = False) -> Heard:
        return self._on_a_machine(lambda t: t.transcribe(speech_wav, language, several_places))


class PooledEmbedder(_OnAMachine):
    """CLIP vectors on whichever of the pool's machines is free (ADR-022):
    the built-in machine's own model, or an AI worker's."""

    error = EmbeddingError

    def embed(self, image: bytes) -> dict:
        """{vector, model_id, model_version} for an image (a preview's bytes)."""
        return self._on_a_machine(lambda e: e.embed(image))


class PooledFaces(_OnAMachine):
    """Faces in an image on whichever of the pool's machines is free (ADR-022):
    the built-in machine's own face process, or an AI worker's."""

    error = FaceError

    def detect(self, image: bytes, settings: dict) -> dict:
        """What was found ({detection_model, detection_model_version, embedding_model, faces})."""
        return self._on_a_machine(lambda d: d.detect(image, settings))

