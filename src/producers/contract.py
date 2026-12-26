"""What a producer declares (ADR-016 phase 4): the public part of a producer.

A producer makes one kind of artifact for the clips it applies to. It says,
in one place, everything the rest of Lumiverb needs to know about it: what
it makes and at which version, what it's made from, which clips it applies
to and how a clip shows it's made, the settings that change its output,
the pool its work waits on (and so the AI job whose machines do it), its
tier, whether it can be made again in place and what goes with it then,
and its work (a src/producers/runner.py Work: make and save). Everything
else reads it from the registry (src/producers/__init__.py): the scheduler
(queue, kinds, pools and their slots, GPU sharing, runners), the reconciler
and lineage, the repair summary, the AI jobs and where each one's model is
kept (Settings → AI), and
GET /v1/producers (which Settings → Processing shows as it comes). Adding a
producer is one folder: docs/architecture.md, "Adding a producer".

A producer's ``__init__`` only declares: it imports this module (and
src/producers/prompts.py, src/producers/pools.py), never what imports the
registry (src/shared/producers.py, the server, processing), or it would be
found half-loaded. Its work lives in a module of its own (work.py),
imported when the scheduler first needs it, and may import anything.

SQL fragments are conditions on ``active_assets a``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

# Tiers, highest first (Robert, Oct 9): 1 see it (scans, which make
# thumbnails and previews, and probes); 2 prepare (analysis copies, which
# transcripts and scenes are made from); 3 find it (the AI and the rest that
# makes clips findable); 4 redo what's stale (the scheduler's, not a producer's).
SEE, PREPARE, FIND, REDO = 1, 2, 3, 4

IMAGE = ("image",)
VIDEO = ("video",)
ALL = ("image", "video")


# A quality's notches, lowest first (Setting kind "notch", ADR-018 decision 6), and what x264's CRF each
# stands for in a render a browser plays: better is the CRF 28 every one was made with before notches.
QUALITY = ("good", "better", "best")
X264_CRF = {"good": {"crf": 32}, "better": {"crf": 28}, "best": {"crf": 23}}

# Why a setting can't be changed here.
ITS_JOBS = "Chosen in Settings → AI, for every producer its machines run."
NOT_READ_YET = "Not read by this producer yet: changing it would change nothing it makes."


@dataclass(frozen=True)
class Setting:
    """A producer's setting, as Settings → Processing shows it (bounds,
    advanced or not). An output-affecting one (remakes) goes into the
    lineage hash; one that only changes what's done with the artifacts
    made (how faces are grouped) doesn't, and its producer's ``regroup``
    runs when it changes."""

    key: str
    default: Any
    label: str
    kind: str = "int"  # "int" | "float" | "text" | "bool" | "level" | "notch" | "choice"
    minimum: float | None = None
    maximum: float | None = None
    unit: str = ""
    advanced: bool = False  # folded away until asked for
    # Came after what this version made: at its default it changes nothing, so it's left out of the settings
    # (and of lineage) there, and nothing made before it is out of date.
    added: bool = False
    # Why it can't be changed here ("" = it can): only what the producer's
    # code reads is offered, or lineage would claim settings nothing used.
    fixed: str = ""
    # Changing it makes the artifact again (it's in lineage). False: it
    # changes only what's done with what's made; nothing is made again.
    remakes: bool = True
    # kind "level": its values, lowest first. A level isn't in the lineage
    # hash (remakes False): lineage records the level an artifact was made
    # at apart from it, and one made below the level now is out of date
    # ("below"), counted apart and made again only when asked; one made at
    # or above it is current (lineage.counts, lineage.redo_below).
    # kind "notch" (ADR-018 decision 6): a quality ("good", "better",
    # "best"), not an encoder's number: its values, lowest first, and what
    # each stands for (means: {"better": {"crf": 28}}). It's in lineage as
    # what it stands for (shared/producers.resolved), so a notch that means
    # the numbers before it makes nothing stale, and a producer's work reads
    # the numbers; each encoder maps them to its own (NVENC's CQ from x264's
    # CRF). Retuning a notch makes what it made another way than now.
    # kind "choice": one of its values, as it is (a transcript's language).
    choices: tuple[str, ...] = ()
    means: dict[str, dict[str, Any]] = field(default_factory=dict, hash=False, compare=False)

    def check(self, value: Any) -> Any:
        """The value as stored, or ValueError saying what's wrong with it."""
        if self.kind in ("level", "notch", "choice"):
            if value not in self.choices:
                if self.kind == "choice" and len(self.choices) > 6:  # a language: Settings lists them
                    raise ValueError(f"{self.label} is one of its {len(self.choices)} choices, as Settings lists them")
                raise ValueError(f"{self.label} is one of {', '.join(self.choices)}")
            return value
        if self.kind == "bool":
            if not isinstance(value, bool):
                raise ValueError(f"{self.label} is yes or no (true or false)")
            return value
        if self.kind == "text":
            if not isinstance(value, str):
                raise ValueError(f"{self.label} is text")
            if not value.strip():
                raise ValueError(f"{self.label} can't be empty")
            if "\x00" in value or len(value) > 4000:
                raise ValueError(f"{self.label} is text, up to 4,000 characters")
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{self.label} is a number")
        try:
            number = float(value)
        except OverflowError:  # a whole number too big for a float
            number = math.inf
        # NaN and infinity are within no bounds (JSON parsers take them).
        if not math.isfinite(number) or (self.minimum is not None and number < self.minimum) \
                or (self.maximum is not None and number > self.maximum):
            raise ValueError(self.bounds())
        if self.kind == "int":
            if not number.is_integer():
                raise ValueError(f"{self.label} is a whole number")
            return int(number)
        return number

    def bounds(self) -> str:
        unit = f" {self.unit}" if self.unit else ""
        if self.minimum is None or self.maximum is None:
            return f"{self.label} is a finite number"
        return f"{self.label} is from {self.minimum:g} to {self.maximum:g}{unit}"


@dataclass(frozen=True)
class AiJob:
    """Work the account's AI machines do (Settings → AI): one model for the
    account, kept by the job's name (the tenant's ai_job_models); a machine
    does the job only while it offers that model. Producers sharing the
    machines name the same job (through their pool)."""

    name: str  # "vision"
    label: str  # what Settings calls it: "Descriptions & text"
    # "module:Class", made with (client): checks the machines and calls them
    # (src/processing/job_guard.py). It's how the job's machines are asked.
    guard: str
    # The model a new account starts with ("" = the job is off until one is chosen).
    default_model: str = ""
    # The scheduler's own machine can do it (transcripts: its Whisper).
    built_in: bool = False
    # Jobs handed out for each request the machines take at once: transcripts
    # 2, so each clip's audio is got ready while the machines hear others
    # (the machines hold their own limits).
    per_request: int = 1
    # The models the built-in machine offers for it (the scheduler's own: Whisper's sizes, CLIP's).
    built_in_models: tuple[str, ...] = ()
    # Why its model can't be changed ("" when it can): a model whose vectors
    # are compared across a library (CLIP's) is one model for all of it.
    fixed: str = ""
    # Its built-in machine gives the server's GPU to video work while video is
    # decoded (Whisper's, beside it). CLIP and faces take their turn beside the
    # decodes instead, as they always have.
    built_in_yields: bool = True


# GPU sharing: while a pool's jobs run, AI machines sharing this machine's
# GPU take fewer requests (video work comes first, Robert, Oct 9).
DECODES = "decodes"  # one per job decoding on the GPU, up to the machine's GPU decodes
WHILE_RUNNING = "while_running"  # one while any of its jobs runs


@dataclass(frozen=True)
class Pool:
    """The resource a producer's work waits on: so many jobs at once. Pools
    are shared by name; producers naming one declare it alike."""

    name: str
    slots: int = 1  # jobs at once
    # This machine's setting (src/processing/machine.py) that sizes it instead
    # ("renders": analysis proxies rendered at once here).
    sized_by: str = ""
    # Each account's own: its AI job's machines size it (Settings → AI).
    job: AiJob | None = None
    gpu_hold: str = ""  # DECODES | WHILE_RUNNING (see above)

    @property
    def per_account(self) -> bool:
        return self.job is not None


# A field's type (ADR-024 decision 7's words, and files): what a reader of a name would be handed.
TYPES = ("text", "number", "time", "yes or no", "vector", "image", "video", "file", "list", "record")


@dataclass(frozen=True)
class Field:
    """One field of a name's data: its key, its type, and for a list or a record, the fields it has."""

    key: str
    type: str
    items: tuple[Field, ...] = ()


@dataclass(frozen=True)
class Data:
    """A name for data (ADR-024): what a producer makes, or what Lumiverb itself keeps (the scan, a person,
    Lumiverb from other names: src/producers/names.py). Its name is `lumiverb.` then words, in plain words
    (decision 12); docs/data-names.md is written from these."""

    name: str
    about: str  # what it is, for the page
    fields: tuple[Field, ...]
    # Where it's kept: tables, or a table's columns ("video_facets", "assets.taken_at"). What a producer's SQL
    # reads is held to what it reads and makes (tests/test_data_names.py).
    stored: tuple[str, ...] = ()
    version: int = 1  # its shape's (decision 7): not the producer's version
    many: bool = False  # a list, each item with these fields
    person: tuple[str, ...] = ()  # the fields a person can write: what the clip shows is theirs then
    made_by: str = ""  # for one no producer makes: "the scan", "a person", "Lumiverb"
    reads: tuple[str, ...] = ()  # for one Lumiverb makes from others: what it's made from


@dataclass(frozen=True)
class Lack:
    """Clips a producer doesn't apply to for want of something they may never have (ADR-023: "4,392 have no
    location"), which Settings → Processing counts: the name it reads, in a few words, and SQL on active_assets
    a: a clip it would apply to but for lacking it."""

    name: str
    label: str  # "location": "4,392 have no location"
    sql: str


@dataclass(frozen=True)
class ProducerSpec:
    # The name of what it makes (ADR-024: a lumiverb.* name; an installed plug-in's work, its plug-in's id). It's
    # also the producer recorded in lineage, the scheduler's job kind (its remakes': redo:<name>) and its work list.
    artifact: str
    version: str  # bump when the code changes its output
    media: tuple[str, ...]  # the media types it applies to
    title: str  # for people: "Transcripts"
    applies: str  # which clips it applies to (SQL)
    made: str  # whether a clip has the artifact (SQL); one made in parts once every part is
    # Made, but due to be checked again (SQL; "" = never): handed out with
    # what's missing, yet counted apart ("rechecking"), not as missing.
    recheck: str = ""
    settings: tuple[Setting, ...] = ()  # output-affecting
    # What it makes, by name (ADR-024): every one of Lumiverb's own makes one.
    makes: Data | None = None
    # The names it's made from or chosen by, of its own clip: what its applies, made and recheck read, and
    # what its work is handed (Work.inputs). And those it reads of other clips.
    reads: tuple[str, ...] = ()
    reads_others: tuple[str, ...] = ()
    # The artifacts it's made from: the queue waits until a clip has them,
    # and Settings → Processing says how many clips wait for each. Worked out
    # from reads (src/producers/__init__.py), never declared.
    needs: tuple[str, ...] = ()
    # Its output must come from one model across the library (an embedding
    # space): an upgrade can't be partial.
    uniform: bool = False
    # Why it can't be made again in place yet; its stale artifacts wait.
    cant_redo: str = ""
    # What's made from it and goes when it's made again (made anew after it):
    # their lineage goes with its own (lineage.start_over), and the 409
    # before new settings names them.
    redo_also: tuple[str, ...] = ()
    # What making it again keeps, in plain words: the question before new settings says it.
    redo_note: str = ""
    # Handed out again when its clip's file changes. Not the analysis copy
    # and what's made from it: a file with other content is a new clip
    # (#37), so a change in place isn't a reason to find scenes again.
    redo_on_source_change: bool = True
    # Where it shows in lists (Settings → Processing); one without sorts last.
    order: int = 1000
    # "module:function", called with (session, before, after) when its
    # settings that don't remake change, as {key: value} (faces: the face
    # groups are worked out again; location: guesses are checked again).
    regroup: str = ""
    # The installed plug-in whose work it is (ADR-023: src/server/plugin_producers.py,
    # its applies only while that plug-in is on in the account). Lumiverb's own have none.
    plugin: str = ""
    # What its clips may never have that it reads (an installed plug-in's location, its capture time): those
    # without are counted apart (lineage.lacking), never as missing.
    lacks: tuple[Lack, ...] = ()
    # Shown as a part of another producer (its artifact), not on its own:
    # Settings → Processing folds it into that producer's row.
    part_of: str = ""
    # Made by a scan from the original (a clip's previews): what's missing is
    # the scan plan's (preview_missing), and so is a remake, a few at each
    # scan after everything else (src/server/scans.py, reason remake).
    made_at_scan: bool = False

    # --- How the scheduler runs it (none of these: made by a scan) ---
    run: str = ""  # its work: "module:Class", a src/producers/runner.py Work
    tier: int = FIND
    pool: Pool | None = None  # the resource its work waits on
    batch: int = 1  # clips a job
    storage: bool = False  # reads the originals: only libraries reachable now
    # What its work grows with, for how long is left: "second" (of video:
    # a render, a transcript) or "clip" (a photo described).
    unit: str = "clip"

    @property
    def scheduled(self) -> bool:
        """The scheduler runs its work (a scan makes the rest)."""
        return bool(self.run)

    @property
    def job(self) -> str:
        """The AI job whose model is its "model" (Settings → AI): its pool's, if any."""
        return self.pool.job.name if self.pool is not None and self.pool.job is not None else ""

    @property
    def defaults(self) -> Mapping[str, Any]:
        """The output-affecting settings' defaults: what lineage hashes, leaving out those `added` since (Setting)."""
        return {s.key: s.default for s in self.settings if s.remakes}

    @property
    def use_defaults(self) -> Mapping[str, Any]:
        """The defaults of settings that don't remake (what's done with what's made)."""
        return {s.key: s.default for s in self.settings if not s.remakes}

    def setting(self, key: str) -> Setting | None:
        return next((s for s in self.settings if s.key == key), None)

    @property
    def level(self) -> Setting | None:
        """Its level setting (kind "level"), if it has one: at most one."""
        return next((s for s in self.settings if s.kind == "level"), None)
